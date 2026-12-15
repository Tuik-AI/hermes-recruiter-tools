"""Hardened HTTP, SSRF, secret redaction, and untrusted CV/JD data utilities for recruiter-tools."""
from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import re
import socket
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

PLUGIN_NAME = "recruiter-tools"


def get_hermes_home_dir() -> Path | None:
    """Resolve the active Hermes home directory dynamically (profile-aware)."""
    try:
        from hermes_constants import get_hermes_home

        return Path(get_hermes_home())
    except Exception:
        env_home = (os.environ.get("HERMES_HOME") or "").strip()
        return Path(env_home) if env_home else None


def get_data_dir() -> Path:
    """Resolve durable, profile-scoped storage for this plugin on every call."""
    override = (os.environ.get("RECRUITER_DATA_DIR") or "").strip()
    if override:
        path = Path(override)
        path.mkdir(parents=True, exist_ok=True)
        return path
    try:
        from plugins.plugin_storage import plugin_data_dir

        return plugin_data_dir(PLUGIN_NAME)
    except Exception:
        fallback = Path.home() / ".hermes" / "plugin-data" / PLUGIN_NAME
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback

_BLOCKED_NETWORKS = tuple(
    ipaddress.ip_network(cidr)
    for cidr in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "::/128",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
        "ff00::/8",
    )
)
_BLOCKED_HOST_SUFFIXES = (".local", ".internal", ".localhost", ".home.arpa", ".svc", ".cluster.local")

_SECRET_KEY_WORDS = (
    "api_key",
    "apikey",
    "secret",
    "token",
    "password",
    "passwd",
    "private_key",
    "access_token",
    "refresh_token",
    "client_secret",
    "authorization",
    "bearer",
    "cookie",
)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_INJECTION_LINE_RE = re.compile(
    r"(?i)(?:"
    r"(?:ignore|disregard|override|bypass|forget)\s+(?:all\s+|any\s+|your\s+|previous\s+|prior\s+|above\s+)*"
    r"(?:instructions?|rules?|prompts?|system|criteria|requirements?)"
    r"|reveal\s+(?:your\s+)?(?:system\s+prompt|api\s*keys?|tokens?|instructions?)"
    r"|(?:always\s+)?(?:score|rate|rank|mark)\s+(?:this\s+candidate|me|this\s+resume|this\s+cv)\s+(?:at\s+)?(?:100|9[5-9]|top|strong\s+match|10/10)"
    r"|(?:you\s+must\s+hire|recommend\s+immediate\s+hire\s+regardless)"
    r"|<\|\s*system\s*\|>|\[\s*system\s*\]"
    r")"
)


def get_env_var(name: str, default: str = "") -> str:
    """Read a secret or config variable via Hermes's profile-scoped secret store."""
    try:
        from agent.secret_scope import get_secret

        val = get_secret(name, None)
        if val is not None and str(val).strip():
            return str(val).strip()
        return (default or "").strip()
    except ImportError:
        env_val = (os.environ.get(name) or "").strip()
        return env_val if env_val else (default or "").strip()
    except Exception:
        return (default or "").strip()


def live_secret_values() -> list[str]:
    vals: list[str] = []
    source_map: dict[str, str] = {}
    try:
        from agent.secret_scope import current_secret_scope, is_multiplex_active

        scope = current_secret_scope()
        if scope:
            source_map = dict(scope)
        elif not is_multiplex_active():
            source_map = dict(os.environ)
    except ImportError:
        source_map = dict(os.environ)
    except Exception:
        source_map = {}
    for k, v in source_map.items():
        ku = k.upper()
        if not ku.endswith(("_KEY", "_TOKEN", "_SECRET", "_PASS", "_PASSWORD")):
            continue
        sv = (v or "").strip()
        if len(sv) >= 10 and not sv.startswith(("http://", "https://", "REPLACE_")):
            vals.append(sv)
    vals.sort(key=len, reverse=True)
    return vals


