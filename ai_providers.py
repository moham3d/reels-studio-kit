"""AI provider registry and tool-less model client for the studio.

Providers and keys live in a server-side JSON file (default
``data/ai_providers.json``, mode 0600).  Keys are never returned to the
browser.  The only network dependency is ``httpx`` (already installed).

Supported kinds:
  * ``openai``  — OpenAI-compatible ``/chat/completions`` + ``/models``
                  (DeepSeek, OpenAI, OpenRouter, SubQ, custom endpoints)
  * ``gemini``  — Google Gemini ``generateContent`` + ``models``
"""

import base64
import json
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROVIDERS_PATH = os.path.abspath(
    os.environ.get("REELS_AI_PROVIDERS")
    or os.path.join(BASE_DIR, "data", "ai_providers.json")
)

_lock = threading.RLock()

PROVIDER_PRESETS: Dict[str, Dict[str, Any]] = {
    "deepseek": {
        "name": "DeepSeek",
        "kind": "openai",
        "base_url": "https://api.deepseek.com/v1",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "default_model": "deepseek-chat",
        "supports_vision": False,
    },
    "gemini": {
        "name": "Gemini",
        "kind": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "models": ["gemini-2.5-flash", "gemini-2.5-pro"],
        "default_model": "gemini-2.5-flash",
        "supports_vision": True,
    },
    "openai": {
        "name": "OpenAI",
        "kind": "openai",
        "base_url": "https://api.openai.com/v1",
        "models": ["gpt-4o-mini", "gpt-4o"],
        "default_model": "gpt-4o-mini",
        "supports_vision": True,
    },
    "openrouter": {
        "name": "OpenRouter",
        "kind": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "models": [],
        "default_model": "openai/gpt-4o-mini",
        "supports_vision": True,
    },
    "subq": {
        "name": "SubQ",
        "kind": "openai",
        "base_url": "https://api.subq.ai/v1",
        "models": ["subq-savant-latest"],
        "default_model": "subq-savant-latest",
        "supports_vision": False,
    },
    "custom": {
        "name": "Custom provider",
        "kind": "openai",
        "base_url": "",
        "models": [],
        "default_model": "",
        "supports_vision": False,
    },
}

DEFAULT_TIMEOUT = float(os.environ.get("REELS_AI_TIMEOUT", "120"))
CONNECT_TIMEOUT = float(os.environ.get("REELS_AI_CONNECT_TIMEOUT", "15"))


class ProviderError(RuntimeError):
    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------- storage


def _empty_settings() -> Dict[str, Any]:
    return {"providers": [], "roles": {"text": None, "vision": None}}


def _load() -> Dict[str, Any]:
    if not os.path.isfile(PROVIDERS_PATH):
        return _empty_settings()
    try:
        with open(PROVIDERS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return _empty_settings()
    if not isinstance(data, dict):
        return _empty_settings()
    providers = data.get("providers")
    if not isinstance(providers, list):
        providers = []
    clean = []
    for provider in providers:
        if isinstance(provider, dict) and provider.get("id"):
            clean.append(provider)
    roles = data.get("roles")
    if not isinstance(roles, dict):
        roles = {}
    return {
        "providers": clean,
        "roles": {
            "text": roles.get("text") if isinstance(roles.get("text"), dict) else None,
            "vision": roles.get("vision") if isinstance(roles.get("vision"), dict) else None,
        },
    }


def _save(settings: Dict[str, Any]) -> None:
    directory = os.path.dirname(PROVIDERS_PATH) or "."
    os.makedirs(directory, mode=0o700, exist_ok=True)
    tmp = f"{PROVIDERS_PATH}.tmp-{os.getpid()}-{threading.get_ident()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(settings, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, PROVIDERS_PATH)


def load_settings() -> Dict[str, Any]:
    with _lock:
        return _load()


def mask_provider(provider: Dict[str, Any]) -> Dict[str, Any]:
    public = {k: v for k, v in provider.items() if k != "api_key"}
    public["api_key_set"] = bool(provider.get("api_key"))
    public.setdefault("models", [])
    public.setdefault("supports_vision", False)
    return public


def public_settings() -> Dict[str, Any]:
    settings = load_settings()
    return {
        "providers": [mask_provider(p) for p in settings["providers"]],
        "roles": settings["roles"],
        "presets": PROVIDER_PRESETS,
        "configured": bool(settings["providers"]),
        "text_configured": bool(resolve_role("text")),
        "vision_configured": bool(resolve_role("vision")),
        "store_path": os.path.basename(PROVIDERS_PATH),
    }


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(value or "").strip()).strip("-_").lower()
    return slug or f"provider-{int(time.time())}"


