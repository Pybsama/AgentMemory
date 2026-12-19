"""Local decision export formats and versioned, data-only template plugins."""

import json
import os
import re
from collections.abc import Callable, Iterable
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import indent

from .plugins.loader import parse, read_file, template_renderer
from .portable import (
    PORTABLE_FORMAT,
    PORTABLE_SCHEMA_VERSION,
    check_count,
    check_size,
    clean_decision,
    clean_error,
    compute_portable_digest,
)
from .secret_filter import reject_secrets

PORTABLE_INTEGRITY_NOTE = (
    "Detects accidental corruption; does not prove authorship or authenticity."
)


class Format(str, Enum):
    markdown = "markdown"
    jsonl = "jsonl"
    portable = "portable"


Record = dict[str, int | str]
Renderer = Callable[[Record], str]


def _markdown(record: Record) -> str:
    title = " ".join(str(record["title"]).split())
    title = re.sub(r"([^\w\s])", r"\\\1", title)
    body = indent(str(record["body"]), "    ")
    return f"## Decision {record['id']} — {title}\n\n{body}\n"


def _jsonl(record: Record) -> str:
    return json.dumps(record, ensure_ascii=False)


def renderer(output_format: Format | None, plugin: Path | None) -> Renderer:
    if plugin is not None:
        if output_format is not None:
            raise ValueError("Choose either --format or --plugin.")
        return template_renderer(parse(read_file(plugin)))
    return _jsonl if output_format == Format.jsonl else _markdown


def export_lines(records: Iterable[Record], render: Renderer) -> Iterable[str]:
    for record in records:
        reject_secrets(str(record["title"]), str(record["body"]))
        output = render(record)
        reject_secrets(output)
        yield output + "\n"


def write_export(destination: Path, records: Iterable[Record], render: Renderer) -> int:
    """Publish a complete UTF-8 snapshot without replacing an existing destination."""
    count = 0
    with TemporaryDirectory(dir=destination.parent, prefix=".agentmemory-") as staging:
        draft = Path(staging) / "export"
        draft.touch(mode=0o600, exist_ok=False)
        with draft.open("w", encoding="utf-8", newline="\n") as stream:
            for line in export_lines(records, render):
                stream.write(line)
                count += 1
        if count:
            os.link(draft, destination)
    return count


def write_portable_export(
    destination: Path,
    decisions: Iterable[dict],
    errors: Iterable[dict],
) -> dict[str, int | str]:
    """Publish a versioned, integrity-checked portable JSON bundle without replacing an existing file."""
    if destination.is_symlink():
        raise FileExistsError("Refusing to write through a symlink.")

    records = {"decisions": [], "errors": []}
    content_bytes = 0
    for group, items, keys, validate in (
        ("decisions", decisions, ("title", "body", "decision_key", "decision_value"), clean_decision),
        ("errors", errors, ("error", "solution"), clean_error),
    ):
        for index, item in enumerate(items, 1):
            check_count(len(records["decisions"]) + len(records["errors"]) + 1)
            # Database rows can contain internal metadata. Only export v1 fields.
            record = {key: item.get(key) for key in keys}
            validate(record, index)
            # Bound memory before building the full JSON envelope.
            content_bytes += sum(len(v.encode("utf-8")) for v in record.values() if v is not None)
            check_size(content_bytes)
            records[group].append(record)

    clean_decisions, clean_errors = records["decisions"], records["errors"]
    digest = compute_portable_digest(records)
    if not clean_decisions and not clean_errors:
        return {"decisions": 0, "errors": 0, "digest": digest}

    payload = {
        "format": PORTABLE_FORMAT,
        "schema_version": PORTABLE_SCHEMA_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z"),
        "records": records,
        "integrity": {
            "algorithm": "sha256",
            "digest": digest,
            "note": PORTABLE_INTEGRITY_NOTE,
        },
    }
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    raw = serialized.encode("utf-8")
    check_size(len(raw))
    reject_secrets(serialized)

    with TemporaryDirectory(dir=destination.parent, prefix=".agentmemory-") as staging:
        draft = Path(staging) / "portable.json"
        draft.touch(mode=0o600, exist_ok=False)
        draft.write_bytes(raw)
        os.link(draft, destination)
    return {"decisions": len(clean_decisions), "errors": len(clean_errors), "digest": digest}
