from __future__ import annotations

import argparse
from dataclasses import replace
import json
from pathlib import Path
import re
import sys
import threading
from typing import Callable

from .config import JobConfig, load_config
from . import __version__
from .exclusions import validate_exclusions
from .filename_dates import DATE_ORDERS, validate_date_order
from .cleanup import format_size, purge_trash, scan_live_photo_videos, trash_live_photo_videos, trash_stats
from .core import run_job
from .history import list_runs, undo_run
from .normalize import apply_filename_normalization, plan_filename_normalization
from .reporting import ConsoleReporter, JsonReporter, QuietReporter


class _MaintenanceProgress:
    """Continuously animate long scans, then show determinate phase progress."""

    def __init__(self, stage: str = "Determining scope") -> None:
        self._stage = stage
        self._current = 0
        self._total = 0
        self._frame = 0
        self._lock = threading.Lock()
        self._stopped = threading.Event()
        self._animated = sys.stderr.isatty()
        self._thread = threading.Thread(target=self._animate, daemon=True)
        self._render()
        if self._animated:
            self._thread.start()

    def _animate(self) -> None:
        while not self._stopped.wait(0.12):
            with self._lock:
                self._frame += 1
            self._render()

    def _render(self) -> None:
        with self._lock:
            stage = self._stage
            current = self._current
            total = self._total
            frame = self._frame
        if total:
            width = 30
            filled = int(width * current / total)
            bar = "#" * filled + "-" * (width - filled)
            percent = int(100 * current / total)
            message = f"\r{stage:<20} [{bar}] {percent:3d}%  {current}/{total}"
        else:
            indicator = "|/-\\"[frame % 4]
            suffix = f" {current} found" if current else " working"
            message = f"\r{stage:<20} {indicator}{suffix}"
        print(message, end="", file=sys.stderr, flush=True)

    def update(self, stage: str, current: int, total: int) -> None:
        with self._lock:
            self._stage = stage
            self._current = current
            self._total = total
        self._render()

    def finish(self) -> None:
        self._stopped.set()
        if self._animated:
            self._thread.join()
        print(file=sys.stderr)


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        prog="sortmedia",
        description=(
            "Sort photos and videos by recording date from EXIF and video "
            "metadata. Each config file defines one independent job."
        ),
        epilog="""examples:
  cd /media/import && sortmedia -r
  sortmedia -r --move --recursive
  sortmedia -f /media/camera -d /photos --copy
  sortmedia -c /media/import/.sortmedia.toml
  sortmedia -c ~/photos/.sortmedia.toml -c /media/camera/.import.toml

config:
  The config must be a hidden TOML file. Relative paths are resolved from
  the config file's directory. If 'folder' is omitted, that directory is used.

  folder = "incoming"
  destination = "."
  operation = "preview"  # preview, copy, or move
  layout = "{year}/{month}/{day}"
  filename = "{date}_{time}_{original}"

safety:
  Use operation = "preview" before copy or move. Existing files are never
  overwritten.

More documentation: man sortmedia""",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    result.add_argument(
        "-c", "--config",
        action="append",
        type=Path,
        metavar="FILE",
        help="hidden TOML config; repeat to run multiple jobs in order",
    )
    result.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    result.add_argument(
        "-r", "--run-local",
        action="store_true",
        help="run .sortmedia.toml from the current working directory",
    )
    result.add_argument("-f", "--folder", type=Path, help="override the source directory")
    result.add_argument("-d", "--destination", type=Path, help="override the destination directory")
    result.add_argument("-R", "--recursive", dest="recursive", action="store_true", default=None, help="scan source subdirectories")
    result.add_argument("--no-recursive", dest="recursive", action="store_false", help="do not scan source subdirectories")
    operation = result.add_mutually_exclusive_group()
    operation.add_argument("--preview", dest="operation", action="store_const", const="preview", help="show planned changes only")
    operation.add_argument("--copy", dest="operation", action="store_const", const="copy", help="copy files")
    operation.add_argument("--move", dest="operation", action="store_const", const="move", help="move files")
    result.add_argument("--layout", help="override the directory layout template")
    result.add_argument("--filename", help="override the filename template")
    result.add_argument("--duplicates", choices=("hash", "rename", "skip"), help="override duplicate handling")
    result.add_argument("--perceptual", dest="perceptual_duplicates", action="store_true", default=None, help="detect visually similar images")
    result.add_argument("--max-depth", type=int, help="maximum recursive depth; 0 scans only the source directory")
    result.add_argument("--live-photo-videos", choices=("include", "leave", "trash"), help="override Live Photo short-video handling")
    result.add_argument("--filename-date-order", choices=DATE_ORDERS, help="filename dates: ymd (default), or opt in to dmy/mdy year-last dates")
    result.add_argument("--temp-directory", type=Path, metavar="DIR", help="existing scratch folder for --extract-motion-video")
    result.add_argument("--extract-motion-video", type=Path, metavar="PHOTO", help="export one Motion Photo video; preview unless --copy is supplied; requires --destination")
    result.add_argument("--history", action="store_true", help="show runs recorded in the current directory")
    result.add_argument("--undo", nargs="?", const="latest", metavar="RUN_ID", help="undo the latest or selected run")
    output = result.add_mutually_exclusive_group()
    output.add_argument("-q", "--quiet", action="store_true", help="suppress normal output")
    output.add_argument("--json", action="store_true", help="emit newline-delimited JSON events")
    return result


