"""Shared portable v1 rules. Keep the wire format independent of SQLite and the CLI."""

import hashlib
import json

from .conflicts import normalize_key, normalize_value
from .secret_filter import reject_secrets

PORTABLE_FORMAT = "agentmemory-portable"
PORTABLE_SCHEMA_VERSION = 1
MAX_IMPORT_BYTES = 8 * 1024 * 1024
MAX_IMPORT_RECORDS = 5000
_DECISION_KEYS = frozenset({"title", "body", "decision_key", "decision_value"})
_ERROR_KEYS = frozenset({"error", "solution"})


class PortableValidationError(ValueError):
    """A portable bundle cannot be read or written safely."""


def _clean_text(value, label: str, max_len: int) -> str:
    if not isinstance(value, str):
        raise PortableValidationError(f"Expected string for {label}.")
    cleaned = value.strip()
    if not 0 < len(cleaned) <= max_len:
        raise PortableValidationError(f"{label} must be 1–{max_len} characters.")
    reject_secrets(cleaned)
    return cleaned


def check_count(count: int) -> None:
    if count > MAX_IMPORT_RECORDS:
        raise PortableValidationError(f"Bundle exceeds the {MAX_IMPORT_RECORDS} record limit.")


def check_size(size: int) -> None:
    if size > MAX_IMPORT_BYTES:
        raise PortableValidationError(f"Bundle exceeds the {MAX_IMPORT_BYTES // (1024 * 1024)} MiB limit.")


def clean_decision(entry: dict, idx: int) -> dict:
    if not isinstance(entry, dict) or not set(entry) <= _DECISION_KEYS:
        raise PortableValidationError(f"Decision #{idx} contains invalid or unsupported fields.")
    title = _clean_text(entry.get("title"), f"decision #{idx} title", 512)
    body = _clean_text(entry.get("body"), f"decision #{idx} body", 32768)
    d_key = entry.get("decision_key")
    d_val = entry.get("decision_value")
    if (d_key is None) != (d_val is None):
        raise PortableValidationError(f"Decision #{idx} must provide both decision_key and decision_value, or neither.")
    if d_key is not None and d_val is not None:
        if not isinstance(d_key, str) or not isinstance(d_val, str):
            raise PortableValidationError(f"Decision #{idx} key and value must be strings.")
        reject_secrets(d_key, d_val)
        try:
            d_key, d_val = normalize_key(d_key), normalize_value(d_val)
        except ValueError as exc:
            raise PortableValidationError(f"Decision #{idx} has an invalid key or value.") from exc
    return {
        "title": title,
        "body": body,
        "decision_key": d_key,
        "decision_value": d_val,
    }


def clean_error(entry: dict, idx: int) -> dict:
    if not isinstance(entry, dict) or set(entry) != _ERROR_KEYS:
        raise PortableValidationError(f"Error #{idx} contains invalid or unsupported fields.")
    err_text = _clean_text(entry.get("error"), f"error #{idx} message", 1024)
    sol_text = _clean_text(entry.get("solution"), f"error #{idx} solution", 4096)
    return {"error": err_text, "solution": sol_text}


def compute_portable_digest(records: dict[str, list[dict]]) -> str:
    """Return a deterministic SHA-256 hex digest over the portable schema header and records."""
    canonical = json.dumps(
        {
            "format": PORTABLE_FORMAT,
            "schema_version": PORTABLE_SCHEMA_VERSION,
            "records": records,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()
