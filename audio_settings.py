"""ElevenLabs audio settings + reel voiceover generation.

The studio already ships the full ElevenLabs suite inside viedit
(``viedit/src/elevenlabs.ts``).  This module manages the key/voice used by the
studio, lists voices, tests a voice, and generates a reel voiceover through the
existing ``viedit elevenlabs-tts`` CLI.  Keys are stored server-side (0600) or
read from the environment; they are never returned to the browser.
"""

import base64
import json
import os
import re
import subprocess
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

import copy_motion

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STORE_PATH = os.path.abspath(
    os.environ.get("REELS_AUDIO_SETTINGS")
    or os.path.join(BASE_DIR, "data", "audio_settings.json")
)
ENV_FILES = [os.path.join(BASE_DIR, ".env"), os.path.join(BASE_DIR, "viedit", ".env")]
DEFAULT_MODEL = "eleven_v4"
DEFAULT_LANGUAGE = "ar"
SAMPLE_TEXT = "مرحباً، هذا اختبار صوتي من استوديو تعرّف."
TTS_TIMEOUT = int(os.environ.get("REELS_ELEVENLABS_TIMEOUT", "240"))


class VoiceoverError(RuntimeError):
    pass


class VoiceoverConflict(VoiceoverError):
    pass


def _rr():
    import reels_routes
    return reels_routes


def _parse_env_file(path: str) -> Dict[str, str]:
    values: Dict[str, str] = {}
    if not os.path.isfile(path):
        return values
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip('"').strip("'")
    except Exception:
        pass
    return values


def _env_value(name: str) -> str:
    value = (os.environ.get(name) or "").strip()
    if value:
        return value
    for path in ENV_FILES:
        value = _parse_env_file(path).get(name, "").strip()
        if value:
            return value
    return ""