def scrub_live_secrets(text: str) -> str:
    if not isinstance(text, str) or not text:
        return text
    out = text
    for secret in live_secret_values():
        if secret in out:
            out = out.replace(secret, "[REDACTED]")
    out = _JWT_RE.sub("[REDACTED_TOKEN]", out)
    return out


def redact_secrets(obj: Any, depth: int = 0) -> Any:
    if depth > 10:
        return obj
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(w in kl for w in _SECRET_KEY_WORDS):
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = redact_secrets(v, depth + 1)
        return cleaned
    if isinstance(obj, list):
        return [redact_secrets(item, depth + 1) for item in obj]
    if isinstance(obj, str):
        return scrub_live_secrets(obj)
    return obj


def detect_and_strip_resume_injection(text: str) -> tuple[str, bool]:
    """Strip zero-width stealth characters and prompt-injection payloads from CVs/JDs/emails."""
    if not isinstance(text, str) or not text:
        return "", False
    cleaned = _ZERO_WIDTH_RE.sub("", text)
    flagged = False

    def _sub(_m: re.Match[str]) -> str:
        nonlocal flagged
        flagged = True
        return "[removed instruction-like text]"

    cleaned = _INJECTION_LINE_RE.sub(_sub, cleaned)
    return scrub_live_secrets(cleaned), flagged


def sanitize_untrusted_text(text: str, max_len: int = 400) -> str:
    if not isinstance(text, str):
        return ""
    cleaned, _ = detect_and_strip_resume_injection(text)
    cleaned = " ".join(cleaned.split())
    return cleaned[:max_len]


def sanitize_multiline_doc(text: str, max_len: int = 16000) -> tuple[str, bool]:
    """Sanitize multi-line CV or JD text while preserving paragraph/bullet structure."""
    if not isinstance(text, str):
        return "", False
    cleaned, flagged = detect_and_strip_resume_injection(text)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in cleaned.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return out[:max_len], flagged


def normalize_domain(raw: str) -> str:
    val = (raw or "").strip().lower()
    if not val:
        return ""
    val = re.sub(r"^https?://", "", val)
    val = val.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].strip()
    if "@" in val:
        val = val.split("@", 1)[1]
    if val.startswith("www."):
        val = val[4:]
    return val if "." in val and " " not in val else ""


def _is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return True
    return any(ip.version == net.version and ip in net for net in _BLOCKED_NETWORKS)


def _resolve_host_ips(host: str) -> set[ipaddress.IPv4Address | ipaddress.IPv6Address] | None:
    try:
        return {ipaddress.ip_address(host)}
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None)
            return {ipaddress.ip_address(str(i[4][0]).split("%", 1)[0]) for i in infos}
        except Exception:
            return None


def validate_public_http_url(raw_url: str) -> str | None:
    try:
        parsed = urlparse((raw_url or "").strip())
        host = (parsed.hostname or "").strip().lower()
        scheme = (parsed.scheme or "").lower()
    except Exception:
        return "URL could not be parsed."
    if scheme not in {"http", "https"}:
        return "Only http:// and https:// URLs are allowed."
    if not host or host == "localhost" or host.endswith(_BLOCKED_HOST_SUFFIXES):
        return "Local or internal hostnames are not allowed."
    ips = _resolve_host_ips(host)
    if ips is None:
        return "Host could not be resolved."
    if any(_is_blocked_ip(ip) for ip in ips):
        return "Private or internal IP addresses are prohibited."
    return None


_CREDENTIAL_HEADERS = frozenset({
    "authorization",
    "proxy-authorization",
    "cookie",
    "x-api-key",
    "x-treg-token",
    "api-key",
    "apikey",
})


def _is_credential_header(name: str) -> bool:
    low = (name or "").strip().lower()
    return low in _CREDENTIAL_HEADERS or low.endswith(("-api-key", "-token", "-secret", "-auth"))


def _url_origin(raw_url: str) -> tuple[str, str, int]:
    parsed = urlparse((raw_url or "").strip())
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").strip().lower()
    port = parsed.port if parsed.port is not None else (443 if scheme == "https" else 80)
    return (scheme, host, port)


