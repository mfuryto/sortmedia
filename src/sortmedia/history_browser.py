"""Browse local journals and confirm selected undo without weakening recovery."""
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import stat
from typing import Callable

from .history import preview_undo, undo_run, history_fingerprint
from .journal_store import RunState, read as read_sqlite

RUN_PAGE_SIZE = 5
ENTRY_PAGE_SIZE = 20


class ActiveRunError(ValueError):
    pass


def history_path(state_root: Path, identifier: str) -> Path:
    if Path(identifier).name != identifier or identifier in {'', '.', '..', 'latest'}:
        raise ValueError('Invalid or reserved run identifier')
    paths = [state_root/'history'/f'{identifier}{suffix}' for suffix in ('.sqlite3', '.json')]
    paths = [path for path in paths if os.path.lexists(path)]
    if len(paths) != 1:
        raise ValueError('Missing or ambiguous run history file')
    path = paths[0]
    if path.is_symlink() or not path.is_file():
        raise ValueError('Run history must be a regular file, not a symbolic link')
    return path


@contextmanager
def _reading(path: Path):
    """Do not create history or lock files merely to browse it."""
    try:
        descriptor = os.open(path.with_suffix('.lock'), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        yield
        return
    with os.fdopen(descriptor, 'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError('Unsafe run lock file')
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ActiveRunError('Run is active or another undo is in progress') from error
        yield


def read_history(path: Path) -> dict:
    run = read_sqlite(path) if path.suffix == '.sqlite3' else json.loads(path.read_text())
    try:
        if (not isinstance(run, dict) or run.get('run_id') != path.stem
                or run.get('schema_version', 1) not in {1, 2, 3} or not isinstance(run.get('entries'), list)):
            raise ValueError('Unsupported or invalid run history')
        for entry in run['entries']:
            if (not isinstance(entry, dict) or entry.get('operation') not in {'copy', 'move'}
                    or entry.get('state', 'applied') not in {'applied', 'pending', 'undone'}
                    or not isinstance(entry.get('sha256'), str)):
                raise ValueError('Invalid recorded operation')
            for key in ('source', 'destination'):
                if not isinstance(entry.get(key), str) or not Path(entry[key]).is_absolute():
                    raise ValueError('Invalid recorded file path')
        return run
    except BaseException:
        if isinstance(run, RunState):
            run.close()
        raise


def run_label(run: dict) -> str:
    operation = run.get('purpose') or run.get('operation', 'unknown')
    return {'copy': 'Copy files', 'move': 'Move files', 'filename-normalize': 'Normalize filenames',
            'live-photo-cleanup': 'Live Photo cleanup', 'motion-photo-export': 'Video export'}.get(operation, str(operation))


def run_status(run: dict) -> str:
    if run.get('undone_at'):
        return 'undone'
    if run.get('undo_status') == 'failed':
        return f"{run.get('status', 'unknown')}; undo incomplete"
    if run.get('status') == 'running':
        return 'unfinished/interrupted'
    return str(run.get('status', 'unknown'))


@dataclass(frozen=True)
class HistoryItem:
    identifier: str
    started: str = 'unknown time'
    label: str = 'Unreadable run'
    status: str = 'unavailable'
    total: int = 0
    counts: tuple[tuple[str, int], ...] = ()
    error: str | None = None


def history_catalog(state_root: Path) -> tuple[HistoryItem, ...]:
    identifiers = sorted({p.stem for suffix in ('*.json', '*.sqlite3')
                          for p in (state_root/'history').glob(suffix)}, reverse=True)
    result = []
    for identifier in identifiers:
        run = None
        try:
            path = history_path(state_root, identifier)
            with _reading(path):
                run = read_history(path)
                counts = Counter(entry.get('state', 'applied') for entry in run['entries'])
                result.append(HistoryItem(identifier, str(run.get('started_at', identifier)), run_label(run),
                                          run_status(run), len(run['entries']), tuple(sorted(counts.items()))))
        except ActiveRunError as error:
            result.append(HistoryItem(identifier, label='Active run', status='busy', error=str(error)))
        except (OSError, ValueError, TypeError, KeyError) as error:
            result.append(HistoryItem(identifier, error=str(error)))
        finally:
            if isinstance(run, RunState):
                run.close()
    return tuple(result)


def _page(title: str, lines: list[str], page: int, size: int) -> None:
    pages = max(1, (len(lines) + size - 1) // size)
    print(f'\n{title} — page {page+1}/{pages}')
    for line in lines[page*size:(page+1)*size]:
        print(line)


def _show_run(state_root: Path, identifier: str, input_fn: Callable[[str], str]) -> None:
    path = history_path(state_root, identifier)
    with _reading(path):
        run = read_history(path)
    try:
        print(f'\nRun: {identifier}\nStarted: {run.get("started_at", "unknown")}')
        print(f'Task: {run_label(run)}\nStatus: {run_status(run)}')
        print('Counts refer to recorded operations; filename normalization uses two moves per file.')
        lines = []
        for number, entry in enumerate(run['entries'], 1):
            source = entry.get('original_photo') or entry['source']
            suffix = ' (original photo kept)' if entry.get('original_photo') else ''
            lines.append(f"  {number}) [{entry.get('state', 'applied')}] {entry['operation']}: {source} -> {entry['destination']}{suffix}")
        page = 0
        while True:
            _page(f'{len(lines)} recorded operations', lines, page, ENTRY_PAGE_SIZE)
            undoable = not run.get('undone_at') and any(e.get('state') != 'undone' for e in run['entries'])
            actions = 'n/p: next/previous; b: back' + ('; u: preview undo' if undoable else '')
            choice = input_fn(f'{actions}: ').strip().lower()
            if choice in {'b', 'q', 'back', ''}:
                return
            if choice == 'n':
                page = min(page+1, max(0, (len(lines)-1)//ENTRY_PAGE_SIZE))
            elif choice == 'p':
                page = max(0, page-1)
            elif choice == 'u':
                if not undoable:
                    print('This run has no remaining operations to undo.')
                    continue
                print("Checking recorded files before undo...")
                fingerprint, reverse = preview_undo(state_root, identifier)
                if fingerprint != history_fingerprint(run):
                    raise ValueError("Run history changed while browsing; review the run again")
                counts = Counter(action['action'] for action in reverse)
                print(f"\nUndo plan for {identifier}: {counts['remove']} file(s) removed, "
                      f"{counts['move']} move(s) restored, {counts['none']} no-op record(s).")
                for action in reverse[:ENTRY_PAGE_SIZE]:
                    if action['action'] == 'remove':
                        print(f"  Remove recorded copy: {action['source']}")
                    elif action['action'] == 'move':
                        print(f"  Restore: {action['source']} -> {action['destination']}")
                if len(reverse) > ENTRY_PAGE_SIZE:
                    print('Additional operations follow the recorded run shown above.')
                confirmation = f'UNDO {identifier}'
                if input_fn(f'Type {confirmation} to undo this run: ').strip() != confirmation:
                    print('Undo cancelled. No media files changed.')
                    return
                actual_id, count = undo_run(state_root, identifier, expected_history=fingerprint)
                print(f'Undone: {actual_id} ({count} file operation(s)).')
                return
            else:
                print('Invalid selection.')
    finally:
        if isinstance(run, RunState):
            run.close()


def manage_history(directory: Path, input_fn: Callable[[str], str] = input) -> int:
    state_root = directory / '.sortmedia'
    page = 0
    while True:
        runs = history_catalog(state_root)
        print(f'\nRun history: {state_root / "history"}')
        if not runs:
            print('No recorded runs. Preview-only jobs do not create history.')
            print('Open this menu from the job/config directory that owns the history.')
            return 0
        page = min(page, (len(runs)-1)//RUN_PAGE_SIZE)
        lines = []
        for number, item in enumerate(runs, 1):
            if item.error:
                lines.append(f'  {number}) {item.identifier} — {item.label} [{item.status}]\n     Details unavailable')
                continue
            counts = dict(item.counts)
            lines.append(f'  {number}) {item.identifier} — {item.label} [{item.status}]\n     Started: {item.started}\n     '
                         f'{item.total} operations ({counts.get("applied",0)} applied, '
                         f'{counts.get("pending",0)} pending, {counts.get("undone",0)} undone)')
        _page('Runs, newest first', lines, page, RUN_PAGE_SIZE)
        choice = input_fn('Select a run number; n/p: next/previous; q: back: ').strip().lower()
        if choice in {'q', 'b', 'back', ''}:
            return 0
        if choice in {'n', 'p'}:
            page = min(page+1, (len(runs)-1)//RUN_PAGE_SIZE) if choice == 'n' else max(0,page-1)
            continue
        if not choice.isascii() or not choice.isdigit() or len(choice) > 8 or not 1 <= int(choice) <= len(runs):
            print('Invalid run selection.')
            continue
        item = runs[int(choice)-1]
        if item.error:
            print(f'Cannot open {item.identifier}: {item.error}')
            continue
        try:
            _show_run(state_root, item.identifier, input_fn)
        except (OSError, ValueError, TypeError, KeyError) as error:
            print(f'Cannot undo or inspect {item.identifier}: {error}')
