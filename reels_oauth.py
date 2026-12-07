"""OAuth 2.1 authorization server + resource metadata for the remote MCP endpoint.

Gemini's consumer app only supports OAuth for MCP servers (no static API keys).
This module implements the minimum stack MCP clients need:

  * RFC 9728 protected-resource metadata
  * RFC 8414 authorization-server metadata (plus OIDC discovery alias)
  * RFC 7591 dynamic client registration
  * Authorization code + PKCE (S256), refresh tokens, RFC 7009 revocation

Tokens are opaque and stored hashed in a JSON file so they survive restarts and
can be revoked. Intended for a single-process server (pm2 runs one uvicorn
worker), which is what the file lock below assumes.
"""

import base64
import hashlib
import html
import json
import os
import secrets
import threading
import time
from string import Template
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlencode, urlparse

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

PUBLIC_BASE_URL = (
    os.environ.get("REELS_PUBLIC_BASE_URL") or "https://app.digitexc.com"
).strip().rstrip("/")
MCP_RESOURCE_URL = f"{PUBLIC_BASE_URL}/reels/mcp"
STORE_PATH = os.path.abspath(
    os.environ.get("REELS_OAUTH_STORE")
    or os.path.join(BASE_DIR, "data", "oauth", "oauth_store.json")
)
OAUTH_PASSWORD = (
    os.environ.get("REELS_OAUTH_PASSWORD") or os.environ.get("REELS_API_KEY") or ""
)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


ACCESS_TTL = _env_int("REELS_OAUTH_ACCESS_TTL", 3600)
REFRESH_TTL = _env_int("REELS_OAUTH_REFRESH_TTL", 180 * 24 * 3600)
CODE_TTL = 300

GOOGLE_REDIRECT_HOSTS = {
    "oauth-redirect.googleusercontent.com",
    "oauth-redirect-sandbox.googleusercontent.com",
    "oauth-redirect-test.googleusercontent.com",
}
RESOURCE_ALIASES = {
    MCP_RESOURCE_URL,
    f"{MCP_RESOURCE_URL}/",
    PUBLIC_BASE_URL,
    f"{PUBLIC_BASE_URL}/reels",
    f"{PUBLIC_BASE_URL}/reels/",
}

router = APIRouter()

_store_lock = threading.RLock()
_rate_lock = threading.Lock()
_rate_events: Dict[str, List[float]] = {}


# ---------------------------------------------------------------- helpers


def _now() -> int:
    return int(time.time())


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _empty_store() -> Dict[str, Any]:
    return {"clients": {}, "codes": {}, "access_tokens": {}, "refresh_tokens": {}}


def _load_store() -> Dict[str, Any]:
    if not os.path.isfile(STORE_PATH):
        return _empty_store()
    try:
        with open(STORE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        # Preserve the broken file for inspection instead of silently wiping it.
        try:
            os.replace(STORE_PATH, f"{STORE_PATH}.corrupt-{_now()}")
        except Exception:
            pass
        return _empty_store()
    if not isinstance(data, dict):
        return _empty_store()
    for key in ("clients", "codes", "access_tokens", "refresh_tokens"):
        if not isinstance(data.get(key), dict):
            data[key] = {}
    return data


def _save_store(store: Dict[str, Any]) -> None:
    """Caller must hold _store_lock."""
    now = _now()
    for key in ("codes", "access_tokens", "refresh_tokens"):
        store[key] = {
            token: rec
            for token, rec in store[key].items()
            if int(rec.get("expires_at") or 0) > now
        }
    os.makedirs(os.path.dirname(STORE_PATH) or ".", mode=0o700, exist_ok=True)
    tmp_path = f"{STORE_PATH}.tmp-{os.getpid()}-{threading.get_ident()}"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(store, f, ensure_ascii=False, separators=(",", ":"))
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, STORE_PATH)


def _rate_limited(bucket: str, ip: str, limit: int, window_sec: int) -> bool:
    key = f"{bucket}:{ip}"
    now = time.time()
    with _rate_lock:
        events = [t for t in _rate_events.get(key, []) if now - t < window_sec]
        if len(events) >= limit:
            _rate_events[key] = events
            return True
        events.append(now)
        _rate_events[key] = events
    return False


def _client_ip(request: Request) -> str:
    forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"


