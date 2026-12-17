from __future__ import annotations

from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
from typing import Callable
import uuid

from .fileops import IntegrityError, move_no_replace, sync_directory
from .locking import lock_directories
from .journal_store import RunState, read as read_sqlite, save as save_sqlite


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _identity(path: Path) -> list[int]:
    info = path.lstat()
    return [info.st_dev, info.st_ino]


def _save_json(path: Path, data: dict) -> None:
    if isinstance(data, RunState):
        save_sqlite(path, data)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=f".{path.stem}-", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(data, indent=2) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        temporary.unlink(missing_ok=True)


def _lock(path: Path):
    stream = path.with_suffix(".lock").open("a")
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as error:
        stream.close()
        raise ValueError("Run is active or another undo is in progress") from error
    return stream


class RunJournal:
    def __init__(self, state_root: Path, operation: str, *, run_id: str | None = None, purpose: str | None = None) -> None:
        if run_id is not None and (Path(run_id).name != run_id or run_id in {"", ".", ".."}):
            raise ValueError("Invalid run ID")
        self.state_root = state_root
        self.history_dir = state_root / "history"
        self.history_dir.mkdir(parents=True, exist_ok=True)
        sync_directory(self.history_dir.parent)
        sync_directory(self.history_dir.parent.parent)
        self.run_id = run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
        self.path = self.history_dir / f"{self.run_id}.sqlite3"
        self._lock_stream = _lock(self.path)
        if self.path.exists() or self.path.is_symlink() or self.path.with_suffix(".json").exists() or self.path.with_suffix(".json").is_symlink():
            self.close()
            raise FileExistsError(f"Run history already exists: {self.path}")
        self.data = RunState({
            "schema_version": 3, "run_id": self.run_id, "started_at": _now(),
            "operation": operation, "status": "running", "entries": [],
        })
        if purpose is not None:
            self.data["purpose"] = purpose
        created_identity = None
        try:
            descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            try:
                info = os.fstat(descriptor)
                created_identity = (info.st_dev, info.st_ino)
            finally:
                os.close(descriptor)
            self._save()
        except BaseException:
            # Initialization cannot have changed media. Remove only our own
            # incomplete DB, while retaining the run lock during cleanup.
            self.data.close()
            try:
                info = self.path.lstat()
                if created_identity == (info.st_dev, info.st_ino):
                    self.path.unlink()
            except FileNotFoundError:
                pass
            finally:
                self.close()
            raise

    def _save(self) -> None:
        _save_json(self.path, self.data)

    def perform(self, operation: str, source: Path, destination: Path, digest: str, action: Callable, *, original_photo: Path | None = None) -> None:
        """Persist intent and publication identity before changing file names."""
        entry = {
            "operation": operation, "source": str(source.absolute()),
            "destination": str(destination.absolute()), "sha256": digest,
            "source_identity": _identity(source), "state": "pending",
        }
        if original_photo is not None:
            entry["original_photo"] = str(original_photo.absolute())
        entry = self.data.append_entry(entry)
        self._save()

        def publishing(path: Path) -> None:
            # The published inode is known before rename, even for cross-device copies.
            entry["destination_identity"] = _identity(path)
            entry["publication_path"] = str(path.absolute())
            self._save()

        try:
            action(source, destination, before_publish=publishing, expected_digest=digest)
        except IntegrityError as error:
            entry["integrity_error"] = str(error)
            self._save()
            raise
        entry["state"] = "applied"
        self._save()

    def add(self, operation: str, source: Path, destination: Path, digest: str) -> None:
        """Compatibility helper for already-completed operations."""
        self.data.append_entry({
            "operation": operation, "source": str(source.absolute()),
            "destination": str(destination.absolute()), "sha256": digest,
            "state": "applied", "destination_identity": _identity(destination),
        })
        self._save()

    def rollback_since(self, start: int) -> None:
        _reverse_entries(self.data, self.path, list(range(start, len(self.data["entries"]))))

    def finish(self, status: str = "complete") -> None:
        self.data["status"] = status
        self.data["finished_at"] = _now()
        try:
            self._save()
        finally:
            self.close()

    def close(self) -> None:
        if isinstance(getattr(self, "data", None), RunState):
            self.data.close()
        if self._lock_stream is not None:
            self._lock_stream.close()
            self._lock_stream = None

    def __del__(self) -> None:
        if getattr(self, "_lock_stream", None) is not None:
            self.close()


def list_runs(state_root: Path) -> list[dict]:
    runs = []
    for path in sorted([*(state_root / "history").glob("*.json"), *(state_root / "history").glob("*.sqlite3")], reverse=True):
        try:
            run = read_sqlite(path) if path.suffix == ".sqlite3" else json.loads(path.read_text(encoding="utf-8"))
            if isinstance(run, dict):
                runs.append(run)
        except (OSError, json.JSONDecodeError):
            continue
    return runs


