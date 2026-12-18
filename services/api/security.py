"""Security primitives: secret redaction, password/token hashing, JWT HS256, HMAC, diff guards."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from pathlib import PurePosixPath
from typing import Any

REDACTED = "[REDACTED]"

# Patterns ordered from most specific (multi-line blocks/tokens) to generic key=value pairs.
_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"
            r".*?"
            r"-----END (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----",
            re.DOTALL,
        ),
        REDACTED,
    ),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), REDACTED),
    (re.compile(r"\bASIA[0-9A-Z]{16}\b"), REDACTED),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,255}\b"), REDACTED),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,255}\b"), REDACTED),
    (re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_\-]{16,255}\b"), REDACTED),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,255}\b"), REDACTED),
    (re.compile(r"\b(?:sk|pk)_(?:live|test)_[A-Za-z0-9]{16,255}\b"), REDACTED),
    (
        re.compile(r"(?i)\b(authorization\s*[:=]\s*bearer\s+)[A-Za-z0-9\-._~+/]+=*"),
        rf"\1{REDACTED}",
    ),
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9\-._~+/]{12,}=*"), rf"\1{REDACTED}"),
    (re.compile(r"(?i)\b(basic\s+)[A-Za-z0-9+/]{8,}=*"), rf"\1{REDACTED}"),
    (re.compile(r"(?i)(://[^:/\s]+:)[^@/\s]+(@)"), rf"\1{REDACTED}\2"),
    (re.compile(r"\bfl_[A-Za-z0-9_\-]{16,128}\b"), REDACTED),
    (
        re.compile(
            r'(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|refresh[_-]?token|'
            r'client[_-]?secret|password|passwd|secret[_-]?key|private[_-]?key|token)'
            r'(\s*["\']?\s*[:=]\s*["\']?)([^\s"\',;}\]]{4,})'
        ),
        rf"\1\2{REDACTED}",
    ),
]

_SENSITIVE_DICT_KEYS = {
    "authorization",
    "cookie",
    "set-cookie",
    "x-api-key",
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "auth_token",
    "client_secret",
    "password",
    "passwd",
    "secret",
    "secret_key",
    "private_key",
    "token",
    "jwt",
    "id_token",
    "password_hash",
    "key_hash",
}


def redact_secrets(text: str) -> str:
    """Scrub known credentials, tokens, private keys, and sensitive assignments from text."""
    if not text:
        return text
    result = text
    for pattern, replacement in _SECRET_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def redact_obj(value: Any) -> Any:
    """Recursively redact secrets from nested dicts/lists/strings."""
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, dict):
        return {
            key: REDACTED if str(key).lower() in _SENSITIVE_DICT_KEYS else redact_obj(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact_obj(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_obj(item) for item in value)
    return value


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def hash_password(password: str) -> str:
    """Hash a password with scrypt and a random 16-byte salt."""
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${_b64url_encode(salt)}${_b64url_encode(derived)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, salt_b64, hash_b64 = stored.split("$", 2)
        if algo != "scrypt":
            return False
        salt = _b64url_decode(salt_b64)
        expected = _b64url_decode(hash_b64)
        derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(derived, expected)
    except Exception:
        return False


def create_access_token(
    *,
    secret: str,
    subject: str,
    tenant_id: str,
    role: str,
    email: str,
    ttl_s: int = 43200,
) -> str:
    """Create a standard HS256 JWT without third-party C dependencies."""
    issued = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": subject,
        "tenant_id": tenant_id,
        "role": role,
        "email": email,
        "iat": issued,
        "exp": issued + ttl_s,
        "jti": secrets.token_hex(12),
    }
    encoded_header = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    encoded_payload = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{encoded_header}.{encoded_payload}".encode("ascii")
    signature = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{encoded_header}.{encoded_payload}.{_b64url_encode(signature)}"


def verify_access_token(token: str, secret: str) -> dict[str, Any]:
    """Validate HS256 signature and expiration; raise ValueError on any failure."""
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("Malformed token")
    encoded_header, encoded_payload, encoded_sig = parts
    try:
        header = json.loads(_b64url_decode(encoded_header).decode("utf-8"))
        if header.get("alg") != "HS256":
            raise ValueError("Unsupported token algorithm")
        signing_input = f"{encoded_header}.{encoded_payload}".encode("ascii")
        expected_sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
        actual_sig = _b64url_decode(encoded_sig)
        if not hmac.compare_digest(actual_sig, expected_sig):
            raise ValueError("Invalid token signature")
        payload = json.loads(_b64url_decode(encoded_payload).decode("utf-8"))
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Invalid token encoding") from exc
    if not isinstance(payload, dict):
        raise ValueError("Invalid token payload")
    exp = payload.get("exp")
    if not isinstance(exp, (int, float)) or exp <= time.time():
        raise ValueError("Token expired")
    for field in ("sub", "tenant_id", "role"):
        if not isinstance(payload.get(field), str) or not payload[field]:
            raise ValueError(f"Missing claim: {field}")
    return payload


def generate_api_key() -> tuple[str, str, str]:
    """Return (plaintext_key, prefix, sha256_hash)."""
    raw = secrets.token_urlsafe(32)
    plaintext = f"fl_{raw}"
    prefix = plaintext[:12]
    return plaintext, prefix, hash_api_key(plaintext)


def hash_api_key(api_key: str) -> str:
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


def verify_github_signature(body: bytes, signature_header: str | None, secret: str) -> bool:
    """Verify GitHub X-Hub-Signature-256 HMAC header in constant time."""
    if not secret or not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip())


def validate_repo_path(path: str) -> str:
    """Normalize and reject path traversal, absolute paths, null bytes, or .git paths."""
    if not path or "\x00" in path or "\\" in path:
        raise ValueError("Invalid repository path")
    if path.startswith("/"):
        raise ValueError("Absolute paths are not allowed")
    normalized = PurePosixPath(path)
    parts = normalized.parts
    if not parts or any(part in ("", "..", ".git") for part in parts):
        raise ValueError("Path escapes repository boundary")
    return normalized.as_posix()


def extract_diff_paths(unified_diff: str) -> list[str]:
    """Extract and validate every target file path referenced by a unified diff."""
    paths: list[str] = []
    for line in unified_diff.splitlines():
        if line.startswith(("+++ ", "--- ")):
            target = line[4:].split("\t", 1)[0].strip()
            if target == "/dev/null":
                continue
            if target.startswith(("a/", "b/")):
                target = target[2:]
            validated = validate_repo_path(target)
            if validated not in paths:
                paths.append(validated)
    return paths


def validate_unified_diff(
    unified_diff: str,
    *,
    allowed_paths: list[str] | None = None,
    max_bytes: int = 64 * 1024,
) -> list[str]:
    """Ensure a candidate diff is bounded, parseable, and confined to allowlisted paths."""
    if not unified_diff or not unified_diff.strip():
        raise ValueError("Unified diff is empty")
    if len(unified_diff.encode("utf-8")) > max_bytes:
        raise ValueError("Unified diff exceeds maximum allowed size")
    if "@@" not in unified_diff or "--- " not in unified_diff or "+++ " not in unified_diff:
        raise ValueError("Malformed unified diff")
    paths = extract_diff_paths(unified_diff)
    if not paths:
        raise ValueError("Unified diff does not target any valid file path")
    if allowed_paths:
        allowed_norm = {validate_repo_path(p) for p in allowed_paths}
        for path in paths:
            if path not in allowed_norm:
                raise ValueError(f"Patch path '{path}' is outside the repository allowlist")
    return paths


class RateLimiter:
    """Thread-safe sliding-window in-memory rate limiter for auth and webhook endpoints."""

    def __init__(self, max_per_window: int = 60, window_s: float = 60.0) -> None:
        import threading

        self._lock = threading.Lock()
        self.max_per_window = max(1, max_per_window)
        self.window_s = window_s
        self._hits: dict[str, list[float]] = {}

    def allow(self, key: str) -> bool:
        now_t = time.monotonic()
        cutoff = now_t - self.window_s
        with self._lock:
            bucket = [ts for ts in self._hits.get(key, []) if ts > cutoff]
            if len(bucket) >= self.max_per_window:
                self._hits[key] = bucket
                return False
            bucket.append(now_t)
            self._hits[key] = bucket
            return True