def _json_no_store(payload: dict, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        payload,
        status_code=status_code,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


def _oauth_error(error: str, description: str, status_code: int = 400) -> JSONResponse:
    return _json_no_store(
        {"error": error, "error_description": description}, status_code=status_code
    )


def _redirect_uri_allowed(uri: str) -> bool:
    if not uri or len(uri) > 2048:
        return False
    try:
        parsed = urlparse(uri)
    except Exception:
        return False

    # Gemini's six connector callbacks.
    if (
        parsed.scheme == "https"
        and (parsed.hostname or "").lower() in GOOGLE_REDIRECT_HOSTS
        and (parsed.path.startswith("/r/") or parsed.path.startswith("/a/"))
        and not parsed.query
        and not parsed.fragment
    ):
        return True

    # Local CLI clients (Claude Code, MCP Inspector, ...).
    if (
        parsed.scheme == "http"
        and (parsed.hostname or "").lower() in ("localhost", "127.0.0.1", "::1")
        and not parsed.fragment
    ):
        return True

    extra = (os.environ.get("REELS_OAUTH_REDIRECT_ALLOWLIST") or "").split(",")
    for value in extra:
        value = value.strip()
        if not value:
            continue
        if value.endswith("*"):
            if uri.startswith(value[:-1]):
                return True
        elif uri == value:
            return True
    return False


def _resource_allowed(resource: str) -> bool:
    return not resource or resource.rstrip("/") in {r.rstrip("/") for r in RESOURCE_ALIASES}


def _verify_pkce(verifier: str, challenge: str) -> bool:
    if not verifier or not challenge or not (43 <= len(verifier) <= 128):
        return False
    try:
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
    except UnicodeEncodeError:
        return False
    computed = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return secrets.compare_digest(computed, challenge)


def _password_ok(candidate: str) -> bool:
    if not OAUTH_PASSWORD or not candidate:
        return False
    return secrets.compare_digest(candidate.encode("utf-8"), OAUTH_PASSWORD.encode("utf-8"))


def _redirect_with(uri: str, params: Dict[str, str]) -> RedirectResponse:
    sep = "&" if "?" in uri else "?"
    return RedirectResponse(f"{uri}{sep}{urlencode(params)}", status_code=302)


def _authorization_params(source: Any) -> Dict[str, str]:
    keys = (
        "client_id",
        "redirect_uri",
        "response_type",
        "scope",
        "state",
        "code_challenge",
        "code_challenge_method",
        "resource",
    )
    if hasattr(source, "get"):
        return {key: str(source.get(key) or "") for key in keys}
    return {key: "" for key in keys}


def _validate_authorization(
    params: Dict[str, str], store: Dict[str, Any]
) -> Tuple[Optional[dict], Optional[str]]:
    client = store["clients"].get(params.get("client_id", ""))
    if not client:
        return None, "Unknown client_id. Register the client before authorizing."
    if params.get("redirect_uri") not in client.get("redirect_uris", []):
        return None, "redirect_uri is not registered for this client."
    if params.get("response_type") != "code":
        return None, "response_type must be 'code'."
    if not params.get("code_challenge"):
        return None, "PKCE code_challenge is required."
    if params.get("code_challenge_method") != "S256":
        return None, "code_challenge_method must be S256."
    if not _resource_allowed(params.get("resource", "")):
        return None, "The requested resource is not served by this authorization server."
    if not OAUTH_PASSWORD:
        return None, "OAuth is enabled but no password is configured."
    return client, None


def _client_auth(
    request: Request, form: Any, store: Dict[str, Any]
) -> Tuple[Optional[dict], Optional[JSONResponse]]:
    client_id = ""
    client_secret = ""
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("basic "):
        try:
            raw = base64.b64decode(auth.split(" ", 1)[1]).decode("utf-8")
            encoded_id, _, encoded_secret = raw.partition(":")
            client_id = unquote(encoded_id)
            client_secret = unquote(encoded_secret)
        except Exception:
            return None, _oauth_error("invalid_client", "Malformed Basic credentials", 401)
    else:
        client_id = str(form.get("client_id") or "")
        client_secret = str(form.get("client_secret") or "")

    client = store["clients"].get(client_id)
    if not client:
        return None, _oauth_error("invalid_client", "Unknown client_id", 401)

    method = client.get("token_endpoint_auth_method") or "client_secret_basic"
    if method != "none":
        expected = client.get("client_secret_hash") or ""
        if not client_secret or not expected or not secrets.compare_digest(
            _hash(client_secret), expected
        ):
            resp = _oauth_error("invalid_client", "Invalid client credentials", 401)
            resp.headers["WWW-Authenticate"] = 'Basic realm="reels-oauth"'
            return None, resp
    return client, None


def _issue_tokens(
    store: Dict[str, Any], client_id: str, scope: str, resource: str
) -> Tuple[str, str]:
    now = _now()
    access_token = secrets.token_urlsafe(32)
    refresh_token = secrets.token_urlsafe(48)
    base = {
        "client_id": client_id,
        "scope": scope,
        "resource": resource,
        "created_at": now,
    }
    store["access_tokens"][_hash(access_token)] = {
        **base,
        "expires_at": now + ACCESS_TTL,
    }
    store["refresh_tokens"][_hash(refresh_token)] = {
        **base,
        "expires_at": now + REFRESH_TTL,
    }
    return access_token, refresh_token


def validate_access_token(token: str) -> bool:
    """Used by server.py middleware to accept OAuth bearer tokens on /reels/mcp."""
    if not token:
        return False
    token_hash = _hash(token)
    with _store_lock:
        store = _load_store()
    rec = store["access_tokens"].get(token_hash)
    return bool(rec and int(rec.get("expires_at") or 0) > _now())


def www_authenticate_header() -> str:
    return (
        'Bearer resource_metadata="'
        f'{PUBLIC_BASE_URL}/.well-known/oauth-protected-resource"'
    )


# ---------------------------------------------------------------- discovery


def _authorization_server_metadata() -> dict:
    return {
        "issuer": PUBLIC_BASE_URL,
        "authorization_endpoint": f"{PUBLIC_BASE_URL}/oauth/authorize",
        "token_endpoint": f"{PUBLIC_BASE_URL}/oauth/token",
        "registration_endpoint": f"{PUBLIC_BASE_URL}/oauth/register",
        "revocation_endpoint": f"{PUBLIC_BASE_URL}/oauth/revoke",
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": [
            "client_secret_basic",
            "client_secret_post",
            "none",
        ],
        "revocation_endpoint_auth_methods_supported": [
            "client_secret_basic",
            "client_secret_post",
            "none",
        ],
        "scopes_supported": ["mcp", "offline_access"],
        "service_documentation": f"{PUBLIC_BASE_URL}/reels/docs",
    }