def _snapshot(path: Path) -> dict | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    return {
        "identity": [info.st_dev, info.st_ino],
        "digest": file_sha256(path) if stat.S_ISREG(info.st_mode) else None,
    }


def _plan_reverse(entries: list[dict], indices: list[int]) -> list[tuple[int, str]]:
    """Validate all prerequisites before undo, simulating chained rename paths."""
    virtual: dict[Path, dict | None] = {}
    restored = {entry["source"]: entry["undo_destination_identity"] for entry in entries if "undo_destination_identity" in entry}

    def read(path: Path) -> dict | None:
        if path not in virtual:
            virtual[path] = _snapshot(path)
        return virtual[path]

    def matches(value: dict | None, digest: str, identity=None) -> bool:
        return value is not None and value["digest"] == digest and (identity is None or value.get("restored") or value["identity"] == identity)

    plan = []
    for index in reversed(indices):
        entry = entries[index]
        if entry.get("state") == "undone":
            continue
        operation = entry.get("operation")
        if operation not in {"copy", "move"}:
            raise ValueError(f"Unsupported history operation: {operation}")
        source, destination = Path(entry["source"]), Path(entry["destination"])
        digest = entry["sha256"]
        if source == destination:
            raise ValueError("Invalid history: source and destination are identical")
        original, current = read(source), read(destination)
        removal = Path(entry["undo_removal_path"]) if entry.get("undo_removal_path") else None
        staged_removal = read(removal) if removal is not None else None
        if staged_removal is not None:
            if not matches(staged_removal, digest, entry.get("undo_removal_identity")):
                raise ValueError(f"Cannot undo; removal staging ownership is uncertain: {removal}")
            current = staged_removal
        pending = entry.get("state") == "pending"
        owned = matches(current, digest, entry.get("destination_identity")) and (not pending or entry.get("destination_identity") is not None)
        if not owned and matches(current, digest, restored.get(str(destination))):
            # Only accept this alternative if a recorded inverse operation owns it.
            owned = str(destination) in restored
        action = None
        original_unchanged = matches(original, digest, entry.get("source_identity"))
        same_inode = current is not None and current["identity"] == entry.get("source_identity")
        if entry.get("integrity_error") and operation == "copy" and owned and not original_unchanged:
            raise ValueError(f"Cannot undo; source changed after an integrity failure: {source}")
        if pending and original_unchanged and (not owned or same_inode):
            action = "none"  # Publication never happened; leave unrelated targets alone.
        elif entry.get("undo_started") and current is None:
            if operation == "copy" or (entry.get("undo_destination_identity") and matches(original, digest, entry["undo_destination_identity"])):
                action = "none"
        if action is None:
            if current is None:
                raise ValueError(f"Cannot undo; destination is missing: {destination}")
            if not owned:
                raise ValueError(f"Cannot undo; destination content changed or ownership is uncertain: {destination}")
            if operation == "copy":
                action = "remove"
            elif original is None:
                action = "move"
            elif pending and matches(original, digest, entry.get("source_identity")):
                action = "remove"  # Cross-device publication completed, source removal did not.
            elif entry.get("undo_started") and entry.get("undo_destination_identity") and matches(original, digest, entry["undo_destination_identity"]):
                action = "remove"  # Cross-device undo published the original but did not remove its input.
            else:
                raise ValueError(f"Cannot undo; original path is occupied: {source}")
        if action in {"move", "remove"}:
            virtual[removal if staged_removal is not None else destination] = None
        if action == "move":
            virtual[source] = {**current, "restored": True}
        plan.append((index, action))
    return plan


def _remove_owned(entry: dict, destination: Path, run: dict, journal_path: Path) -> None:
    """Claim a deletion candidate privately and revalidate it before unlinking.

    A replacement racing the claim is preserved and restored where possible.
    The private path is journaled before claiming, so a killed undo can resume.
    """
    removal = Path(entry["undo_removal_path"]) if entry.get("undo_removal_path") else None
    if removal is None or not os.path.lexists(removal):
        removal = destination.with_name(f".sortmedia-undo-{uuid.uuid4().hex}.tmp")
        snapshot = _snapshot(destination)
        if snapshot is None or snapshot["digest"] != entry["sha256"]:
            raise ValueError(f"Cannot undo; destination content changed: {destination}")
        expected = entry.get("destination_identity", snapshot["identity"])
        # An earlier inverse move can have restored this path on a new device.
        for other in run["entries"]:
            if other["source"] == str(destination) and other.get("undo_destination_identity") == snapshot["identity"]:
                expected = snapshot["identity"]
        if snapshot["identity"] != expected:
            raise ValueError(f"Cannot undo; destination ownership changed: {destination}")
        entry["undo_removal_path"] = str(removal)
        entry["undo_removal_identity"] = expected
        _save_json(journal_path, run)
        move_no_replace(destination, removal)
    snapshot = _snapshot(removal)
    if snapshot is None or snapshot["identity"] != entry.get("undo_removal_identity") or snapshot["digest"] != entry["sha256"]:
        if snapshot is not None:
            try:
                move_no_replace(removal, destination)
            except OSError:
                pass  # Preserve the unexpected file privately if its name is occupied.
        raise ValueError(f"Cannot undo; destination changed during removal: {destination}")
    removal.unlink()
    sync_directory(removal.parent)