def _prompt(
    label: str,
    default: str,
    input_fn: Callable[[str], str] = input,
) -> str:
    value = input_fn(f"{label} [{default}]: ").strip()
    return value or default


def _path_prompt(
    label: str,
    displayed_default: Path,
    stored_default: str,
    input_fn: Callable[[str], str],
) -> str:
    value = input_fn(f"{label} [{displayed_default}]: ").strip()
    if not value or Path(value).expanduser().resolve() == displayed_default:
        return stored_default
    return value


def _recursive_maintenance_prompt(input_fn: Callable[[str], str]) -> bool:
    selection = input_fn("Include subdirectories recursively (yes/no) [yes]: ").strip().lower() or "yes"
    if selection not in {"yes", "no", "y", "n"}:
        raise ValueError("Recursive selection must be yes or no")
    return selection in {"yes", "y"}


def _maintenance_exclusions(current: Path, input_fn: Callable[[str], str]) -> tuple[str, ...]:
    local = current / ".sortmedia.toml"
    defaults: tuple[str, ...] = ()
    if local.exists():
        config = load_config(local)
        if config.exclude_folders and config.source != current:
            raise ValueError(
                "Local exclusion rules belong to a different source directory; "
                "run maintenance there or use a config whose folder is the current directory"
            )
        defaults = config.exclude_folders
    print("Folder exclusions use the current directory as their root.")
    value = input_fn(f"Excluded folders as a JSON array [{json.dumps(list(defaults))}]: ").strip()
    try:
        return validate_exclusions(json.loads(value) if value else defaults)
    except json.JSONDecodeError as error:
        raise ValueError("Excluded folders must be a JSON array, for example [\"Cache\"]") from error


def _report_excluded(path: Path, pattern: str) -> None:
    print(f"[excluded] {path} (rule: {pattern})")


def _layout_prompt(
    current: str,
    input_fn: Callable[[str], str],
) -> str:
    choices = (
        ("{year}", "Year only", "2026/"),
        ("{year}/{month}", "Year and month", "2026/08/"),
        ("{year}/{month}/{day}", "Year, month, and day", "2026/08/22/"),
    )
    default = next(
        (str(number) for number, (template, _, _) in enumerate(choices, 1) if template == current),
        "c",
    )
    print("\nDirectory layout:")
    for number, (template, description, example) in enumerate(choices, 1):
        marker = " (current)" if template == current else ""
        print(f"{number}) {description}: {template}  ->  {example}{marker}")
    print("c) Custom template")
    print("   Fields: {year}, {month}, {day}, {date}, {time}, {original}, {extension}")
    selection = input_fn(f"Select layout [{default}]: ").strip().lower() or default
    if selection == "c":
        layout = _prompt("Custom directory layout", current, input_fn)
    else:
        try:
            layout = choices[int(selection) - 1][0]
        except (ValueError, IndexError):
            raise ValueError("Invalid directory layout selection") from None
    try:
        layout.format(
            year="2026", month="08", day="22", date="2026-08-22",
            time="12-00-00", original="example", extension="jpg",
        )
    except (KeyError, ValueError) as error:
        raise ValueError(f"Invalid directory layout: {error}") from error
    return layout