def _protected_resource_metadata() -> dict:
    return {
        "resource": MCP_RESOURCE_URL,
        "authorization_servers": [PUBLIC_BASE_URL],
        "scopes_supported": ["mcp"],
        "bearer_methods_supported": ["header"],
        "resource_name": "Reels Studio MCP",
        "resource_documentation": f"{PUBLIC_BASE_URL}/reels/docs",
    }


@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/reels/mcp")
async def oauth_protected_resource_metadata():
    resp = JSONResponse(_protected_resource_metadata())
    resp.headers["Cache-Control"] = "public, max-age=300"
    return resp


@router.get("/.well-known/oauth-authorization-server")
@router.get("/.well-known/oauth-authorization-server/reels/mcp")
@router.get("/.well-known/openid-configuration")
@router.get("/.well-known/openid-configuration/reels/mcp")
# Gemini appends the well-known path to whatever base URL it was given.
@router.get("/reels/.well-known/oauth-authorization-server")
@router.get("/reels/.well-known/openid-configuration")
@router.get("/reels/mcp/.well-known/oauth-authorization-server")
@router.get("/reels/mcp/.well-known/openid-configuration")
async def oauth_authorization_server_metadata():
    resp = JSONResponse(_authorization_server_metadata())
    resp.headers["Cache-Control"] = "public, max-age=300"
    return resp


# ---------------------------------------------------------------- registration