def _reverse_entries(run: dict, path: Path, indices: list[int]) -> int:
    entries = run["entries"]
    plan = _plan_reverse(entries, indices)
    count = 0
    for index, _ in plan:
        # Recheck after previous operations and immediately before mutation.
        _, action = _plan_reverse(entries, [index])[0]
        entry = entries[index]
        source, destination = Path(entry["source"]), Path(entry["destination"])
        entry["undo_started"] = True
        _save_json(path, run)
        if action == "remove":
            _remove_owned(entry, destination, run, path)
        elif action == "move":
            source.parent.mkdir(parents=True, exist_ok=True)
            def publishing(staged: Path) -> None:
                entry["undo_destination_identity"] = _identity(staged)
                _save_json(path, run)
            move_no_replace(destination, source, before_publish=publishing, expected_digest=entry["sha256"])
        if action == "none" and entry.get("publication_path"):
            staging = Path(entry["publication_path"])
            if staging not in {source, destination} and staging.name.startswith(".sortmedia-copy-"):
                snapshot = _snapshot(staging)
                if snapshot is not None and snapshot["identity"] == entry.get("destination_identity"):
                    staging.unlink()
                    sync_directory(staging.parent)
        entry["state"] = "undone"
        entry["undone_at"] = _now()
        _save_json(path, run)
        count += action != "none"
    return count


def history_fingerprint(run: dict) -> str:
    """Bind confirmation to the exact journal snapshot displayed in the UI."""
    return hashlib.sha256(json.dumps(run, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def preview_undo(state_root: Path, run_id: str) -> tuple[str, tuple[dict, ...]]:
    """Validate the same reverse plan used by undo, without reversing entries."""
    from .history_browser import history_path, read_history
    path = history_path(state_root, run_id)
    with _lock(path):
        run = read_history(path)
        try:
            if run.get("undone_at"):
                raise ValueError(f"Run has already been undone: {run_id}")
            directories = {Path(entry[key]).parent for entry in run["entries"]
                           for key in ("source", "destination", "publication_path", "undo_removal_path") if entry.get(key)}
            with lock_directories(directories):
                plan = _plan_reverse(run["entries"], list(range(len(run["entries"]))))
            actions = tuple(dict(action=action, source=run["entries"][index]["destination"],
                                 destination=run["entries"][index]["source"] if action == "move" else None)
                            for index, action in plan)
            return history_fingerprint(run), actions
        finally:
            if isinstance(run, RunState):
                run.close()


def undo_run(state_root: Path, run_id: str = "latest", *, expected_history: str | None = None) -> tuple[str, int]:
    if run_id == "latest":
        runs = list_runs(state_root)
        run = next((item for item in runs if not item.get("undone_at")), None)
        if run is None:
            raise ValueError(f"No run found: {run_id}")
        identifier = str(run["run_id"])
    else:
        # A corrupt unrelated DB must not prevent explicitly selected recovery.
        identifier = run_id
    if Path(identifier).name != identifier or identifier in {"", ".", ".."}:
        raise ValueError("Invalid run identifier")
    path = state_root / "history" / f"{identifier}.sqlite3"
    if not path.exists():
        path = path.with_suffix(".json")
    if not path.exists():
        raise ValueError(f"No run found: {run_id}")
    with _lock(path):
        run = read_sqlite(path) if path.suffix == ".sqlite3" else json.loads(path.read_text(encoding="utf-8"))
        if run.get("run_id") != identifier:
            raise ValueError("Run history identifier mismatch")
        if expected_history is not None and history_fingerprint(run) != expected_history:
            if isinstance(run, RunState):
                run.close()
            raise ValueError("Run history changed after preview; review the run again")
        if run.get("undone_at"):
            raise ValueError(f"Run has already been undone: {identifier}")
        if run.get("schema_version", 1) not in {1, 2, 3} or not isinstance(run.get("entries"), list):
            raise ValueError("Unsupported or invalid history file")
        try:
            directories = {
                Path(entry[key]).parent
                for entry in run["entries"]
                for key in ("source", "destination", "publication_path", "undo_removal_path")
                if entry.get(key)
            }
            with lock_directories(directories):
                try:
                    count = _reverse_entries(run, path, list(range(len(run["entries"]))))
                except BaseException:
                    run["undo_status"] = "failed"
                    _save_json(path, run)
                    raise
                run["undone_at"] = _now()
                run["undo_status"] = "complete"
                _save_json(path, run)
                return identifier, count
        finally:
            if isinstance(run, RunState):
                run.close()