def _live_photo_prompt(current: str, input_fn: Callable[[str], str]) -> str:
    choices = (
        ("include", "Include the short video with the photo"),
        ("leave", "Leave the short video in the source directory"),
        ("trash", "Move the short video to recoverable .sortmedia/trash"),
    )
    default = next(str(number) for number, (value, _) in enumerate(choices, 1) if value == current)
    print("\nLive Photo short videos:")
    for number, (value, description) in enumerate(choices, 1):
        marker = " (current)" if value == current else ""
        print(f"{number}) {description}{marker}")
    selection = input_fn(f"Select handling [{default}]: ").strip() or default
    try:
        return choices[int(selection) - 1][0]
    except (ValueError, IndexError):
        raise ValueError("Invalid Live Photo video selection") from None


def create_config_interactive(
    directory: Path,
    input_fn: Callable[[str], str] = input,
) -> Path:
    config_path = directory.resolve() / ".sortmedia.toml"
    if config_path.exists():
        raise ValueError(f"Config already exists: {config_path}")

    print(f"\nCreate {config_path}")
    source = _path_prompt("Source directory", directory.resolve(), ".", input_fn)
    destination = _path_prompt(
        "Destination directory",
        directory.resolve(),
        ".",
        input_fn,
    )
    recursive = _prompt("Scan subdirectories (yes/no)", "no", input_fn).lower()
    max_depth_text = _prompt("Maximum scan depth", "unlimited", input_fn).lower()
    operation = _prompt("Operation (preview/copy/move)", "preview", input_fn).lower()
    layout = _layout_prompt("{year}/{month}/{day}", input_fn)
    filename = _prompt("Filename template", "{date}_{time}_{original}", input_fn)
    duplicates = _prompt("Duplicates (hash/rename/skip)", "hash", input_fn).lower()
    perceptual = _prompt("Detect visually similar images (yes/no)", "no", input_fn).lower()
    live_photo_videos = _live_photo_prompt("include", input_fn)

    if recursive not in {"yes", "no", "y", "n"}:
        raise ValueError("Scan subdirectories must be yes or no")
    if max_depth_text == "unlimited":
        max_depth = None
    else:
        try:
            max_depth = int(max_depth_text)
        except ValueError:
            raise ValueError("Maximum scan depth must be unlimited or a non-negative integer") from None
        if max_depth < 0:
            raise ValueError("Maximum scan depth must be non-negative")
    if operation not in {"preview", "copy", "move"}:
        raise ValueError("Operation must be preview, copy, or move")
    if duplicates not in {"hash", "rename", "skip"}:
        raise ValueError("Duplicates must be hash, rename, or skip")
    if perceptual not in {"yes", "no", "y", "n"}:
        raise ValueError("Perceptual duplicate detection must be yes or no")

    content = "\n".join(
        (
            "# Paths are relative to this config file.",
            f"folder = {json.dumps(source)}",
            f"destination = {json.dumps(destination)}",
            f"recursive = {'true' if recursive in {'yes', 'y'} else 'false'}",
            *(() if max_depth is None else (f"max_depth = {max_depth}",)),
            f"operation = {json.dumps(operation)}",
            f"layout = {json.dumps(layout)}",
            f"filename = {json.dumps(filename)}",
            f"duplicates = {json.dumps(duplicates)}",
            f"perceptual_duplicates = {'true' if perceptual in {'yes', 'y'} else 'false'}",
            f"live_photo_videos = {json.dumps(live_photo_videos)}",
            "exclude_folders = []",
            'filename_date_order = "ymd"',
            "",
        )
    )
    config_path.write_text(content, encoding="utf-8")
    print(f"Created: {config_path}")
    return config_path