@router.post("/oauth/register")
async def oauth_register(request: Request):
    if _rate_limited("register", _client_ip(request), 20, 60):
        return _oauth_error("temporarily_unavailable", "Too many registrations", 429)

    try:
        body = await request.json()
    except Exception:
        return _oauth_error("invalid_client_metadata", "Body must be JSON")
    if not isinstance(body, dict):
        return _oauth_error("invalid_client_metadata", "Body must be a JSON object")

    redirect_uris = body.get("redirect_uris")
    if (
        not isinstance(redirect_uris, list)
        or not redirect_uris
        or not all(isinstance(uri, str) and _redirect_uri_allowed(uri) for uri in redirect_uris)
    ):
        return _oauth_error(
            "invalid_redirect_uri",
            "redirect_uris must contain allowed HTTPS callback URLs.",
        )

    requested_method = str(body.get("token_endpoint_auth_method") or "client_secret_basic")
    if requested_method not in ("client_secret_basic", "client_secret_post", "none"):
        return _oauth_error(
            "invalid_client_metadata",
            "Unsupported token_endpoint_auth_method; use client_secret_basic, "
            "client_secret_post, or none.",
        )

    client_id = f"rc_{secrets.token_urlsafe(18)}"
    client_secret = "" if requested_method == "none" else secrets.token_urlsafe(32)
    now = _now()
    client = {
        "client_id": client_id,
        "client_secret_hash": _hash(client_secret) if client_secret else "",
        "client_name": str(body.get("client_name") or "MCP client")[:120],
        "redirect_uris": list(dict.fromkeys(redirect_uris)),
        "token_endpoint_auth_method": requested_method,
        "grant_types": ["authorization_code", "refresh_token"],
        "scope": str(body.get("scope") or "mcp")[:500],
        "created_at": now,
        "last_authorized_at": 0,
    }
    with _store_lock:
        store = _load_store()
        store["clients"][client_id] = client
        _save_store(store)

    result = {
        "client_id": client_id,
        "client_id_issued_at": now,
        "client_name": client["client_name"],
        "redirect_uris": client["redirect_uris"],
        "grant_types": client["grant_types"],
        "response_types": ["code"],
        "token_endpoint_auth_method": requested_method,
        "scope": client["scope"],
    }
    if client_secret:
        result["client_secret"] = client_secret
        result["client_secret_expires_at"] = 0
    return _json_no_store(result, status_code=201)


# ---------------------------------------------------------------- authorization


