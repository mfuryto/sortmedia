# Release notes

## 1.3.0 — 2026-12-17

- Add menu option 8 for paged local run history, per-operation details and
  selected undo with a validated preview and exact run-ID confirmation.
- Show active and unreadable runs explicitly. Preserve hash/ownership checks,
  directory locks, legacy JSON support and resumable undo; history changes
  invalidate a pending confirmation.
- Label new video exports and display their original-photo context while
  retaining the actual transfer source and existing recovery semantics.
- Replace the long README with a concise introduction and quick start. Add
  indexed, task-specific manuals under docs with settings tables and navigation.
  Live Photos and Motion Photos appear together in the normal feature overview.
- Publish a verified DEB, checksums and release notes. CI tests upgrade from
  the published 1.2.0 package and includes all 298 tests plus device verification.

## 1.2.0 — 2026-12-17

- Verify pinned public Pixel 9 Pro XL HDR and Galaxy A34 5G analysis samples
  without bundling third-party media; record source/video hashes and undo checks.
- Prefer Samsung native video data, resolve bounded mpv2 ranges and support
  Pixel JPEG GainMap items during strict offset extraction.
- Report ready, ordinary and problem files in folder plans. Require EXPORT VALID
  or OPEN VALID to skip problems explicitly; default strict API behavior remains.
- Allow a temporary-storage folder, preflight conservative extraction capacity,
  recheck publication/playback space, and offer explicit cleanup of registered,
  unchanged playback copies older than seven days. Originals stay untouched.
- Publish the verified DEB package with SHA-256 checksums and release notes;
  CI validates an upgrade from the published 1.1.0 package.

## 1.1.0 — 2026-12-17

- Add menu option 7, Manage Motion Photo videos, with export plans, journaled
  exports and desktop video playback for a photo or folder. Respect recursive
  scope and folder exclusions, preserve subdirectories, preflight complete
  batches, and keep originals unchanged. Player copies use private temporary
  storage retained until system cleanup; saved exports support undo.

- Recognize Pixel/Google and Samsung Motion Photo metadata conservatively,
  including legacy MicroVideo, container semantics and native Samsung markers.
- Exclude recognized incoming, planned and destination images/groups from
  visual duplicate matching; exact SHA-256 matching still uses complete bytes.
- Preserve/add the MP basename ending through sorting, collision counters and
  filename normalization, including qualified sidecars and reversible history.
- Report metadata-only detection without claiming decoded or playable video.
- Add explicit single-photo `--extract-motion-video PHOTO --destination DIR`
  export, preview by default and applied with `--copy`. Preserve originals,
  validate MP4 framing, reject collisions and journal verified exports for undo.
  AVIF support remains deferred.

## 1.0.0 — 2026-12-17

Sortmedia 1.0.0 is the first stable release. The DEB package and SHA-256
checksums are available in [GitHub Releases](https://github.com/mfuryto/sortmedia/releases/tag/v1.0.0).

### Safety and predictability

- Atomic no-overwrite publication and SHA-256 verification protect copying and
  cross-filesystem moves before the original is removed.
- Durable intent/identity journals support safe undo and recovery of failed or
  interrupted jobs, including normalization and recoverable Live Photo trash.
- Full-job planning validates paths, conflicts, permissions, source snapshots
  and estimated per-filesystem media-copy capacity before changes begin.
- Shared directory locks prevent cooperating jobs, maintenance and undo from
  mutating overlapping directory trees on the same host.
- ExifTool errors, warnings and invalid/incomplete responses stop the job;
  successful reads without capture dates retain documented date fallback.
  Normal multi-file read-count summaries are informational.

### Related files and duplicates

- RAW/JPEG and Live Photo groups retain a shared folder/basename, including
  generic and qualified sidecars such as `.CR3.xmp` and `.JPG.xmp`.
- Filename collisions rename or skip whole groups; partial duplicate matches
  do not split groups. Perceptual skipping applies only to standalone images.
- Exact and perceptual indexes exclude internal `.sortmedia` trash.
- Source-folder exclusions and validated filename-date order are shared by
  sorting and relevant maintenance tools.

### Verification and installation

The repository includes large-library and journal profiling, isolated full-disk
verification, real access/signal/filesystem-boundary tests, and package upgrade
validation from the published 0.4.0 DEB. Verification/readiness guidance and
these notes are shipped with supported package formats and prefix installs.
See [the evidence and limitations](docs/RELEASE_READINESS.md) before choosing
storage or workload expectations.

### Upgrade and operating limits

Existing directory-local TOML configurations remain valid. Existing legacy
completed journals remain supported by undo; failed/interrupted history must
be retained until recovery is verified. Back up media and `.sortmedia` history
before upgrading; do not permanently purge recoverable trash during recovery.

Linux with Python 3.10+ and ExifTool is supported; Pillow enables perceptual
matching. Filesystems must support the required atomic no-replace operations.
NAS semantics, cross-host locks, bind-mount aliases, power-loss guarantees and
unlimited large-job scalability are not certified. New schema 3 journals use
incremental SQLite transactions instead of repeatedly rewriting full JSON
snapshots. Every existing safety boundary remains separately committed with
EXTRA synchronization and an explicit directory flush. Schema 1/2 JSON history
remains undoable without conversion; older Sortmedia cannot recover schema 3.
A 3,000-file local comparison improved overall copy/move/undo times by
1.55–4.00x while preserving 9,002/9,001 save boundaries. Logical JSON payload
is now about 4.5–6.5 MB per phase instead of 9–23 GB of complete snapshots;
SQLite page/journal amplification is additional. Small-job copy/move overhead
and the full measurement scope are documented in the readiness guide.

## 0.4.0 — published

Filename-date parsing with explicit regional order and validated normalization.
Previous releases and published assets remain available in GitHub Releases.