def update_config_interactive(
    config_path: Path,
    input_fn: Callable[[str], str] = input,
) -> Path:
    config_path = config_path.expanduser().resolve()
    current = load_config(config_path)
    operation = _prompt(
        "Operation (preview/copy/move)",
        current.operation,
        input_fn,
    ).lower()
    if operation not in {"preview", "copy", "move"}:
        raise ValueError("Operation must be preview, copy, or move")
    layout = _layout_prompt(current.layout, input_fn)
    perceptual = _prompt(
        "Detect visually similar images (yes/no)",
        "yes" if current.perceptual_duplicates else "no",
        input_fn,
    ).lower()
    if perceptual not in {"yes", "no", "y", "n"}:
        raise ValueError("Perceptual duplicate detection must be yes or no")
    live_photo_videos = _live_photo_prompt(current.live_photo_videos, input_fn)

    content = config_path.read_text(encoding="utf-8")
    updates = {
        "operation": json.dumps(operation),
        "layout": json.dumps(layout),
        "perceptual_duplicates": "true" if perceptual in {"yes", "y"} else "false",
        "live_photo_videos": json.dumps(live_photo_videos),
    }
    for key, value in updates.items():
        replacement = f"{key} = {value}"
        pattern = rf"^\s*{re.escape(key)}\s*=.*$"
        if re.search(pattern, content, flags=re.MULTILINE):
            content = re.sub(
                pattern,
                replacement,
                content,
                count=1,
                flags=re.MULTILINE,
            )
        else:
            content = content.rstrip() + f"\n{replacement}\n"
    config_path.write_text(content, encoding="utf-8")
    print(f"Updated: {config_path}")
    return config_path


def manage_motion_photos(current: Path, input_fn: Callable[[str], str]) -> int:
    from .motion_export import prepare_motion_exports, apply_motion_exports, open_motion_exports, MotionExportReport
    from .motion_storage import list_old_playback, clean_old_playback
    print("\nManage Motion Photo videos")
    print("1) Show export plan (no video playback)")
    print("2) Export videos (keep originals)")
    print("3) Open videos in the default video player")
    print("4) Clean up old temporary playback copies")
    print("q) Cancel")
    action = input_fn("Select an action: ").strip().lower()
    if action in {"q", "quit", "exit"}:
        return 0
    if action not in {"1", "2", "3", "4"}:
        print("Invalid selection.", file=sys.stderr)
        return 1
    progress = None
    try:
        entered_temp = input_fn("Temporary storage folder [system default]: ").strip()
        temp_directory = Path(entered_temp).expanduser() if entered_temp else None
        if temp_directory is not None and not temp_directory.is_absolute():
            temp_directory = current / temp_directory
        if action == "4":
            caches = list_old_playback(temp_directory)
            if not caches:
                print("No eligible playback copies older than 7 days found.")
                return 0
            for cache in caches:
                print(f"  {cache.path} ({format_size(cache.size)})")
            print("Only unchanged Sortmedia playback copies older than 7 days are eligible.")
            print("Close video players using these copies before continuing. Original photos and saved exports are kept.")
            if input_fn("Type CLEAN to remove these temporary copies: ").strip() != "CLEAN":
                print("No temporary copies removed.")
                return 0
            count = clean_old_playback(caches, temp_directory)
            print(f"Removed {count} old playback cache(s).")
            return 0
        entered = Path(_prompt("Photo or folder", str(current), input_fn)).expanduser()
        source = entered if entered.is_absolute() else current / entered
        recursive = False
        exclusions = ()
        if source.is_dir() and not source.is_symlink():
            recursive = _recursive_maintenance_prompt(input_fn)
            exclusions = _maintenance_exclusions(source.resolve(), input_fn)
        destination = None
        if action != "3":
            entered = Path(_prompt("Existing export folder", str(current), input_fn)).expanduser()
            destination = entered if entered.is_absolute() else current / entered
            destination = destination.resolve()
        state_root = current / ".sortmedia"
        progress = _MaintenanceProgress("Checking Motion Photos")
        report = MotionExportReport()
        with prepare_motion_exports(source, destination, state_root, recursive=recursive,
                                    exclude_folders=exclusions, temp_directory=temp_directory, report=report) as exports:
            progress.finish()
            progress = None
            print(f"Summary: {len(exports)} ready, {len(report.ordinary)} ordinary photo(s), {len(report.problems)} problem file(s).")
            for path, reason in report.problems:
                print(f"  Problem: {path}: {reason}")
            if not exports:
                print("No videos ready for export. No exports saved and no player opened.")
                return 0
            print(f"\nExport plan: {len(exports)} video(s). Original photos are kept unchanged.")
            for export in exports:
                target = destination / export.relative if destination else f"temporary video: {export.relative}"
                print(f"  {export.source} -> {target} ({format_size(export.staged.stat().st_size)})")
            if action == "1":
                print("Plan only. No exports saved and no player opened.")
                return 0
            if action == "2":
                token = "EXPORT VALID" if report.problems else "EXPORT"
                if report.problems:
                    print("Problem files will be skipped only if you explicitly choose to export the ready videos.")
                if input_fn(f"Type {token} to save these videos: ").strip() != token:
                    print("No exports saved.")
                    return 0
                run_id = apply_motion_exports(exports, destination, state_root)
                print(f"Exported {len(exports)} video(s). Undo run: {run_id}")
                print(f"Run sortmedia --undo from {current} to undo this export.")
            else:
                print("Each video opens in your desktop's default player. Temporary copies remain until system cleanup.")
                token = "OPEN VALID" if report.problems else "OPEN"
                if report.problems:
                    print("Problem files will be skipped only if you explicitly choose to open the ready videos.")
                if input_fn(f"Type {token} to open these videos: ").strip() != token:
                    print("No player opened.")
                    return 0
                cache = open_motion_exports(exports, temp_directory=temp_directory)
                print(f"Opened {len(exports)} video(s). Temporary videos: {cache}")
        return 0
    except (OSError, RuntimeError, ValueError) as error:
        if progress:
            progress.finish()
        print(f"Error: {error}", file=sys.stderr)
        return 1