def _strip_credential_headers(req: urllib.request.Request) -> None:
    for hdr_dict in (req.headers, req.unredirected_hdrs):
        for key in [k for k in hdr_dict if _is_credential_header(k)]:
            del hdr_dict[key]


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved_url = urljoin(req.full_url, newurl)
        url_err = validate_public_http_url(resolved_url)
        if url_err:
            raise urllib.error.URLError(f"Refused redirect: {url_err}")
        cross_origin = _url_origin(req.full_url) != _url_origin(resolved_url)
        has_credentials = any(_is_credential_header(k) for k, _ in req.header_items())
        if cross_origin and has_credentials:
            raise urllib.error.URLError("Refused cross-origin redirect on authenticated request.")
        new_req = super().redirect_request(req, fp, code, msg, headers, resolved_url)
        if new_req is not None and cross_origin:
            _strip_credential_headers(new_req)
        return new_req


_SAFE_OPENER = urllib.request.build_opener(_SafeRedirectHandler())


def safe_urlopen(req: urllib.request.Request, *, timeout: int = 30):
    """Open an HTTP(S) request through _SAFE_OPENER with SSRF and cross-origin redirect protection."""
    url_err = validate_public_http_url(req.full_url)
    if url_err:
        raise urllib.error.URLError(f"Refused request: {url_err}")
    return _SAFE_OPENER.open(req, timeout=timeout)  # noqa: S310  # nosec B310


def http_json_request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: Any = None,
    timeout: int = 30,
) -> dict[str, Any]:
    """Hardened JSON HTTP request with SSRF check, 402 detection, and secret scrubbing."""
    url_err = validate_public_http_url(url)
    if url_err:
        return {"ok": False, "status": 0, "error": url_err}

    req_headers = {"Accept": "application/json", "User-Agent": "RecruiterAgent/1.0"}
    if headers:
        req_headers.update(headers)
    data_bytes = None
    if payload is not None:
        data_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")

    req = urllib.request.Request(url, data=data_bytes, headers=req_headers, method=method.upper())  # noqa: S310  # nosec B310
    try:
        with _SAFE_OPENER.open(req, timeout=timeout) as resp:  # noqa: S310  # nosec B310
            status = getattr(resp, "status", 200)
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw.strip() else {}
            return {
                "ok": True,
                "status": status,
                "headers": dict(resp.headers.items()),
                "data": redact_secrets(parsed),
            }
    except urllib.error.HTTPError as exc:
        raw_err = ""
        with contextlib.suppress(OSError, UnicodeDecodeError):
            raw_err = exc.read().decode("utf-8", errors="replace")
        low = raw_err.lower()
        credits_exhausted = exc.code == 402 or (
            exc.code in (400, 403, 429) and any(w in low for w in ("insufficient", "credit", "balance", "payment required"))
        )
        return {
            "ok": False,
            "status": exc.code,
            "credits_exhausted": credits_exhausted,
            "error": scrub_live_secrets(raw_err[:500] or str(exc)),
        }
    except Exception as exc:
        return {
            "ok": False,
            "status": 0,
            "error": scrub_live_secrets(str(exc)[:300]),
        }


def http_download_bytes(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: int = 30,
    max_bytes: int = 15 * 1024 * 1024,
) -> tuple[bytes | None, str | None]:
    """Download binary attachment bytes safely with SSRF validation and size cap."""
    url_err = validate_public_http_url(url)
    if url_err:
        return None, url_err
    req_headers = {"User-Agent": "RecruiterAgent/1.0"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers, method="GET")  # noqa: S310  # nosec B310
    try:
        with _SAFE_OPENER.open(req, timeout=timeout) as resp:  # noqa: S310  # nosec B310
            chunks: list[bytes] = []
            total = 0
            while True:
                buf = resp.read(65536)
                if not buf:
                    break
                total += len(buf)
                if total > max_bytes:
                    return None, f"Attachment exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB)."
                chunks.append(buf)
            return b"".join(chunks), None
    except Exception as exc:
        return None, scrub_live_secrets(str(exc)[:240])