_CONSENT_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Authorize MCP client</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center;
         background: #0b0f19; color: #e5e7eb;
         font: 15px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }
  main { width: min(460px, calc(100vw - 32px)); background: #111827;
         border: 1px solid #1f2937; border-radius: 14px; padding: 28px; }
  h1 { margin: 0 0 4px; font-size: 20px; letter-spacing: .2px; }
  .lead { margin: 0 0 18px; color: #9ca3af; }
  .lead strong { color: #f9fafb; }
  .box { background: #0d131f; border: 1px solid #1f2937; border-radius: 10px;
         padding: 12px 14px; margin: 0 0 16px; }
  .box p { margin: 6px 0; display: grid; grid-template-columns: 84px 1fr; gap: 8px; }
  .box span { color: #9ca3af; font-size: 12px; text-transform: uppercase;
              letter-spacing: .6px; padding-top: 2px; }
  code { color: #c7d2fe; word-break: break-all; font-size: 12px; }
  label { display: block; margin: 0 0 6px; color: #d1d5db; font-size: 13px; }
  input[type=password] { width: 100%; padding: 10px 12px; border-radius: 8px;
                         border: 1px solid #374151; background: #0d131f; color: #f9fafb;
                         font-size: 15px; }
  .actions { display: flex; gap: 10px; margin-top: 18px; }
  button { flex: 1; padding: 10px 14px; border-radius: 8px; border: 1px solid transparent;
           font-size: 14px; font-weight: 600; cursor: pointer; }
  button[value=allow] { background: #4f46e5; color: white; }
  button.secondary { background: transparent; border-color: #374151; color: #d1d5db; }
  .error { background: rgba(239,68,68,.12); border: 1px solid rgba(239,68,68,.4);
           color: #fca5a5; border-radius: 8px; padding: 10px 12px; margin: 0 0 14px;
           font-size: 13px; }
  .note { color: #6b7280; font-size: 12px; margin: 16px 0 0; }
</style>
</head>
<body>
<main>
  <h1>Reels Studio</h1>
  <p class="lead"><strong>$client</strong> wants to connect to your Reels Studio MCP server.</p>
  <div class="box">
    <p><span>Redirect</span><code>$redirect</code></p>
    <p><span>Scope</span><code>$scope</code></p>
  </div>
  $error
  <form method="post" action="/oauth/authorize">
    $hidden
    <label for="password">Server password</label>
    <input id="password" name="password" type="password" autocomplete="current-password" required autofocus>
    <div class="actions">
      <button type="submit" name="action" value="deny" class="secondary">Deny</button>
      <button type="submit" name="action" value="allow">Allow</button>
    </div>
  </form>
  <p class="note">Use REELS_OAUTH_PASSWORD (or REELS_API_KEY when unset). Only approve if you started this from Gemini.</p>
</main>
</body>
</html>"""


def _render_consent(
    params: Dict[str, str], client: dict, error: str = "", status_code: int = 200
) -> HTMLResponse:
    hidden = "".join(
        f'<input type="hidden" name="{html.escape(key)}" value="{html.escape(value)}">'
        for key, value in params.items()
        if value
    )
    body = Template(_CONSENT_TEMPLATE).safe_substitute(
        client=html.escape(str(client.get("client_name") or client.get("client_id"))),
        redirect=html.escape(params.get("redirect_uri", "")),
        scope=html.escape(params.get("scope") or "mcp"),
        hidden=hidden,
        error=f'<p class="error">{html.escape(error)}</p>' if error else "",
    )
    resp = HTMLResponse(body, status_code=status_code)
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Frame-Options"] = "DENY"
    return resp


def _render_authorize_error(message: str, status_code: int = 400) -> HTMLResponse:
    body = (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<title>Authorization error</title></head>"
        "<body style=\"font:15px/1.5 system-ui;background:#0b0f19;color:#e5e7eb;"
        "padding:40px;max-width:640px;margin:auto\">"
        "<h1 style=\"font-size:20px\">Authorization error</h1>"
        f"<p style=\"color:#fca5a5\">{html.escape(message)}</p></body></html>"
    )
    return HTMLResponse(body, status_code=status_code)


def _authorize_from_store(
    params: Dict[str, str], store: Dict[str, Any]
) -> Tuple[Optional[dict], Optional[str]]:
    return _validate_authorization(params, store)


@router.get("/oauth/authorize")
async def oauth_authorize(request: Request):
    params = _authorization_params(request.query_params)
    with _store_lock:
        store = _load_store()
    client, error = _authorize_from_store(params, store)
    if error or not client:
        return _render_authorize_error(error or "Invalid authorization request")
    return _render_consent(params, client)


@router.post("/oauth/authorize")
async def oauth_authorize_consent(request: Request):
    form = await request.form()
    params = _authorization_params(form)
    with _store_lock:
        store = _load_store()
        client, error = _authorize_from_store(params, store)
        if error or not client:
            return _render_authorize_error(error or "Invalid authorization request")

        if str(form.get("action") or "allow") == "deny":
            payload = {"error": "access_denied"}
            if params.get("state"):
                payload["state"] = params["state"]
            return _redirect_with(params["redirect_uri"], payload)

        if not _password_ok(str(form.get("password") or "")):
            if _rate_limited("authorize", _client_ip(request), 10, 300):
                return _render_authorize_error(
                    "Too many failed attempts. Try again later.", status_code=429
                )
            return _render_consent(params, client, error="Incorrect password.", status_code=401)

        raw_code = secrets.token_urlsafe(32)
        store["codes"][_hash(raw_code)] = {
            "client_id": client["client_id"],
            "redirect_uri": params["redirect_uri"],
            "code_challenge": params["code_challenge"],
            "code_challenge_method": "S256",
            "scope": params.get("scope") or "mcp",
            "resource": params.get("resource") or "",
            "expires_at": _now() + CODE_TTL,
        }
        client["last_authorized_at"] = _now()
        _save_store(store)

    payload = {"code": raw_code}
    if params.get("state"):
        payload["state"] = params["state"]
    return _redirect_with(params["redirect_uri"], payload)


# ---------------------------------------------------------------- tokens


@router.post("/oauth/token")
async def oauth_token(request: Request):
    try:
        form = await request.form()
    except Exception:
        return _oauth_error("invalid_request", "Body must be form-encoded")

    grant_type = str(form.get("grant_type") or "")
    if grant_type not in ("authorization_code", "refresh_token"):
        return _oauth_error("unsupported_grant_type", "Unsupported grant_type")

    with _store_lock:
        store = _load_store()
        client, auth_error = _client_auth(request, form, store)
        if auth_error is not None or not client:
            return auth_error
        client_id = client["client_id"]

        if grant_type == "authorization_code":
            raw_code = str(form.get("code") or "")
            redirect_uri = str(form.get("redirect_uri") or "")
            verifier = str(form.get("code_verifier") or "")
            code_rec = store["codes"].get(_hash(raw_code)) if raw_code else None
            if not code_rec:
                return _oauth_error("invalid_grant", "Unknown or already used code")
            if int(code_rec.get("expires_at") or 0) <= _now():
                store["codes"].pop(_hash(raw_code), None)
                _save_store(store)
                return _oauth_error("invalid_grant", "Authorization code expired")
            if code_rec.get("client_id") != client_id:
                return _oauth_error("invalid_grant", "Code was issued to another client")
            if redirect_uri != code_rec.get("redirect_uri"):
                return _oauth_error("invalid_grant", "redirect_uri does not match")
            if not _verify_pkce(verifier, code_rec.get("code_challenge", "")):
                return _oauth_error("invalid_grant", "PKCE verification failed")

            resource = str(form.get("resource") or code_rec.get("resource") or "")
            if not _resource_allowed(resource):
                return _oauth_error("invalid_target", "Unsupported resource")
            if code_rec.get("resource") and resource and (
                resource.rstrip("/") != code_rec["resource"].rstrip("/")
            ):
                return _oauth_error("invalid_target", "Resource does not match the code")

            store["codes"].pop(_hash(raw_code), None)
            access_token, refresh_token = _issue_tokens(
                store, client_id, code_rec.get("scope") or "mcp", resource
            )
            _save_store(store)
            return _json_no_store(
                {
                    "access_token": access_token,
                    "token_type": "Bearer",
                    "expires_in": ACCESS_TTL,
                    "refresh_token": refresh_token,
                    "scope": code_rec.get("scope") or "mcp",
                }
            )

        # grant_type == "refresh_token"
        raw_refresh = str(form.get("refresh_token") or "")
        refresh_hash = _hash(raw_refresh) if raw_refresh else ""
        refresh_rec = store["refresh_tokens"].get(refresh_hash)
        if not refresh_rec:
            return _oauth_error("invalid_grant", "Unknown refresh token")
        if int(refresh_rec.get("expires_at") or 0) <= _now():
            store["refresh_tokens"].pop(refresh_hash, None)
            _save_store(store)
            return _oauth_error("invalid_grant", "Refresh token expired")
        if refresh_rec.get("client_id") != client_id:
            return _oauth_error("invalid_grant", "Refresh token was issued to another client")

        resource = str(form.get("resource") or refresh_rec.get("resource") or "")
        if not _resource_allowed(resource):
            return _oauth_error("invalid_target", "Unsupported resource")

        # Google's Gemini guidance: do not rotate the refresh token, or the
        # connector unlinks. Extend its expiry and return the same value.
        now = _now()
        refresh_rec["expires_at"] = now + REFRESH_TTL
        access_token = secrets.token_urlsafe(32)
        store["access_tokens"][_hash(access_token)] = {
            "client_id": client_id,
            "scope": refresh_rec.get("scope") or "mcp",
            "resource": resource,
            "created_at": now,
            "expires_at": now + ACCESS_TTL,
        }
        _save_store(store)
        return _json_no_store(
            {
                "access_token": access_token,
                "token_type": "Bearer",
                "expires_in": ACCESS_TTL,
                "refresh_token": raw_refresh,
                "scope": refresh_rec.get("scope") or "mcp",
            }
        )


@router.post("/oauth/revoke")
async def oauth_revoke(request: Request):
    try:
        form = await request.form()
    except Exception:
        return _oauth_error("invalid_request", "Body must be form-encoded")

    raw_token = str(form.get("token") or "")
    if not raw_token:
        return _oauth_error("invalid_request", "Missing token")

    token_hash = _hash(raw_token)
    with _store_lock:
        store = _load_store()
        client, _auth_error = _client_auth(request, form, store)
        client_id = client["client_id"] if client else ""
        removed = False
        for bucket in ("access_tokens", "refresh_tokens"):
            rec = store[bucket].get(token_hash)
            if rec and (not client_id or rec.get("client_id") == client_id):
                store[bucket].pop(token_hash, None)
                removed = True
        if removed:
            _save_store(store)

    # RFC 7009: unknown tokens also return 200.
    return _json_no_store({})