def interactive_menu(
    directory: Path | None = None,
    input_fn: Callable[[str], str] = input,
) -> int:
    current = (directory or Path.cwd()).resolve()
    local_config = current / ".sortmedia.toml"

    while True:
        print(f"\nSortmedia — {current}")
        if local_config.exists():
            print("1) Run the local config")
            print("2) Update the local config")
            print("3) Clean up existing Live Photo short videos")
            print("4) Show the local config path")
        else:
            print("1) Create .sortmedia.toml in this directory")
            print("2) Clean up existing Live Photo short videos")
        print("5) Permanently clean up .sortmedia/trash")
        print("6) Normalize filenames recursively in this library")
        print("7) Manage Motion Photo videos")
        print("8) Run history and undo")
        print("q) Quit")
        choice = input_fn("Select an option: ").strip().lower()

        if choice in {"q", "quit", "exit"}:
            return 0
        if choice == "1" and not local_config.exists():
            try:
                create_config_interactive(current, input_fn)
            except (OSError, ValueError) as error:
                print(f"Error: {error}", file=sys.stderr)
                return 1
            print("Run 'sortmedia' again to preview this job.")
            return 0
        if choice == "1" and local_config.exists():
            try:
                config = load_config(local_config)
                processed, skipped = run_job(config, current / ".sortmedia")
                total = processed + skipped
                verb = "would be affected" if config.operation == "preview" else "were affected"
                print(f"Done: {processed} of {total} file(s) {verb}; {skipped} unchanged/skipped.")
                return 0
            except (OSError, RuntimeError, ValueError, KeyError) as error:
                print(f"Error: {error}", file=sys.stderr)
                return 1
        if choice == "2" and local_config.exists():
            try:
                update_config_interactive(local_config, input_fn)
            except (OSError, ValueError) as error:
                print(f"Error: {error}", file=sys.stderr)
                return 1
            print("Run it with: sortmedia -r")
            return 0
        cleanup_choice = (choice == "3" and local_config.exists()) or (choice == "2" and not local_config.exists())
        if cleanup_choice:
            progress: _MaintenanceProgress | None = None
            try:
                recursive = _recursive_maintenance_prompt(input_fn)
                exclusions = _maintenance_exclusions(current, input_fn)
                progress = _MaintenanceProgress()
                progress.update("Scanning media", 0, 0)
                scan = scan_live_photo_videos(
                    current, recursive=recursive, progress=progress.update,
                    exclude_folders=exclusions, on_excluded=_report_excluded
                )
            except (OSError, RuntimeError, ValueError) as error:
                if progress:
                    progress.finish()
                print(f"Error: {error}", file=sys.stderr)
                return 1
            progress.finish()
            videos = scan.candidates
            videos_scanned = scan.videos_scanned
            if not videos:
                print(
                    "No metadata-confirmed Live Photo short videos found "
                    f"among {videos_scanned} video(s) scanned."
                )
                print(
                    f"Pairing metadata found in {scan.images_with_identifier} image(s) "
                    f"and {scan.videos_with_identifier} video(s); confirmed pairs "
                    "must be in the same directory with an identical Apple identifier."
                )
                return 0
            total_size = sum(candidate.size for candidate in videos)
            print(
                f"\nPreview: {len(videos)} of {videos_scanned} scanned video(s) "
                "will be moved to trash "
                f"({format_size(total_size)} total):"
            )
            for candidate in videos:
                duration = f", {candidate.duration}" if candidate.duration else ""
                print(f"\n  Video: {candidate.video.relative_to(current)} ({format_size(candidate.size)}{duration})")
                print(f"  Photo: {candidate.image.relative_to(current)}")
                print(f"  Proof: matching Apple ContentIdentifier {candidate.content_identifier}")
            print("\nVideos matched only by filename are excluded. Files are moved to recoverable trash, not deleted.")
            confirm = input_fn("Type MOVE to move these confirmed videos to .sortmedia/trash: ").strip()
            if confirm != "MOVE":
                print("No files changed.")
                return 0
            try:
                run_id, moved = trash_live_photo_videos(
                    current, [candidate.video for candidate in videos]
                )
            except (OSError, ValueError) as error:
                print(f"Error: {error}", file=sys.stderr)
                return 1
            print(
                f"Moved {moved} of {videos_scanned} scanned video(s) to trash. "
                f"Undo run: {run_id}"
            )
            return 0
        if choice == "4" and local_config.exists():
            print(local_config)
            continue
        if choice == "5":
            count, size = trash_stats(current)
            if count == 0:
                print("Trash is empty.")
                return 0
            print(f"\nTrash contains {count} file(s), {format_size(size)}.")
            print("This is permanent. Undo cannot restore these files after deletion.")
            confirm = input_fn("Type DELETE to permanently clean trash: ").strip()
            if confirm != "DELETE":
                print("No files changed.")
                return 0
            try:
                deleted, deleted_size = purge_trash(current)
            except OSError as error:
                print(f"Error: {error}", file=sys.stderr)
                return 1
            print(f"Permanently deleted {deleted} file(s), {format_size(deleted_size)}.")
            return 0
        if choice == "8":
            from .history_browser import manage_history
            manage_history(current, input_fn)
            continue
        if choice == "7":
            return manage_motion_photos(current, input_fn)
        if choice == "6":
            progress = None
            try:
                recursive = _recursive_maintenance_prompt(input_fn)
                exclusions = _maintenance_exclusions(current, input_fn)
                default_order = load_config(local_config).filename_date_order if local_config.exists() else "ymd"
                print("Year-first dates are always accepted; dmy/mdy enables year-last dates.")
                date_order = validate_date_order(_prompt("Filename date order (ymd/dmy/mdy)", default_order, input_fn))
                progress = _MaintenanceProgress()
                standard_config = JobConfig(
                    source=current,
                    destination=current,
                    filename="{date}_{time}_{original}",
                    timezone="local",
                    exclude_folders=exclusions,
                    filename_date_order=date_order,
                )
                plans, considered = plan_filename_normalization(
                    current,
                    standard_config,
                    on_excluded=_report_excluded,
                    recursive=recursive,
                    progress=progress.update,
                )
            except (OSError, RuntimeError, ValueError, KeyError) as error:
                if progress:
                    progress.finish()
                print(f"Error: {error}", file=sys.stderr)
                return 1
            progress.finish()
            if not plans:
                print(f"All {considered} media and companion file(s) already use the configured filename format.")
                return 0
            scope = "recursively" if recursive else "in the current directory"
            print(f"\nPreview: {len(plans)} of {considered} file(s) will be renamed {scope}.")
            print("Standard filename format: {date}_{time}_{original}")
            print("Directory placement and file contents will not change.")
            for plan in plans:
                print(
                    f"  {plan.source.relative_to(current)} -> "
                    f"{plan.destination.name} [{plan.date_source}]"
                )
            print("\nExisting date/time prefixes are removed before {original} is rendered.")
            print("Collisions and overwrites are rejected before any rename starts.")
            confirm = input_fn("Type RENAME to apply this preview: ").strip()
            if confirm != "RENAME":
                print("No files changed.")
                return 0
            progress = _MaintenanceProgress("Preparing renames")
            try:
                run_id, renamed = apply_filename_normalization(
                    current, plans, progress=progress.update
                )
            except (OSError, ValueError) as error:
                progress.finish()
                print(f"Error: {error}", file=sys.stderr)
                return 1
            progress.finish()
            print(f"Renamed {renamed} file(s). Undo run: {run_id}")
            return 0
        print("Invalid selection.")


