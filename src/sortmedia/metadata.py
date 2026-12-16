"""Strict ExifTool reads: an unreadable file is not a missing capture date."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess


class MetadataError(RuntimeError):
    """Metadata could not be read reliably; date fallback must not be used."""


def _diagnostics(output: str) -> str:
    try:
        records = json.loads(output)
    except (ValueError, TypeError):
        return ""
    if not isinstance(records, list):
        return ""
    messages = []
    for record in records:
        if not isinstance(record, dict):
            continue
        for key, value in record.items():
            if key.rsplit(":", 1)[-1] in {"Error", "Warning"}:
                messages.append(f"{record.get('SourceFile', 'unknown file')}: {key}: {value}")
    return "; ".join(messages)


def metadata_for_files(paths: list[Path]) -> dict[Path, dict[str, object]]:
    if not paths:
        return {}
    requested = {path.resolve() for path in paths}
    context = ", ".join(str(path) for path in sorted(requested)[:3])
    if len(requested) > 3:
        context += f" (+{len(requested) - 3} more files)"

    def failure(reason: str) -> MetadataError:
        return MetadataError(f"ExifTool metadata read failed for {context}: {reason[:4000]}. Date fallback was not used.")

    # ExifTool's argument file is line-based; never reinterpret part of a filename
    # as another file or an option.
    if any('\n' in str(path) or '\r' in str(path) for path in requested):
        raise failure("filenames containing line breaks cannot be read safely")
    try:
        result = subprocess.run(
            ["exiftool", "-json", "-api", "QuickTimeUTC=1", "-@", "-"],
            check=True, capture_output=True, text=True,
            input="\n".join(str(path.resolve()) for path in paths) + "\n",
        )
    except FileNotFoundError as error:
        raise failure("ExifTool is not installed or is not available in PATH") from error
    except subprocess.CalledProcessError as error:
        detail = _diagnostics(error.stdout or "")
        stderr = (error.stderr or "").strip()
        raise failure(f"exit status {error.returncode}; " + ("; ".join(part for part in (detail, stderr) if part) or "no diagnostic output")) from error
    except (OSError, UnicodeError) as error:
        raise failure(str(error)) from error

    # Treat warnings as unreliable reads too: they can describe truncated or
    # damaged metadata even when ExifTool exits successfully.
    diagnostic = _diagnostics(result.stdout)
    # A successful multi-file read writes a count to stderr. Accept only that
    # known informational line; all other diagnostics still fail closed.
    stderr = "\n".join(
        line for line in result.stderr.splitlines()
        if line.strip() and not re.fullmatch(r"\s*\d+ image files read\s*", line)
    )
    if diagnostic or stderr:
        raise failure("; ".join(part for part in (diagnostic, stderr) if part))
    try:
        values = json.loads(result.stdout)
    except (ValueError, TypeError) as error:
        raise failure("invalid JSON response") from error
    if not isinstance(values, list):
        raise failure("expected a JSON array of file records")
    metadata: dict[Path, dict[str, object]] = {}
    for record in values:
        if not isinstance(record, dict) or not isinstance(record.get("SourceFile"), str) or not record["SourceFile"]:
            raise failure("invalid file record or missing SourceFile")
        try:
            source = Path(record["SourceFile"]).resolve()
        except (OSError, ValueError) as error:
            raise failure("invalid SourceFile path") from error
        if source not in requested:
            raise failure(f"unexpected file record: {source}")
        if source in metadata:
            raise failure(f"duplicate file record: {source}")
        metadata[source] = record
    missing = requested - metadata.keys()
    if missing:
        raise failure("missing file records: " + ", ".join(str(path) for path in sorted(missing)))
    return metadata
