# Sortmedia

[![Linux](https://img.shields.io/badge/platform-Linux-2ea44f)](https://github.com/mfuryto/sortmedia)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776ab)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![Package validation](https://github.com/mfuryto/sortmedia/actions/workflows/packages.yml/badge.svg)](https://github.com/mfuryto/sortmedia/actions/workflows/packages.yml)

**Safe, local media organization that lives with your folders.**

Sort photos, videos, RAW files, Live Photos, and sidecars by their real capture
date—without importing a library, changing metadata, or giving up control of
your filesystem. Preview every operation first, then copy or move with run
history and hash-verified undo.

```text
Camera upload/                 Photo archive/
├── IMG_8421.HEIC              └── 2026/
├── IMG_8421.MOV        →          └── 08/
├── DSC_1042.NEF                       ├── 20260822_142311_IMG_8421.HEIC
├── DSC_1042.JPG                       ├── 20260822_142311_IMG_8421.MOV
└── DSC_1042.XMP                       ├── 20260822_161905_DSC_1042.NEF
                                      ├── 20260822_161905_DSC_1042.JPG
                                      └── 20260822_161905_DSC_1042.XMP
```

Companions stay together. Embedded metadata stays untouched. Existing files
are never overwritten.

## Quick start

```bash
# Download the .deb from the latest GitHub release, then:
sudo apt install ./sortmedia_1.2.0-1_all.deb
cd /path/to/your/photos
sortmedia
```

The interactive menu creates a local `.sortmedia.toml`, previews the result,
and lets you update the same config when you are ready to copy or move. For a
repository checkout, use `sudo ./install.sh` instead of the package command.

## What makes Sortmedia different

Sortmedia is designed for people who want predictable filesystem organization
without importing their library into a database, cloud service, or graphical
photo manager.

- **Directory-local jobs:** A hidden `.sortmedia.toml` travels with each media
  directory. Enter the directory and run `sortmedia` or `sortmedia -r`.
- **Safe by default:** Preview is the default operation. Existing files are
  never overwritten, dangerous output paths are rejected, and completed runs
  are recorded for hash-verified undo.
- **Metadata stays intact:** Files are copied or moved without re-encoding or
  rewriting embedded EXIF, XMP, RAW, QuickTime, or video metadata.
- **Companion-aware:** RAW+JPEG pairs, Live Photo image+video pairs, and XMP,
  AAE, or THM sidecars keep the same destination folder and base filename.
- **Live Photo maintenance:** Choose whether short video companions are
  included, left behind, or moved to recoverable trash. A separate recursive
  cleanup tool handles existing libraries without running a sort job.
- **Reliable duplicate handling:** Exact SHA-256 detection works across
  different filenames. Optional perceptual fingerprints detect visually
  similar images using structure, luminance, and color information.
- **Recoverable housekeeping:** Run history, undo, recoverable trash, and an
  explicitly confirmed permanent trash cleanup protect valuable archives.
- **Automation-ready:** Progress output, quiet mode, newline-delimited JSON,
  exit statuses, multiple configs, temporary flag overrides, and recursive
  depth limits support scripts and cron.
- **Broad Linux delivery:** DEB, RPM, Arch, Alpine, and generic Linux package
  definitions are included, with native package validation in CI.
- **Local and transparent:** Metadata analysis and duplicate detection run on
  the local machine. The config, history, and generated structure remain easy
  to inspect with ordinary filesystem tools.

## Designed around real photo libraries

Sortmedia treats related media as a unit instead of a collection of unrelated
files. A RAW original, JPEG edit, XMP sidecar, and an iPhone Live Photo video
can retain their relationship throughout naming, sorting, collision handling,
and undo.

It also solves a less glamorous problem that photo organizers often leave
behind: unwanted Live Photo video clips. Keep them with their photos, leave
them at the source, move them to recoverable trash during sorting, or run the
dedicated cleanup tool against an existing library. Nothing is permanently
deleted without a separate, explicit confirmation.

## Requirements

- Python 3.10 or newer
- ExifTool available as `exiftool`

Python 3.10 systems also need Tomli. The Debian package installs the official
`python3-tomli` dependency automatically.

## Run from the repository

```bash
./bin/sortmedia -c /path/to/job/.sortmedia.toml
```

Run without arguments in a terminal to open the interactive menu for the
current working directory:

```bash
cd /path/to/media-job
sortmedia
```

The menu can create `.sortmedia.toml` in that directory or run an existing
local config. Non-interactive scripts and cron jobs must use `--config`.

When a local config already exists, the menu can update its operation and
directory layout in place. The same `.sortmedia.toml` is overwritten while its
other settings and comments are preserved.

Run the config in the current working directory without opening the menu:

```bash
sortmedia -r
```

The wizard displays the current working directory as both the suggested source
and destination. The default layout uses year as the primary level:

```text
<current directory>/<year>/<month>/<day>/
```

The create and update menus show described layout choices with examples:

```text
1) Year only: {year}                         -> 2026/
2) Year and month: {year}/{month}            -> 2026/08/
3) Year, month, and day: {year}/{month}/{day} -> 2026/08/22/
```

A custom template may use `{year}`, `{month}`, `{day}`, `{date}`, `{time}`,
`{original}`, and `{extension}`.

Settings can be overridden with multiple flags. Overrides affect only the
current run and do not modify the config file:

```bash
sortmedia -r --move --recursive
sortmedia -r -d /archive --layout "{year}/{month}"
sortmedia -f /media/camera -d /photos --copy
```

## Configuration

Config files must be hidden TOML files such as `.sortmedia.toml`. Relative
paths are resolved from the directory containing the config file. If `folder`
is omitted, the config file's directory is used as the source.

```toml
folder = "incoming"
destination = "."
recursive = true
operation = "preview"
layout = "{year}/{month}/{day}"
filename = "{date}_{time}_{original}"
duplicates = "hash"
timezone = "local"
filename_date_order = "ymd"
perceptual_duplicates = false
live_photo_videos = "include"
exclude_folders = ["Cache", "backups/**/raw"]
```

`exclude_folders` excludes matching directories and their entire contents from
source sorting, filename normalization, and Live Photo cleanup. An empty array
(the default) adds no exclusions. Rules are case-sensitive:

- A name such as `Cache` matches that directory name anywhere.
- A path such as `backup/Cache` is anchored at the source root.
- `*`, `?`, and character classes match within one path segment;
  `**` as a complete segment matches zero or more directory levels.
- `/` and backslash separators, leading `./`, and trailing `/` are accepted.
  Absolute paths, `..`, empty segments, and partial `**` segments are rejected.

Excluded directories are pruned before scanning; output lists each excluded
subtree and its matching rule (`excluded_directory` events with `--json`).
Counts include only inspected files, not files inside excluded trees. Quiet
mode suppresses these notices. Unreadable directories stop the scan before any
changes are applied. Source symlinks, including companion sidecars, are skipped
so aliases cannot bypass exclusions. `.sortmedia` is always excluded.

The two maintenance menu tools ask for a JSON array of exclusions, for example
`["Cache", "backups/**/raw"]`. Press Enter to use local config rules, or enter
`[]` to clear them for that run. Without a config the default is `[]`; no config
is created. Maintenance paths are rooted at the current directory. If local
rules belong to a different configured source, maintenance stops rather than
silently reinterpret those paths. Changes to the prompt are temporary.

Exclusions control source operations, not the destination duplicate index.
Destination files, including excluded folders when source and destination are
the same, may still be read and cause an incoming duplicate to be skipped.
History, undo, and explicit permanent trash cleanup do not use these rules.

`filename_date_order` controls dates read from filenames when embedded capture
metadata has no usable date. The default, `"ymd"`, accepts year-first dates only:
`2024-08-19` and `20240819`, optionally followed by a clock such as
`_143052`, `_14-30-52`, ` 14:30:52`, or `T14:30:52`. Separated clocks also accept
periods and a one-digit hour. Fractional seconds use a period and one to six
digits; `.012` means 12 milliseconds, and `.000001` means one microsecond.
Filename clocks have no timezone conversion; timezone suffixes are not accepted.

Year-last dates require an explicit choice: `"dmy"` interprets `03-04-2024` as
3 April, while `"mdy"` interprets it as 4 March. Both settings also accept the
year-first formats. No regional order is guessed, including for dates where
one interpretation would be invalid. Override only the current sort run with:

```bash
sortmedia -r --filename-date-order dmy
```

Embedded recording dates keep priority. A valid filename timestamp is preferred
to a filename date without a clock. Invalid calendar dates, invalid/incomplete
clocks, and fractions longer than six digits are rejected rather than silently
reduced to their date prefix. Existing filesystem-date fallbacks then apply.
Date-only matches are reported as `filename-date`; templates render their time
as `00:00:00`, which is a placeholder, not a known capture time. Standard output
filenames retain second precision; fractional seconds are parsed but are not
added to the generated timestamp.

Filename normalization asks for the date order, defaulting to the local config
or `ymd` without a config. That choice is temporary. Date-prefix removal uses
the same validation and selected order, so invalid or unselected regional
prefixes are preserved, and repeated normalization does not add date prefixes.
Live Photo cleanup uses pairing identifiers and does not interpret dates.

`timezone` may be `local`, `UTC`, or an IANA name such as `Europe/Oslo`.
Timezone-aware video timestamps are converted before directory and filename
templates are rendered.

Start with `operation = "preview"`. Change it to `copy` or `move` only after
reviewing the planned operations. Existing files are never overwritten.

Before changing any files, sorting builds a complete in-memory execution plan
for that job, including companion groups and Live Photo trash operations.
Preview and execution use the same planning rules and reserved destination
names. Preflight checks every planned transfer for source changes, destination
collisions and file/directory conflicts, filesystem name limits, required
permissions, and estimated free space per filesystem. Copy sizes and
cross-filesystem move sizes are added together; same-filesystem renames need
no additional media-copy capacity. Preview uses the conservative copy estimate.
The full plan is checked again before creating run history or transferring media.

Planning and preview create no destination directories or run history. A known
error in a later group stops the job before the first group changes. Space and
permission checks describe the current environment; quotas, metadata overhead,
and concurrent changes can still cause runtime failures. Runtime no-overwrite,
SHA-256 verification, group rollback and recoverable history remain active.
An error during execution can leave earlier completed groups in place; use run
history to undo them. Each configuration passed on the command line is a
separate job, and a later invocation rebuilds its plan from the current files.

Sortmedia locks each destination tree before scanning or planning and keeps the
lock through transfers, rollback and journal completion. Another job targeting
the same directory, a parent or a child fails immediately with a clear error
and exit status 1; wait for the active job to finish and retry. Symlink aliases
and destinations that do not yet exist use the same locking rules. Locks are
independent of config/history locations, and disjoint sibling trees can run in
parallel. Move jobs also lock their source tree; Live Photo trash jobs protect
the source and trash trees. Preview participates without creating media
folders or run history. Standalone plan execution reacquires the locks and
revalidates the plan.

Filename normalization, Live Photo maintenance, trash purging and undo respect
these directory locks too. Locks are automatically released on success, errors
and process termination. Small persistent lock tokens live in the shared local
`/tmp/sortmedia-directory-locks-v1` registry; their presence does not mean a job
is active, and they must not be removed while jobs are running. These are
advisory locks for cooperating Sortmedia processes on the same host and lock
registry. They do not coordinate different hosts or containers with separate
`/tmp` directories, external applications, or alternative bind-mount paths to
the same storage. Runtime integrity and no-overwrite checks remain active.


Related files with the same base name are handled as one companion group. This
includes RAW+JPEG pairs, Apple Live Photo image+video pairs, and `.xmp`, `.aae`,
or `.thm` sidecars. Every companion keeps its original bytes and metadata while
receiving the same destination folder and base filename. Qualified sidecars
such as `IMG.CR3.xmp` and `IMG.JPG.xmp` follow their respective media files as
`<new-name>.cr3.xmp` and `<new-name>.jpg.xmp`; a shared `IMG.xmp` remains
`<new-name>.xmp`. Orphan sidecars and symlinks are left untouched. Ambiguous
roles (for example, two XMP files differing only in case) stop the job before
any file is changed.

`duplicates = "hash"` is the default. SHA-256 detects identical content even
when filenames differ. A companion group is skipped only when every member
has an identical counterpart under one basename in one destination folder.
A partial match preserves the entire incoming group. A collision on any member
assigns one numeric suffix to every member, including qualified sidecars;
preview reserves the same names as copy and move. `rename` always keeps both,
while `skip` skips the entire group on any filename collision. Comparisons of
destination names are case-insensitive. Internal `.sortmedia` trash is excluded
from the exact duplicate index.

Qualified video sidecars follow the Live Photo video's leave or trash policy;
shared sidecars stay with the image. Filename normalization uses these same
companion roles and aborts before changes if any planned destination collides.

Live Photo short videos can follow one of three policies:

```toml
live_photo_videos = "include" # sort the MOV together with the photo
live_photo_videos = "leave"   # leave the MOV in the source directory
live_photo_videos = "trash"   # move the MOV to recoverable .sortmedia/trash
```

`leave` and `trash` apply only when ExifTool finds the same Apple
`ContentIdentifier` in both the still image and the video. A matching filename
alone is never treated as proof. `trash` is journaled and can be restored with
`sortmedia --undo`; all unconfirmed videos continue through the normal video
workflow.

The main interactive menu also provides a separate cleanup tool for existing
libraries. It scans all subdirectories and lists only image/video pairs with
matching Apple `ContentIdentifier`/`MediaGroupUUID` metadata. Before confirmation it shows the
video, paired image, individual size, duration when available, metadata proof,
and total size. Filename-only matches are explicitly excluded, and the user
must type `MOVE` before videos are moved to recoverable trash. It works with or
without a `.sortmedia.toml` config and does not perform any sorting.
It asks whether subdirectories should be included, with `yes` as the default.

Main-menu option 5 permanently removes files from `.sortmedia/trash` after
showing file count and total size. It requires typing `DELETE` exactly and
keeps history files, although runs referencing deleted trash content can no
longer be undone.

Main-menu option 6 normalizes filenames in an existing library without a config
file and without changing its directory structure. It asks whether to include
subdirectories, with `yes` as the default, then uses the built-in standard
`{date}_{time}_{original}` filename format and the normal metadata-date fallback
chain. Recognized date/time prefixes are removed before `{original}` is
rendered, so repeated runs do not create increasingly long names.

For example, with `filename = "{date}_{time}_{original}"`:

```text
2025-07-01_09-30-00_IMG_0042.JPG
  -> 2025-07-01_09-30-00_IMG_0042.jpg
```

The full recursive plan is previewed first. Folder placement and file bytes do
not change, RAW/image/video/sidecar companions retain one basename, and any
collision aborts the plan before the first rename. Applying it requires typing
`RENAME`; the run is journaled and can be reversed with `sortmedia --undo`.
Only the internal `.sortmedia/history/` journal is created when renames are
actually applied; no `.sortmedia.toml` config is created or required.

Long maintenance jobs show a moving progress line for discovery, metadata
reading, planning, and applying changes. Preview and completion summaries show
the affected file count out of the total inspected. Live Photo cleanup likewise
reports confirmed companions out of every video scanned.

### Android Motion Photos

Sortmedia recognizes Motion Photo metadata used by Pixel and
Samsung images: Google `MotionPhoto`/legacy `MicroVideo` indicators, Google
container semantics and dedicated Samsung/native video tags. It does not infer
Motion Photo status from a filename or camera make alone. Metadata may remain
after a video has been stripped, so detection is deliberately conservative and
reported as `metadata-only`, not proof of a playable embedded video.

Recognized images and their companion groups are excluded from visual duplicate
matching on both sides: incoming/planned files and existing destination images.
Exact SHA-256 matching still compares complete file bytes, including the video.
Perceptual mode reads destination metadata in batches; an unreadable destination
metadata record stops preflight before changes rather than becoming an unsafe
visual match. Normal still-image perceptual matching remains available.

Sorting and filename normalization keep an uppercase `MP` ending for recognized
groups. A custom basename such as `holiday` becomes `holiday_MP`; an existing
`MP` ending is retained. Sorting collision counters go before the marker, e.g.
`holiday_2_MP.jpg` or `PXL_2.MP.jpg`, and sidecars keep the same group basename.
Motion filenames with leading whitespace or path separators are rejected
before changes. Normalization retains its collision-abort policy. Existing incorrectly named
archive files are not renamed merely because an incoming exact duplicate is
skipped; use filename normalization to update such names.

The whole file is copied/moved byte-for-byte and remains undoable. Sorting does not extract,
remove, repair or transcode embedded video; the Apple Live Photo
leave/trash settings do not edit an embedded Android video. AVIF is not added
to the supported extension list by this change. Generated JPEG/MP4 fixtures test
Google container, legacy Pixel and native Samsung SEF metadata with ExifTool;
playback in every vendor gallery, HEIC device variants and all firmware versions
are not certified. Device verification additionally checks pinned
public Pixel 9 Pro XL HDR and Galaxy A34 5G samples: see
[device-fixture provenance and reproduction](docs/MOTION_DEVICE_VERIFICATION.md).
Basic support was introduced in 1.1.0; 1.2.0 includes the device fixes, folder
reporting and storage management described below.

Start `sortmedia` without arguments for the interactive menu and choose
**7) Manage Motion Photo videos**. Choose an action:

- **Show export plan:** validate video extraction and list the proposed outputs;
  this does not play video or save exports.
- **Export videos:** review the plan, then type `EXPORT` to save separate MP4s.
- **Open videos in the default video player:** review the selection, then type
  `OPEN` to launch the desktop player through `xdg-open`.
- **Clean up old temporary playback copies (since 1.2.0):** review eligible copies
  older than seven days, close players using them, then type `CLEAN`.

Enter a photo or folder path (relative paths use the menu's working directory).
Folders offer recursion and folder exclusions, using the selected folder's local
configuration defaults. Internal `.sortmedia` directories and symbolic links
are skipped. Since 1.2.0, folder plans report counts of ready
videos, ordinary photos and problem files, with a reason for each problem.
Unreadable metadata is always a problem, never an ordinary photo. No output is
written during planning. If there are problems, applying only ready videos
requires the exact confirmation `EXPORT VALID` (or `OPEN VALID` for playback);
plain `EXPORT`/`OPEN` cancels. When every file is valid, the usual confirmations
apply. Single-file failures still stop immediately. Folder exports preserve
relative subdirectories. All destination names are checked before writing;
collisions are problems, and every member of an ambiguous name is excluded
from the ready set. Source changes, filesystem errors and insufficient space
abort rather than being treated as skippable media problems.
The export folder must already exist. A failed batch attempts to undo its own
outputs, and every saved batch has one undo run in the menu's working directory.
Empty directories may remain after cancellation of a failed batch or undo.
Original photos are always kept. Temporary extraction needs enough space for
all selected videos, including when showing only the plan.

Opening videos requires a graphical desktop, `xdg-open` and an associated video
player. Each selected video is opened separately. Private temporary copies remain
in the system temporary directory after launch, because the player can continue
reading them after `xdg-open` exits; they last until system cleanup or manual
removal once playback is finished. These copies are not saved exports and have
no undo entry. The menu prints their location. Player errors are reported; on a
partial launch, temporary videos remain available to players already started.

Storage management (since 1.2.0): the menu asks for an existing temporary-storage
folder (blank uses the system default). CLI single-file export accepts
`--temp-directory DIR`. Sortmedia uses an owner-only managed subdirectory.
Before extraction, it checks filesystem free space against the complete original
sizes of selected Motion Photos plus a 1 MiB reserve; this is a conservative
upper bound, not an exact video-size estimate. Playback checks space again for
its retained copies, and export checks the destination again before writing.
Quotas, concurrent external writes and journal growth can still cause runtime
failures. Staging is removed on normal exit, cancellation and handled failures.
A killed process can leave staging for system cleanup.

The cleanup action touches only registered, unchanged playback copies older than
seven days in the selected managed storage. Active Sortmedia launch leases,
symlinks, hard-linked/edited/unregistered files, staging directories, original
photos and saved exports are excluded. It rechecks the selection before removal.
Close external players first: their lifetime cannot be inferred from `xdg-open`.
Older untracked 1.1.0 temporary directories are deliberately not auto-discovered
or deleted. These storage and reporting features are included in 1.2.0.

The command-line export below operates on one photo at a time and never alters the original:

```bash
sortmedia --extract-motion-video /photos/PXL.MP.jpg --destination /exports
sortmedia --extract-motion-video /photos/PXL.MP.jpg --destination /exports --copy
sortmedia --history
sortmedia --undo
```

The first command previews; `--copy` publishes a separate `PXL.MP.mp4`.
The export directory must already exist. Existing names (including symbolic
links) cause an error rather than being replaced. Export uses ExifTool's dedicated
`MotionPhotoVideo` / `EmbeddedVideoFile` binary fields, with a bounded JPEG XMP
length fallback for Pixel MicroVideo and Google containers. Version 1.2.0 also accepts JPEG GainMap items in Pixel HDR containers, prefers Samsung's
native payload over its padded Google field and resolves native `mpv2` range
records with strict bounds checks.
The fallback requires an exact JPEG/video boundary and rejects padding or
ambiguous layouts. Every export checks complete MP4 box framing. Missing video, stale metadata, unsupported layouts, extraction
warnings and malformed output fail explicitly. This is a container check,
not a guarantee of codec playability. No transcoding or FFmpeg runtime dependency
is introduced. Preview validates extraction in temporary storage without changing
the library or history. Allow temporary space for the embedded video.
Applied exports use verified publication and undo history in the current working
directory's `.sortmedia`. Run `--undo` from that same directory; it removes only
the unchanged exported file, preserving the original. Export is separate from
sorting and is not a TOML job option. Device variants outside these supported layouts are rejected.

Format references: [Android Motion Photo format](https://developer.android.com/media/platform/motion-photo-format),
[ExifTool Google tags](https://github.com/exiftool/exiftool/blob/master/lib/Image/ExifTool/Google.pm),
[ExifTool Samsung tags](https://github.com/exiftool/exiftool/blob/master/lib/Image/ExifTool/Samsung.pm).

Set `perceptual_duplicates = true` or pass `--perceptual` to detect visually
similar images with a difference hash. This is optional and never replaces the
exact SHA-256 check. Perceptual skipping applies only to images without
companions, so similarity cannot split or discard a RAW/JPEG/sidecar group.
Internal `.sortmedia` directories, including recoverable trash, are excluded
from both exact and perceptual destination indexes. Similarity decisions also
include earlier planned images, consistently in preview, copy and move.

Metadata is read in ExifTool batches of up to 250 files instead of launching
one process per file. Destination hashes and perceptual image hashes are built
in parallel, and progress is printed as `[current/total]`. If embedded metadata
has no date, common camera names such as `IMG_20240819_143052.jpg` are checked
before filesystem timestamps.

Date fallback is allowed only after a successful metadata read. If ExifTool
cannot run, exits with an error, reports an error or warning, or returns invalid,
missing, duplicate or unexpected file records, the whole job stops before any
media or run history is changed. The error identifies the affected file or
batch and includes the available ExifTool diagnostics; partial batch results
are never used. This also applies to filename normalization and Live Photo
scanning. Warnings stop processing too, since they may indicate incomplete or
corrupt metadata; inspect the reported files before retrying. Files whose names
contain line breaks are rejected because ExifTool's argument file is line-based.
A successful read without a capture date still uses the normal fallback chain.
CLI failures return exit status 1; `--json` emits an `error` event rather than a
successful summary, and `--quiet` still prints errors to standard error.


Use `--quiet` for cron jobs, `--json` for newline-delimited machine-readable
events, and `--max-depth N` to limit recursive scanning (`0` means only the
source directory):

```bash
sortmedia -r --quiet
sortmedia -r --json
sortmedia -r --recursive --max-depth 2
```

Multiple configs are executed in the order given:

```bash
sortmedia -c ~/photos/.sortmedia.toml -c /media/camera/.import.toml
```

## System-wide installation

```bash
sudo ./install.sh
sortmedia -h
man sortmedia
```

The command is available to every user, but normal Linux permissions still
apply to config, source, and destination directories.

File operations use Linux `renameat2(RENAME_NOREPLACE)` to reject occupied
destination names at execution, including files, directories, and dangling
symlinks created after preview. Copies are written to a private temporary file
in the destination directory and published only when copying finishes. Moves
between filesystems use the same copy/publish step before removing the source.
A filesystem or C library that does not support the required no-replace rename
causes the operation to fail; Sortmedia does not fall back to overwriting.

Copies are checked with SHA-256 while still staged and checked again after
publication. Journaled operations use their recorded expected hash. A copy is
not marked successful merely because the write returned without an error.
For moves between filesystems, both source and published destination are read
and verified again before the source is removed. File identity, size and
modification/change timestamps are checked to detect replacements and edits
while copying or verifying. Same-filesystem moves remain atomic renames;
when an expected hash is supplied it is checked before the rename.

An integrity mismatch stops the job, records the error in the journal, and
retains the source. Scratch files from failures before publication are removed.
If verification fails after publication, the published file is retained for
inspection as well. Automatic group rollback is skipped on integrity errors to
avoid discarding the only verified copy of an older source version. Undo also
refuses to delete that copy when the source changed after an integrity failure.
Resolve the reported conflict before retrying recovery. Verification adds extra
reads; it does not provide a lock against arbitrary writes by other programs,
nor a guarantee against later corruption or faulty storage reporting cached data.

Live Photo videos sent to recoverable trash during sorting retain their path
relative to the source beneath `.sortmedia/trash/<run-id>/`. Videos with the
same name in different source folders therefore remain separate and undoable.
The standalone cleanup tool likewise retains source-relative paths.

If a destination becomes occupied during execution, the operation stops with
an error. Rollback and undo also refuse to replace occupied original paths.
If normalization cannot restore an original name, it retains the original
bytes under a `.sortmedia-rename-*` staging name for recovery. Journaled
recovery and resumable undo are described below; these protections
do not make an entire job a single atomic transaction.

The internal `.sortmedia/` state directory contains plans and run history. It
is always excluded from recursive media scans.

Every `copy` or `move` run is recorded in durable run history under
`.sortmedia/history/`. View and undo runs from the job directory:

```bash
sortmedia --history
sortmedia --undo
sortmedia --undo RUN_ID
```

New journals use schema version 3 in one `<RUN_ID>.sqlite3` database per run.
Only changed entries are saved, with an independent durable transaction at
every safety boundary. SQLite uses DELETE rollback journaling and checked
EXTRA synchronization, followed by an explicit directory flush. Each operation
is committed before execution, with publication identity committed before rename.
Legacy schema 1/2 JSON journals remain readable and undoable without conversion.
Keep any SQLite `-journal` sidecar with its database after an interruption;
SQLite may need it to recover the last committed state. Back up the entire
`.sortmedia` directory, and do not downgrade to an old Sortmedia version while
recovery of schema 3 history is needed.
Successful operations are marked individually. Normalization records both
moves through its temporary filename, so interrupted staging can be recovered.
Journal files and file/directory changes are flushed with `fsync`; actual
power-loss durability still depends on the filesystem and storage device.

`sortmedia --undo RUN_ID` also accepts failed or interrupted runs. It validates
the reverse plan before changing files, saves progress per operation, and can
be repeated after a partial undo failure. An active run or concurrent undo is
rejected using a per-run lock. Fix a reported conflict (such as an occupied
original name) before retrying; files with changed contents or uncertain
ownership are left untouched. Copies selected for deletion are first moved to
a private, journaled `.sortmedia-undo-*` name and checked again before deletion.
A failed publication does not authorize deletion
of a foreign destination, even if it has identical contents. Completed journals
from earlier versions remain supported; schema 1 journals do not have recorded
file identities or pre-operation intents. Corrupt transactional history stops
automatic selection; an explicitly selected valid run can still be undone.

Undo counts are file operations, not necessarily unique media files. A normal
filename normalization uses two recorded moves per renamed file. Recovery is
an explicit reverse operation, not automatic continuation of the original sort.
Do not remove `.sortmedia-rename-*` recovery files before recovery completes.
Unpublished copy scratch files are cleaned when their ownership is recorded;
process termination during copying can leave an unrecorded `.sortmedia-copy-*`
scratch file, while the source remains in place. Filesystem mutations by other
programs during recovery remain a reason to stop and inspect the conflict.

Undo verifies the SHA-256 content before deleting a copied file or moving a
file back. It refuses to continue if a destination changed. Companion groups
roll back their already-completed operations if another member fails. Layout
and filename templates cannot use absolute paths or escape the destination
with `..`.

## Plex users

If a Sortmedia working directory is inside a Plex library, do not assume that
Plex will ignore `.sortmedia/trash` merely because the directory is hidden.
Create a file named `.plexignore` in the Plex library root and add:

```text
# Ignore Sortmedia state, history, and recoverable trash
.sortmedia/*
```

The rule excludes only `.sortmedia` and its contents. All other directories in
the library root continue to be scanned normally. Preserve any rules already
present in `.plexignore`, and add the rule to each Plex content root that may
contain a Sortmedia state directory.

After adding the rule, scan the Plex library again. Plex's **Empty Trash**
command removes stale entries from the Plex database; it is separate from
Sortmedia's recoverable `.sortmedia/trash` and does not purge those files.

## Distribution packages

Build all package formats supported by the current host:

```bash
./scripts/build-packages.sh
```

Available package targets:

- Debian, Ubuntu, and Linux Mint: `.deb`
- Fedora, RHEL, Rocky Linux, AlmaLinux, and openSUSE: `.rpm`
- Arch Linux and Manjaro: `PKGBUILD`
- Alpine Linux: `APKBUILD`
- Other Linux distributions: generic `.tar.gz`

GitHub Actions builds and validates DEB, RPM, Arch, and Alpine packages in
their native environments on every push and pull request.

Install the Debian package:

```bash
sudo apt install ./dist/sortmedia_1.2.0-1_all.deb
```

The generic archive installs under `/usr/local` when extracted at the root:

```bash
sudo tar -xzf dist/sortmedia-1.2.0-linux-any.tar.gz -C /
```

## Cron

Cron is the simplest distribution-independent way to process import folders
automatically. Always use absolute paths and confirm that the selected config
uses `operation = "copy"` or `operation = "move"`; a preview job reports the
plan but intentionally changes nothing.

Run the config in a directory every five minutes:

```cron
*/5 * * * * cd /data/import && /usr/bin/sortmedia -r --quiet
```

Run several independent configs on different schedules:

```cron
*/5 * * * * /usr/bin/sortmedia -c /media/iphone/.sortmedia.toml --quiet
*/10 * * * * /usr/bin/sortmedia -c /media/camera/.sortmedia.toml --quiet
```

Several configs can also run sequentially in one invocation:

```cron
*/5 * * * * /usr/bin/sortmedia -c /media/iphone/.sortmedia.toml -c /media/camera/.sortmedia.toml --quiet
```

Use `flock` to skip a new invocation when the previous run is still active:

```cron
*/5 * * * * /usr/bin/flock -n /tmp/sortmedia-iphone.lock /usr/bin/sortmedia -c /media/iphone/.sortmedia.toml --quiet
```

Use a separate lock file for each independent job. Cron has a restricted
environment, so ensure that `sortmedia`, `exiftool`, source directories, and
destination directories are accessible to the user who owns the crontab.

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## License

MIT

## Version 1.2.0

Download the [1.2.0 release](https://github.com/mfuryto/sortmedia/releases/tag/v1.2.0)
for the DEB package and `SHA256SUMS`. See [release notes](CHANGELOG.md) and
[verification evidence and limits](docs/RELEASE_READINESS.md). CI build artifacts
are validation outputs; published release assets are provided at the release link.

## Release verification

See [release readiness and recovery guidance](docs/RELEASE_READINESS.md) for
the verification matrix, reproducible large-library and isolated full-disk
checks, measured scope and remaining limitations. CI uploads JSON evidence;
a passing check does not publish a new release.