def _apply_overrides(config: JobConfig, args: argparse.Namespace) -> JobConfig:
    values: dict[str, object] = {}
    if args.folder is not None:
        values["source"] = args.folder.expanduser().resolve()
    if args.destination is not None:
        values["destination"] = args.destination.expanduser().resolve()
    for name in ("recursive", "operation", "layout", "filename", "duplicates", "perceptual_duplicates", "max_depth", "live_photo_videos", "filename_date_order"):
        value = getattr(args, name)
        if value is not None:
            values[name] = value
    return replace(config, **values)


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    state_root = Path.cwd() / ".sortmedia"
    if args.extract_motion_video is not None:
        if args.destination is None or args.operation == "move" or args.config or args.run_local or args.folder or args.history or args.undo:
            parser().error("--extract-motion-video requires --destination and accepts --preview or --copy, without job/history options")
        from .motion_export import export_motion_video
        try:
            target = export_motion_video(args.extract_motion_video, args.destination, state_root, apply=args.operation == "copy", temp_directory=args.temp_directory)
        except (OSError, RuntimeError, ValueError) as error:
            print(f"Error: {error}", file=sys.stderr)
            return 1
        print(f"{'Exported' if args.operation == 'copy' else 'Would export'}: {target}")
        return 0
    if args.temp_directory is not None:
        parser().error("--temp-directory requires --extract-motion-video")
    if args.history:
        runs = list_runs(state_root)
        if not runs:
            print("No recorded runs.")
            return 0
        for run in runs:
            entries = run.get("entries", [])
            status = str(run.get("status"))
            if run.get("undo_status"):
                status += f", undo:{run['undo_status']}"
            print(f"{run.get('run_id')}  {status}  {run.get('operation')}  {len(entries)} operations")
        return 0
    if args.undo is not None:
        try:
            run_id, count = undo_run(state_root, args.undo)
        except (OSError, ValueError, KeyError) as error:
            print(f"Error: {error}", file=sys.stderr)
            return 1
        print(f"Undone: {run_id} ({count} operations)")
        return 0
    if args.run_local and args.config:
        parser().error("--run-local cannot be combined with --config")
    if args.run_local:
        args.config = [Path.cwd() / ".sortmedia.toml"]
    standalone = None
    if not args.config and args.folder is not None:
        source = args.folder.expanduser().resolve()
        standalone = JobConfig(source=source, destination=source)
    override_requested = any(
        value is not None
        for value in (
            args.destination, args.recursive, args.operation,
            args.layout, args.filename, args.duplicates, args.perceptual_duplicates, args.max_depth, args.live_photo_videos, args.filename_date_order,
        )
    )
    if not args.config and standalone is None and override_requested:
        parser().error("override flags require --config, --run-local, or --folder")
    if not args.config and standalone is None:
        if not sys.stdin.isatty():
            parser().print_help(sys.stderr)
            print("\nError: --config is required when not running interactively.", file=sys.stderr)
            return 2
        return interactive_menu()
    total = skipped = 0
    reporter = JsonReporter() if args.json else QuietReporter() if args.quiet else ConsoleReporter()
    try:
        jobs: list[tuple[Path | None, JobConfig]] = []
        if standalone is not None:
            jobs.append((None, standalone))
        for config_path in args.config or []:
            jobs.append((config_path, load_config(config_path)))
        for config_path, base_config in jobs:
            config = _apply_overrides(base_config, args)
            if config_path is not None and not args.quiet and not args.json:
                print(f"Config: {config_path.expanduser().resolve()}")
            job_state = (
                config_path.expanduser().resolve().parent / ".sortmedia"
                if config_path is not None
                else config.source / ".sortmedia"
            )
            processed, job_skipped = run_job(config, job_state, reporter)
            total += processed
            skipped += job_skipped
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        if args.json:
            reporter.event("error", message=str(error))
        else:
            print(f"Error: {error}", file=sys.stderr)
        return 1
    if args.json:
        reporter.event(
            "summary",
            affected=total,
            total=total + skipped,
            processed=total,
            skipped=skipped,
        )
    elif not args.quiet:
        considered = total + skipped
        operations = {config.operation for _, config in jobs}
        verb = "would be affected" if operations == {"preview"} else "were affected"
        print(f"Done: {total} of {considered} file(s) {verb}; {skipped} unchanged/skipped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