def _load_store() -> Dict[str, Any]:
    if not os.path.isfile(STORE_PATH):
        return {}
    try:
        with open(STORE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_store(data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(STORE_PATH) or ".", mode=0o700, exist_ok=True)
    tmp = f"{STORE_PATH}.tmp-{os.getpid()}-{time.time_ns()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, STORE_PATH)


def resolve() -> Dict[str, Any]:
    store = _load_store()
    key = str(store.get("api_key") or "").strip()
    key_source = "settings" if key else None
    if not key:
        key = _env_value("ELEVENLABS_API_KEY")
        key_source = "env" if key else None
    voice = str(store.get("default_voice_id") or "").strip()
    voice_source = "settings" if voice else None
    if not voice:
        voice = _env_value("ELEVENLABS_DEFAULT_VOICE_ID")
        voice_source = "env" if voice else None
    model = str(store.get("model") or "").strip() or _env_value("ELEVENLABS_MODEL") or DEFAULT_MODEL
    language = str(store.get("language") or "").strip() or _env_value("ELEVENLABS_LANGUAGE") or DEFAULT_LANGUAGE
    return {
        "api_key": key,
        "key_source": key_source,
        "default_voice_id": voice,
        "voice_source": voice_source,
        "model": model,
        "language": language,
        "configured": bool(key and voice),
    }


def public_settings() -> Dict[str, Any]:
    resolved = resolve()
    return {
        "api_key_set": bool(resolved["api_key"]),
        "key_source": resolved["key_source"],
        "default_voice_id": resolved["default_voice_id"],
        "voice_source": resolved["voice_source"],
        "model": resolved["model"],
        "language": resolved["language"],
        "configured": resolved["configured"],
        "store_path": os.path.basename(STORE_PATH),
    }


def upsert(payload: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("Audio settings payload must be an object.")
    store = _load_store()
    if payload.get("clear_key"):
        store.pop("api_key", None)
    elif str(payload.get("api_key") or "").strip():
        store["api_key"] = str(payload["api_key"]).strip()
    for key in ("default_voice_id", "model", "language"):
        if payload.get(key) is not None:
            value = str(payload.get(key)).strip()
            if value:
                store[key] = value
            else:
                store.pop(key, None)
    _save_store(store)
    return public_settings()


def _redact(text: str, key: str) -> str:
    value = str(text or "")
    if key:
        value = value.replace(key, "***")
    value = re.sub(r"(xi-api-key|Authorization)[^\s,;]+", r"\1 ***", value, flags=re.I)
    return value[:800]


def list_voices() -> List[Dict[str, Any]]:
    resolved = resolve()
    if not resolved["api_key"]:
        raise VoiceoverError("ELEVENLABS_API_KEY is not configured.")
    headers = {"xi-api-key": resolved["api_key"], "Accept": "application/json"}
    with httpx.Client(timeout=httpx.Timeout(30, connect=10)) as client:
        response = client.get("https://api.elevenlabs.io/v2/voices", headers=headers, params={"page_size": 100})
        if response.status_code == 404:
            response = client.get("https://api.elevenlabs.io/v1/voices", headers=headers)
    if response.status_code >= 400:
        raise VoiceoverError(_redact(f"ElevenLabs returned HTTP {response.status_code}: {response.text[:300]}", resolved["api_key"]))
    try:
        data = response.json()
    except Exception:
        raise VoiceoverError("ElevenLabs returned an unreadable voice list.")
    voices = []
    for item in data.get("voices") or []:
        if not isinstance(item, dict):
            continue
        voice_id = item.get("voice_id") or item.get("id")
        if not voice_id:
            continue
        voices.append({
            "voice_id": str(voice_id),
            "name": str(item.get("name") or voice_id),
            "category": str(item.get("category") or ""),
            "labels": item.get("labels") if isinstance(item.get("labels"), dict) else {},
        })
    voices.sort(key=lambda v: v["name"].lower())
    return voices


def test_voice(text: str = "", voice_id: str = "") -> Dict[str, Any]:
    resolved = resolve()
    key = resolved["api_key"]
    voice = str(voice_id or resolved["default_voice_id"]).strip()
    if not key:
        raise VoiceoverError("ELEVENLABS_API_KEY is not configured.")
    if not voice:
        raise VoiceoverError("No ElevenLabs voice ID is configured.")
    requested_voice = voice
    fallback_voice = (os.environ.get("ELEVENLABS_FALLBACK_VOICE_ID") or "JBFqnCBsd6RMkjVDRZzb").strip()
    candidates = [voice]
    if fallback_voice and fallback_voice != voice:
        candidates.append(fallback_voice)
    body = {
        "text": (text or SAMPLE_TEXT)[:500],
        "model_id": resolved["model"],
        "voice_settings": {"stability": 0.5, "similarity_boost": 0.75},
    }
    last_error = ""
    for attempt_voice in candidates:
        started = time.time()
        with httpx.Client(timeout=httpx.Timeout(60, connect=10)) as client:
            response = client.post(
                f"https://api.elevenlabs.io/v1/text-to-speech/{attempt_voice}",
                headers={"xi-api-key": key, "Accept": "audio/mpeg", "Content-Type": "application/json"},
                json=body,
            )
        if response.status_code < 400:
            content = response.content
            if len(content) > 1_500_000:
                raise VoiceoverError("The test audio is too large to return to the browser.")
            warnings = []
            if attempt_voice != requested_voice:
                warnings.append("The configured voice requires a higher ElevenLabs tier; used the premade George voice instead.")
            return {
                "ok": True,
                "latency_ms": int((time.time() - started) * 1000),
                "voice_id": attempt_voice,
                "requested_voice_id": requested_voice,
                "voice_fallback": attempt_voice != requested_voice,
                "warnings": warnings,
                "model": resolved["model"],
                "mime": "audio/mpeg",
                "audio_base64": base64.b64encode(content).decode("ascii"),
            }
        last_error = _redact(f"ElevenLabs returned HTTP {response.status_code}: {response.text[:300]}", key)
        if (
            attempt_voice == requested_voice
            and fallback_voice
            and fallback_voice != requested_voice
            and ("creator tier" in last_error or "free_users_not_allowed" in last_error)
        ):
            continue
        raise VoiceoverError(last_error)
    raise VoiceoverError(last_error or "The voice test failed.")


def _update_plan_audio(proj: str, wav_path: str) -> bool:
    plan_path = os.path.join(proj, "work", "edit_plan.json")
    if not os.path.isfile(plan_path) or not os.path.isfile(wav_path):
        return False
    try:
        with open(plan_path, "r", encoding="utf-8") as f:
            plan = json.load(f)
        if not isinstance(plan, dict):
            return False
        try:
            import shutil
            shutil.copy2(plan_path, os.path.join(proj, "work", "edit_plan.prev.json"))
        except Exception:
            pass
        plan["audioTrack"] = {
            "asset": "brolls/vo.wav",
            "startSec": 0,
            "volume": 1.0,
            "duckDuringSpeech": False,
        }
        with open(plan_path, "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def _extract_spoken_text(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    lines = text.splitlines()
    collecting = False
    spoken_lines: List[str] = []
    stop_prefixes = ("---", "العنوان:", "الوصف:", "الهاشتاجات:")
    for line in lines:
        stripped = line.strip()
        if not collecting:
            if stripped.startswith("---") and "النص المنطوق" in stripped:
                collecting = True
            continue
        if any(stripped.startswith(prefix) for prefix in stop_prefixes):
            break
        cleaned = re.sub(r"<[^>]+>", " ", line).strip()
        if cleaned:
            spoken_lines.append(cleaned)
    if spoken_lines:
        return "\n".join(spoken_lines).strip()
    return text


def generate_reel_voiceover(slug: str, text: str = "", voice_id: str = "", model: str = "",
                            language: str = "", force: bool = False) -> Dict[str, Any]:
    rr = _rr()
    slug = rr._sanitize_reel_id(slug)
    rdir = rr._reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError("Reel not found.")
    resolved = resolve()
    key = resolved["api_key"]
    voice = str(voice_id or resolved["default_voice_id"]).strip()
    model_id = str(model or resolved["model"]).strip()
    lang = str(language or resolved["language"]).strip()
    if not key:
        raise VoiceoverError("ElevenLabs is not configured. Add ELEVENLABS_API_KEY in Settings or .env.")
    if not voice:
        raise VoiceoverError("No ElevenLabs voice ID is configured. Set it in Settings or .env.")

    existing = rr._find_asset(rdir, "vo", rr.VOICE_EXTS)
    if existing and not force:
        raise VoiceoverConflict("This reel already has a voiceover. Pass force=true to replace it.")

    script = str(text or "").strip()
    if not script:
        script = _extract_spoken_text(rr._read_text_safe(os.path.join(rdir, "script.txt")))
    if not script:
        raise VoiceoverError("The reel has no script to voice. Add script.txt or pass text.")
    if text:
        with open(os.path.join(rdir, "script.txt"), "w", encoding="utf-8") as f:
            f.write(script + "\n")

    proj = os.path.join(rr.VIEDIT_PROJECTS_DIR, slug)
    audio_dir = os.path.join(proj, "audio")
    os.makedirs(audio_dir, mode=0o755, exist_ok=True)
    brolls_dir = rr._ensure_brolls_symlink(proj)
    mp3_path = os.path.join(audio_dir, "voiceover.mp3")
    try:
        if os.path.isfile(mp3_path):
            os.remove(mp3_path)
    except OSError:
        pass

    requested_voice = voice
    fallback_voice = (os.environ.get("ELEVENLABS_FALLBACK_VOICE_ID") or "JBFqnCBsd6RMkjVDRZzb").strip()
    warnings: List[str] = []
    actual_voice = voice
    candidates = [voice]
    if fallback_voice and fallback_voice != voice:
        candidates.append(fallback_voice)
    last_error = ""
    proc = None
    for attempt_voice in candidates:
        try:
            if os.path.isfile(mp3_path):
                os.remove(mp3_path)
        except OSError:
            pass
        cmd = shlex_split(rr.VIEDIT_CLI) + [
            "elevenlabs-tts", proj,
            "--text", script,
            "--voice", attempt_voice,
            "--model", model_id,
            "--out", mp3_path,
        ]
        if lang:
            cmd += ["--lang", lang]
        env = os.environ.copy()
        env.pop("NODE_CHANNEL_FD", None)
        env.pop("NODE_CHANNEL_SERIALIZATION_MODE", None)
        env["ELEVENLABS_API_KEY"] = key
        env["ELEVENLABS_DEFAULT_VOICE_ID"] = attempt_voice
        env["ELEVENLABS_MODEL"] = model_id
        try:
            proc = subprocess.run(
                cmd,
                cwd=BASE_DIR,
                env=env,
                capture_output=True,
                text=True,
                timeout=TTS_TIMEOUT,
                stdin=subprocess.DEVNULL,
            )
        except FileNotFoundError:
            raise VoiceoverError("The viedit CLI is not available.")
        except subprocess.TimeoutExpired:
            raise VoiceoverError(f"ElevenLabs TTS timed out after {TTS_TIMEOUT}s.")
        if os.path.isfile(mp3_path):
            actual_voice = attempt_voice
            if attempt_voice != requested_voice:
                warnings.append("The configured voice requires a higher ElevenLabs tier; used the premade George voice instead.")
            break
        last_error = _redact((proc.stderr or proc.stdout or "")[-700:], key)
        if (
            attempt_voice == requested_voice
            and fallback_voice
            and fallback_voice != requested_voice
            and ("creator tier" in last_error or "free_users_not_allowed" in last_error)
        ):
            continue
        raise VoiceoverError("ElevenLabs TTS failed. " + last_error)
    if not os.path.isfile(mp3_path):
        raise VoiceoverError("ElevenLabs TTS failed. " + (last_error or "No audio was produced."))
    if proc is not None and proc.returncode != 0:
        warnings.append("ElevenLabs CLI reported a non-zero exit but produced the audio; continuing.")
    voice = actual_voice

    wav_path = os.path.join(brolls_dir, "vo.wav")
    ffmpeg = copy_motion.FFMPEG
    try:
        ff = subprocess.run(
            [ffmpeg, "-y", "-i", mp3_path, "-af", "adelay=150:all=1",
             "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", wav_path],
            capture_output=True,
            text=True,
            timeout=120,
            stdin=subprocess.DEVNULL,
        )
        if ff.returncode != 0 or not os.path.isfile(wav_path):
            warnings.append("Could not create work/brolls/vo.wav; the MP3 was saved without the padded WAV.")
            wav_path = ""
    except Exception as exc:
        warnings.append(f"Could not create work/brolls/vo.wav: {exc}")
        wav_path = ""

    if force:
        try:
            rr._remove_existing_prefix(rdir, "vo", rr.VOICE_EXTS)
        except Exception:
            pass
    target_mp3 = os.path.join(rdir, "vo.mp3")
    try:
        import shutil
        shutil.copy2(mp3_path, target_mp3)
    except Exception as exc:
        raise VoiceoverError(f"Generated the audio but could not save vo.mp3: {exc}")

    plan_updated = _update_plan_audio(proj, wav_path) if wav_path else False
    meta = rr._load_meta(slug)
    if (meta.get("status") or "") in ("", "draft", "ready"):
        meta["status"] = "ready"
        rr._save_meta(slug, meta)
    meta = rr._load_meta(slug)
    asset = (meta.get("assets") or {}).get("vo")
    return {
        "status": "ok",
        "reel_id": slug,
        "voiceover": asset,
        "wav": os.path.relpath(wav_path, proj) if wav_path else "",
        "plan_updated": plan_updated,
        "warnings": warnings,
        "voice_id": voice,
        "requested_voice_id": requested_voice,
        "voice_fallback": bool(requested_voice and voice != requested_voice),
        "model": model_id,
        "language": lang,
    }


def shlex_split(command: str) -> List[str]:
    import shlex
    return shlex.split(command or "viedit")
