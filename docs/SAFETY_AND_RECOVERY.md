# Safety, history and recovery

[Documentation index](README.md) · [Project overview](../README.md)

Understand preview, integrity checks and recovery before operating on an important library.

**On this page:** [Preflight](#preview-and-preflight) · [Locks](#concurrent-jobs) · [Transfers](#no-overwrite-transfers-and-integrity) · [History and undo](#run-history-and-undo) · [Interrupted runs](#journal-format-and-interrupted-runs)

## Preview and preflight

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

## Concurrent jobs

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

## No-overwrite transfers and integrity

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

## Run history and undo

The internal `.sortmedia/` state directory contains run history and recoverable trash. It
is always excluded from recursive media scans.

Every `copy` or `move` run is recorded in durable run history under
`.sortmedia/history/`. View and undo runs from the job directory:

```bash
sortmedia --history
sortmedia --undo
sortmedia --undo RUN_ID
```

Menu option **8) Run history and undo** (since 1.3.0) adds paged run details, a
validated undo preview and confirmation of a specific run ID. See the
[history manual](HISTORY.md) for the complete workflow. Existing CLI commands
and recovery checks remain available.

## Journal format and interrupted runs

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

For measured scope and storage limitations, see [release verification](RELEASE_READINESS.md).