def _provider_id(payload: Dict[str, Any], preset_id: str) -> str:
    if payload.get("id"):
        return _slug(payload["id"])
    if preset_id and preset_id != "custom":
        return _slug(preset_id)
    return _slug(payload.get("name") or preset_id or "provider")


def _safe_base_url(value: str) -> str:
    url = str(value or "").strip().rstrip("/")
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.scheme not in ("https", "http"):
        raise ValueError("Base URL must start with https:// (http:// is allowed only for localhost).")
    if parsed.username or parsed.password:
        raise ValueError("Base URL must not contain credentials.")
    if not parsed.hostname:
        raise ValueError("Base URL is missing a hostname.")
    if parsed.scheme == "http" and parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("Plain http is only allowed for localhost providers.")
    return url


def _provider_from_payload(payload: Dict[str, Any], existing: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    preset_id = str(payload.get("preset") or "").strip()
    preset = PROVIDER_PRESETS.get(preset_id, {}) if preset_id else {}
    provider_id = _provider_id(payload, preset_id)
    name = str(payload.get("name") or preset.get("name") or provider_id).strip()[:120]
    kind = str(payload.get("kind") or preset.get("kind") or "openai").strip().lower()
    if kind not in ("openai", "gemini"):
        raise ValueError("Provider kind must be 'openai' or 'gemini'.")
    base_url = _safe_base_url(payload.get("base_url") or preset.get("base_url") or "")
    if not base_url:
        raise ValueError("Base URL is required.")
    api_key = str(payload.get("api_key") or "").strip()
    if not api_key and existing:
        api_key = str(existing.get("api_key") or "")
    models = payload.get("models")
    if not isinstance(models, list):
        models = list(preset.get("models") or (existing or {}).get("models") or [])
    models = [str(m).strip() for m in models if str(m).strip()][:80]
    default_model = str(
        payload.get("default_model")
        or (models[0] if models else "")
        or preset.get("default_model")
        or (existing or {}).get("default_model")
        or ""
    ).strip()
    supports_vision = bool(payload.get("supports_vision", preset.get("supports_vision", False)))
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    return {
        "id": provider_id,
        "name": name,
        "kind": kind,
        "base_url": base_url,
        "api_key": api_key,
        "models": models,
        "default_model": default_model,
        "supports_vision": supports_vision,
        "created_at": (existing or {}).get("created_at") or now,
        "updated_at": now,
    }


def _auto_assign_roles(settings: Dict[str, Any]) -> None:
    providers = settings["providers"]
    if not providers:
        settings["roles"] = {"text": None, "vision": None}
        return
    by_id = {p["id"]: p for p in providers}

    def pick(preferred_id: str, vision: bool) -> Optional[Dict[str, str]]:
        candidates = [p for p in providers if not vision or p.get("supports_vision") or p.get("kind") == "gemini"]
        if not candidates:
            candidates = providers
        chosen = by_id.get(preferred_id)
        if chosen is None or chosen not in candidates:
            chosen = candidates[0]
        model = chosen.get("default_model") or (chosen.get("models") or [""])[0]
        if not model:
            return None
        return {"provider_id": chosen["id"], "model": model}

    roles = settings["roles"]
    text = roles.get("text")
    vision = roles.get("vision")
    if not text or text.get("provider_id") not in by_id:
        text = pick("deepseek", False)
    if not vision or vision.get("provider_id") not in by_id:
        vision = pick("gemini", True)
    settings["roles"] = {"text": text, "vision": vision}


def upsert_provider(payload: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("Provider payload must be an object.")
    with _lock:
        settings = _load()
        preset_id = str(payload.get("preset") or "").strip()
        requested_id = _provider_id(payload, preset_id)
        existing = next((p for p in settings["providers"] if p["id"] == requested_id), None)
        provider = _provider_from_payload(payload, existing)
        if existing:
            old_url = str(existing.get("base_url") or "").rstrip("/")
            new_url = str(provider.get("base_url") or "").rstrip("/")
            if old_url and new_url != old_url and not str(payload.get("api_key") or "").strip():
                raise ValueError("Re-enter the API key when changing a provider's base URL.")
        if existing:
            existing.update(provider)
            result = existing
        else:
            settings["providers"].append(provider)
            result = provider
        _auto_assign_roles(settings)
        _save(settings)
        return mask_provider(result)


def delete_provider(provider_id: str) -> bool:
    with _lock:
        settings = _load()
        before = len(settings["providers"])
        settings["providers"] = [p for p in settings["providers"] if p["id"] != provider_id]
        changed = len(settings["providers"]) != before
        _auto_assign_roles(settings)
        _save(settings)
        return changed


def set_roles(payload: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("Roles payload must be an object.")
    with _lock:
        settings = _load()
        by_id = {p["id"]: p for p in settings["providers"]}
        roles = {}
        for role in ("text", "vision"):
            value = payload.get(role)
            if value in (None, "", {}):
                roles[role] = None
                continue
            if not isinstance(value, dict):
                raise ValueError(f"roles.{role} must be an object or null.")
            provider_id = str(value.get("provider_id") or "").strip()
            provider = by_id.get(provider_id)
            if not provider:
                raise ValueError(f"Unknown provider for role {role}: {provider_id}")
            model = str(value.get("model") or provider.get("default_model") or "").strip()
            if not model:
                raise ValueError(f"Model is required for role {role}.")
            if role == "vision" and not (provider.get("supports_vision") or provider.get("kind") == "gemini"):
                raise ValueError("The selected vision provider is not marked as vision-capable.")
            roles[role] = {"provider_id": provider_id, "model": model}
        settings["roles"] = roles
        _save(settings)
        return settings["roles"]


def resolve_role(role: str) -> Optional[Dict[str, Any]]:
    settings = load_settings()
    role_value = settings.get("roles", {}).get(role)
    if not role_value:
        return None
    provider = next((p for p in settings["providers"] if p["id"] == role_value.get("provider_id")), None)
    if not provider:
        return None
    model = role_value.get("model") or provider.get("default_model")
    if not model:
        return None
    return {"provider": provider, "model": model}


def get_provider(provider_id: str) -> Optional[Dict[str, Any]]:
    settings = load_settings()
    return next((p for p in settings["providers"] if p["id"] == provider_id), None)


# ---------------------------------------------------------------- providers


def _headers(provider: Dict[str, Any]) -> Dict[str, str]:
    key = str(provider.get("api_key") or "")
    if provider.get("kind") == "gemini":
        return {"x-goog-api-key": key, "Content-Type": "application/json"}
    return {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}


def _redacted(message: str) -> str:
    return re.sub(r"(Bearer|key=)[^\s,;]+", r"\1 ***", str(message))[:600]


def _request_json(method: str, url: str, headers: Dict[str, str], body: Optional[dict] = None,
                  timeout: Optional[float] = None) -> Tuple[dict, int]:
    try:
        with httpx.Client(timeout=httpx.Timeout(timeout or DEFAULT_TIMEOUT, connect=CONNECT_TIMEOUT)) as client:
            response = client.request(method, url, headers=headers, json=body)
    except Exception as exc:
        raise ProviderError(_redacted(f"Provider request failed: {exc}")) from exc
    text = response.text
    try:
        data = response.json() if text else {}
    except Exception:
        data = {"raw": text[:500]}
    if response.status_code >= 400:
        detail = ""
        if isinstance(data, dict):
            detail = str(data.get("error") or data.get("message") or data.get("raw") or "")
        raise ProviderError(
            _redacted(f"Provider returned HTTP {response.status_code}: {detail or text[:300]}"),
            status=response.status_code,
        )
    return data if isinstance(data, dict) else {"data": data}, response.status_code


def list_models(provider: Dict[str, Any]) -> List[str]:
    base = str(provider.get("base_url") or "").rstrip("/")
    headers = _headers(provider)
    if provider.get("kind") == "gemini":
        data, _ = _request_json("GET", f"{base}/models", headers, timeout=30)
        models = []
        for item in data.get("models") or []:
            name = str(item.get("name") or "")
            methods = item.get("supportedGenerationMethods") or []
            if name and (not methods or "generateContent" in methods):
                models.append(name.split("/")[-1])
        return sorted(set(models))
    data, _ = _request_json("GET", f"{base}/models", headers, timeout=30)
    models = []
    for item in data.get("data") or []:
        model_id = item.get("id") if isinstance(item, dict) else item
        if model_id:
            models.append(str(model_id))
    return sorted(set(models))


def test_provider(provider: Dict[str, Any]) -> Dict[str, Any]:
    started = time.time()
    try:
        if not provider.get("base_url"):
            raise ProviderError("Base URL is required.")
        if not provider.get("api_key"):
            raise ProviderError("API key is not set.")
        models = list_models(provider)
        return {
            "ok": True,
            "latency_ms": int((time.time() - started) * 1000),
            "models": models[:100],
        }
    except Exception as exc:
        return {
            "ok": False,
            "latency_ms": int((time.time() - started) * 1000),
            "models": [],
            "error": _redacted(str(exc)),
        }


# ---------------------------------------------------------------- chat


def _image_data_url(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    mime = {
        ".png": "image/png",
        ".webp": "image/webp",
        ".gif": "image/gif",
    }.get(ext, "image/jpeg")
    with open(path, "rb") as f:
        data = base64.b64encode(f.read()).decode("ascii")
    return f"data:{mime};base64,{data}"


def _image_inline(path: str) -> Dict[str, Any]:
    ext = os.path.splitext(path)[1].lower()
    mime = {
        ".png": "image/png",
        ".webp": "image/webp",
        ".gif": "image/gif",
    }.get(ext, "image/jpeg")
    with open(path, "rb") as f:
        data = base64.b64encode(f.read()).decode("ascii")
    return {"inline_data": {"mime_type": mime, "data": data}}


def _strip_fences(text: str) -> str:
    text = str(text or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def _openai_messages(messages: List[Dict[str, Any]], images: Optional[List[str]]) -> List[Dict[str, Any]]:
    prepared = []
    for message in messages:
        prepared.append({"role": message.get("role", "user"), "content": message.get("content", "")})
    if images:
        for path in images[:8]:
            try:
                data_url = _image_data_url(path)
            except Exception:
                continue
            prepared.append({
                "role": "user",
                "content": [
                    {"type": "text", "text": "Reference image for analysis."},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            })
    return prepared


def _gemini_contents(messages: List[Dict[str, Any]], images: Optional[List[str]]) -> Tuple[str, List[Dict[str, Any]]]:
    system_parts = []
    contents = []
    for message in messages:
        role = message.get("role", "user")
        text = str(message.get("content", ""))
        if role == "system":
            system_parts.append(text)
            continue
        contents.append({
            "role": "model" if role == "assistant" else "user",
            "parts": [{"text": text}],
        })
    if images:
        parts = []
        for path in images[:8]:
            try:
                parts.append(_image_inline(path))
            except Exception:
                continue
        if parts:
            if not contents:
                contents.append({"role": "user", "parts": []})
            contents[-1]["parts"].extend(parts)
    return "\n\n".join(system_parts), contents


def _call_openai(provider: Dict[str, Any], model: str, messages: List[Dict[str, Any]],
                 images: Optional[List[str]], json_mode: bool) -> str:
    base = str(provider.get("base_url") or "").rstrip("/")
    body: Dict[str, Any] = {
        "model": model,
        "messages": _openai_messages(messages, images),
        "temperature": 0.2,
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    try:
        data, _ = _request_json("POST", f"{base}/chat/completions", _headers(provider), body)
    except ProviderError as exc:
        if json_mode and exc.status == 400:
            body.pop("response_format", None)
            data, _ = _request_json("POST", f"{base}/chat/completions", _headers(provider), body)
        else:
            raise
    choices = data.get("choices") or []
    if not choices:
        raise ProviderError("Provider returned no choices.")
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return _strip_fences(str(content or ""))


def _call_gemini(provider: Dict[str, Any], model: str, messages: List[Dict[str, Any]],
                 images: Optional[List[str]], json_mode: bool) -> str:
    base = str(provider.get("base_url") or "").rstrip("/")
    system, contents = _gemini_contents(messages, images)
    body: Dict[str, Any] = {
        "contents": contents,
        "generationConfig": {"temperature": 0.2},
    }
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if json_mode:
        body["generationConfig"]["responseMimeType"] = "application/json"
    data, _ = _request_json(
        "POST",
        f"{base}/models/{model}:generateContent",
        _headers(provider),
        body,
    )
    candidates = data.get("candidates") or []
    if not candidates:
        raise ProviderError("Gemini returned no candidates.")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    text = "".join(str(part.get("text", "")) for part in parts if isinstance(part, dict))
    return _strip_fences(text)


def chat(role: str, messages: List[Dict[str, Any]], images: Optional[List[str]] = None,
         json_mode: bool = True, fallback_role: Optional[str] = None) -> str:
    resolved = resolve_role(role)
    if not resolved and fallback_role:
        resolved = resolve_role(fallback_role)
    if not resolved:
        raise ProviderError(f"No provider is configured for the '{role}' role.")
    provider = resolved["provider"]
    model = resolved["model"]
    if provider.get("kind") == "gemini":
        return _call_gemini(provider, model, messages, images, json_mode)
    return _call_openai(provider, model, messages, images, json_mode)


def chat_json(role: str, messages: List[Dict[str, Any]], images: Optional[List[str]] = None,
              fallback_role: Optional[str] = None) -> Tuple[Any, str]:
    """Return (parsed_json, raw_text). Retries once on malformed JSON."""
    raw = chat(role, messages, images=images, json_mode=True, fallback_role=fallback_role)
    try:
        return json.loads(raw), raw
    except Exception:
        repair = list(messages) + [
            {"role": "assistant", "content": raw[:4000]},
            {"role": "user", "content": "Your previous response was not valid JSON. Return only one valid JSON object with no prose or code fences."},
        ]
        raw2 = chat(role, repair, images=None, json_mode=True, fallback_role=fallback_role)
        return json.loads(raw2), raw2


def test_role(role: str) -> Dict[str, Any]:
    started = time.time()
    try:
        parsed, _ = chat_json(
            role,
            [
                {"role": "system", "content": "Return JSON only."},
                {"role": "user", "content": 'Return exactly {"ok": true, "role": "' + role + '"}.'},
            ],
            fallback_role=None,
        )
        return {
            "ok": True,
            "latency_ms": int((time.time() - started) * 1000),
            "result": parsed,
            "role": role,
            "model": (resolve_role(role) or {}).get("model"),
        }
    except Exception as exc:
        return {
            "ok": False,
            "latency_ms": int((time.time() - started) * 1000),
            "role": role,
            "error": _redacted(str(exc)),
        }


def providers_configured() -> bool:
    settings = load_settings()
    return bool(settings.get("providers"))
