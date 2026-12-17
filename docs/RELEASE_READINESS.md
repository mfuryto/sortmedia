# Sortmedia release verification

[Documentation index](README.md) · [Project overview](../README.md)

Version 1.3.0 adds interactive local run history, per-operation details and
selected undo with a validated preview and exact run-ID confirmation. The concise
README links to task-specific manuals under docs. Existing media protection,
Motion Photo export and temporary-storage features remain available.
The final main commit must pass CI before tagging and publication. CI upgrades
the published 1.2.0 DEB to the candidate version; historical releases remain
available. CI artifacts remain distinct from published release assets.

The suite contains 298 tests, including generated JPEG+MP4 Google container,
legacy Pixel MicroVideo and native Samsung SEF fixtures. They verify exact
video export bytes, single-file and batch undo, preview/apply parity, metadata
protection and MP names. Menu/storage tests cover plans, explicit valid-only
selection, metadata failures, collisions, source changes, rollback, capacity,
custom scratch folders and confirmed cleanup of unchanged old playback copies.

History-menu tests cover older-run selection, cancellation, pagination and
return navigation, active/corrupt/ambiguous histories, legacy JSON, failed and
partially undone runs, normalization, trash and export context. Journal changes
invalidate a confirmation; file/hash/ownership and directory-lock checks remain
active during preview and undo. No journal schema migration is required.

A separate [real-device verifier](MOTION_DEVICE_VERIFICATION.md) checks pinned
public Pixel 9 Pro XL HDR and Samsung Galaxy A34 5G files for detection, exact
video SHA-256, preview, export, undo and original preservation. ExifTool 12.40
and 13.44 passed locally; CI records the version actually used. Source media are
analysis-only downloads, not redistributed assets. The uploaded report contains
provenance and hashes without GPS or media contents.

Player launches are mocked in automated tests: desktop associations/playback
and all camera firmware/HEIC variants are not certified. Opening requires
xdg-open and a configured graphical desktop video player. Temporary capacity
estimates use full source sizes plus reserve; filesystem quotas and concurrent
external writes can still cause failures. Cleanup requires external players to
be closed and deliberately leaves untracked 1.1.0 playback directories alone.

The large-library and journal measurements below were collected for 1.0.0 and
retain their original version labels. Current CI reruns the library, full-disk,
package and upgrade checks for the release commit.

## Evidence and scope

Run the complete suite with dependencies installed:

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

The Debian CI job runs the suite, real-device checks, both verification tools below,
package installation checks and uploads JSON evidence as `library-verification`.
Fedora and Alpine run the suite too. Inspect the actual run for skips; a green
suite with an unavailable second filesystem is not cross-filesystem evidence.

| Scenario | Verification | What it establishes |
| --- | --- | --- |
| Large library | `scripts/verify-library.py`: 3,500 groups / 10,500 files | Complete discovery, metadata batching, planning and preview without media/history changes; SHA-256 manifests unchanged. |
| Copy/move and undo | Same tool: 500 groups / 1,500 files per operation in CI | Full journaled transfers and undo, original byte hashes restored, no published files left after undo. This is a sample, not a 10,500-file write benchmark. JSON reports separately measure durable journal time and cumulative snapshot bytes. |
| Multiple metadata batches | `test_release_verification`: 300 media + 150 sidecars | Preview and move agree; 250/50 media batches; all 450 files return to original names/bytes after undo. Metadata is stubbed in this regression test. |
| Full filesystem before execution | `scripts/verify-full-disk.py` | Real 4 MiB private tmpfs filled until kernel ENOSPC; preflight rejects the plan before creating history or changing media. |
| Filesystem fills after preflight | Same isolated tmpfs tool | Actual kernel ENOSPC during the second group; sources preserved, owned staging cleaned, previous group recoverable through journal/undo. |
| ENOSPC without mounting privileges | `/dev/full` regression test | Kernel-generated ENOSPC injected after a partial staging write; current group rolled back and prior completed group undone. This does not fill the destination filesystem. |
| Access denied | Real chmod + unprivileged subprocess | Destination write denial causes failure before media/history changes. Root CI drops to UID/GID 65534 so privileges cannot bypass the test. |
| Process interruption | SIGTERM and SIGKILL after move publication, before journal commit | A real terminated process leaves a pending journal entry; undo restores the original bytes and releases directory locks. Existing tests also cover normalization, trash and interrupted undo. |
| Different filesystems | Complete companion job between temporary storage and `/dev/shm`, plus lower-level integrity tests | Real kernel EXDEV handling, verified copy before source deletion, and cross-filesystem undo. Requires different `st_dev` values; skips explicitly if unavailable. |
| Corruption and late failures | Integrity/recovery/preflight suites | Injected corruption, changed sources/targets, journal-write errors and permission/space races fail safely. These remain useful alongside real OS tests. |
| Upgrade/recovery compatibility | Recovery tests and installed-package checks | Legacy completed journals remain undoable, all Python modules are packaged and installed launchers run outside the checkout. |

## Reproduce the large-library check

Use disposable fixtures only; the tool creates and removes its own temporary
library. It generates valid PNG files, generic XMP and qualified `.PNG.xmp`
sidecars. It never takes a user's existing media library as input.

```sh
PYTHONPATH=src python3 scripts/verify-library.py \
  --groups 3500 --apply-groups 500 --report library-verification.json
```

ExifTool is used by default. To isolate planning/filesystem behavior when it is
unavailable, explicitly select `--metadata simulated`. The JSON records that
choice. `--work-dir /path/with/space` selects the parent of the temporary
library, useful when `/tmp` has a quota. Only generated fixtures are created
and removed; existing media is never modified.

A local run on ext4 with simulated metadata passed for 10,500 preview files
and 450 files per copy/move/undo: preview 62.285 s, copy 4.933 s, copy undo
4.314 s, move 4.476 s, move undo 3.832 s, peak RSS 102,352 KiB. These are small
fixture files on one host, not throughput guarantees for full-size photos or
videos. CI's JSON report provides the corresponding real-ExifTool measurement.

## Reproduce an actually full filesystem

On a disposable Linux test host with root, `unshare`, `mount` and `umount`:

```sh
sudo env PYTHONPATH="$PWD/src" python3 scripts/verify-full-disk.py \
  --report full-disk-verification.json
```

The tool creates a private mount namespace with private propagation, mounts a
4 MiB tmpfs inside an automatically cleaned temporary directory and fills only
that filesystem. It refuses the initial mount namespace and unmounts in a
`finally` block. If namespaces/mount privileges are denied, this check fails;
it must not be reported as passed or replaced by filling the host filesystem.
The current local environment denies user-namespace setup; Debian CI supplies
the privileged isolated check. No private photos or external drives are used.

## Durable journal profiling

New runs use schema 3 SQLite history. Every intent, publication identity,
completion and undo checkpoint remains a separate committed transaction.
`journal_mode=DELETE` and `synchronous=EXTRA` are checked on each writer
connection; the parent directory is also explicitly flushed before returning.
See [SQLite's synchronization documentation](https://www.sqlite.org/pragma.html#pragma_synchronous).
No media operation is allowed to proceed after a failed journal save.

The verification tool reports `journal` metrics separately for copy, move and
each undo phase. `calls`/`completed` count acknowledged save boundaries, not
batched media operations. `seconds` measures the entire durable save, including
serialization and synchronization. `cumulative_bytes` counts logical JSON
payload submitted: changed rows for SQLite, whole snapshots for legacy JSON.
It excludes SQLite page and rollback-journal write amplification and is not a
physical device-write measurement. The retained `peak_snapshot_bytes` field is
the maximum logical payload per save; `peak_file_bytes` records main database
size. `wall_fraction` divides save time by total phase time. Metadata reading,
loading history, media hashes/transfers and undo planning are outside the save
timer but inside the phase timer.

The following table is the **pre-change JSON baseline**, retained for comparison.
A [recorded 3,000-file write profile](verification/journal-3000.json) passed
copy, move and both undo checks on ext4 with simulated metadata. It was measured
before the version bump; its historical JSON implementation source hash is
recorded. It is not the current SQLite implementation. Peak RSS was 103,796 KiB. Files are generated tiny fixtures,
so the results primarily expose bookkeeping rather than media throughput.

| Phase | Wall seconds | Journal-save seconds | Journal share | Cumulative JSON GB |
| --- | ---: | ---: | ---: | ---: |
| Copy | 60.954 | 44.328 | 72.72% | 9.222 |
| Undo copy | 103.128 | 96.513 | 93.59% | 22.650 |
| Move | 51.258 | 36.867 | 71.92% | 9.092 |
| Undo move | 67.809 | 63.871 | 94.19% | 20.322 |

The [450-file comparison](verification/journal-450.json) passed with the same
journal source hash. Increasing file count by 6.67x increased cumulative JSON
bytes by about 44.3x (copy: 0.208 GB to 9.222 GB; undo copy: 0.510 GB to
22.650 GB), consistent with quadratic snapshot costs. The smaller run took
4.993 s to copy, 4.310 s to undo copy, 4.472 s to move and 3.812 s to undo move.
Timings depend on CPU/storage/cache state; cumulative logical bytes make the
scaling cost clearer than a single wall-time comparison.

Each transfer made 9,002 snapshots; each undo made 9,001. Peak individual
snapshots were about 2–3 MB, but rewriting them accumulated many GB of logical
writes. That legacy design has quadratic snapshot costs: count and length
both grow with file count. Schema 3 removes that whole-snapshot rewrite cost.
Synchronization, hashing and undo validation still cost time; no unlimited
throughput guarantee follows from a small-file benchmark.

### Incremental SQLite results

The [new 3,000-file run](verification/journal-sqlite-3000.json) and
[450-file comparison](verification/journal-sqlite-450.json) passed copy, move
and both undo checks. Both reports record the exact source hashes of
`history.py` and `journal_store.py`, the linked SQLite version and metric scope.
No verification, commit boundary or synchronization was disabled.

| Phase | JSON baseline seconds | SQLite seconds | SQLite save seconds | SQLite logical JSON MB |
| --- | ---: | ---: | ---: | ---: |
| Copy | 60.954 | 36.317 | 19.093 | 4.530 |
| Undo copy | 103.128 | 25.803 | 19.627 | 6.471 |
| Move | 51.258 | 33.013 | 18.628 | 4.472 |
| Undo move | 67.809 | 22.785 | 18.887 | 5.514 |

The observed overall speedup is 1.55–4.00x for 3,000 files. Save counts remain
9,002 per transfer and 9,001 per undo. Logical JSON payload falls from 9–23 GB
of repeated snapshots to about 4.5–6.5 MB of changed rows. SQLite page and
rollback-journal writes are additional and are not measured by these payload
counts; this is not a claim of physical device-write reduction by that ratio.

Increasing file count from 450 to 3,000 (6.67x) now increases payload by about
6.66x instead of the legacy 44.3x. Small jobs have SQLite/commit overhead: the
450-file run took 5.087 s to copy, 3.675 s to undo copy, 4.753 s to move and
3.254 s to undo move. Copy/move were slightly slower than their JSON baseline;
undo was faster. Peak RSS for the larger run was 119,508 KiB and the largest
observed main database was 5,275,648 bytes. These costs and the remaining
per-operation synchronization/undo-validation work must not be hidden by an
unlimited scalability claim. Timings were measured on the same host/filesystem
at different times and vary with load; commit counts and logical byte volumes
show the design change more directly than timings alone.

New tests cover separately committed intent/identity before publication,
changed-row-only updates, SQLite capacity exhaustion, failed directory sync,
initialization cleanup, a killed uncommitted transaction with a hot rollback
journal, short concurrent history readers, legacy history, and corrupt-history
selection. Existing process-signal, no-overwrite, integrity, normalization,
trash and resumable-undo tests remain in the full suite.

To reproduce a larger write profile with disposable fixtures:

```sh
PYTHONPATH=src python3 scripts/verify-library.py \
  --groups 1000 --apply-groups 1000 --metadata simulated \
  --work-dir . --report journal-3000.json
```

Simulated metadata isolates filesystem/journal costs; CI uses real ExifTool for
its 1,500-file write sample. All runs still perform real byte transfers,
verification, durable journal writes and undo. No journal fsync or verification
is disabled for profiling. See the [publishing checklist](RELEASE_CHECKLIST.md)
for how this evidence is used before any tag or release is published.

## Operating and recovery guidance

- Preview the exact configuration before applying. Every invocation rebuilds
  and validates its plan; external changes can invalidate an earlier preview.
- Keep adequate space for journal growth, filesystem metadata and quotas;
  preflight estimates media-copy bytes, not these additional costs.
- If a job fails, preserve both source and destination. Review the error and run
  history before retrying. Earlier completed groups can remain after a runtime
  failure; undo the selected run rather than manually deleting uncertain files.
- After freeing space or restoring permissions, retry undo for a failed or
  interrupted run. Undo validates ownership and hashes before changing files.
- Do not delete recoverable trash until the media and relevant runs are checked.
  Permanently purged files cannot be recovered through undo.
- Metadata errors/warnings stop the job. ExifTool batch-count summaries are
  informational and do not weaken per-file response validation. Inspect the reported files instead of
  selecting another date merely to bypass an unreadable metadata record.

## Release boundary and remaining limits

These checks cover Linux local-filesystem behavior and deterministic faults.
Different filesystems are not the same as two physical disks. Power-loss/reboot
recovery, disconnected devices, real disk hardware faults, network filesystem
semantics, filesystem-specific quotas and full-size multi-terabyte libraries
are not certified by this evidence. No automatic guarantee is made for NAS,
FAT/exFAT, bind-mount aliases or multiple hosts. Unsupported atomic no-replace
operations must fail rather than overwrite a file.

New SQLite history persists only changed rows. Legacy schema 1/2 JSON runs
continue using atomic snapshots when undone, without automatic conversion.
Back up the entire history directory, including any SQLite rollback sidecars;
a crashed writer may require them to recover the last committed state. Do not
downgrade to a release that cannot read schema 3 while recovery is pending.
Corrupt transactional history stops automatic selection. An explicitly selected
valid run can still be recovered even when an unrelated database is corrupt.
SQLite recovery may write to history when opening a hot rollback journal.
Large jobs still incur per-operation synchronization and validation costs.
Benchmark disposable data on intended storage before advertising a scale.

The 1.3.0 version fields and [release notes](../CHANGELOG.md) are
updated together. CI installs the actually published 1.2.0 DEB and upgrades to
the candidate package, checking both reported versions. Supported package and
prefix installs include these notes and the readiness guide.

Before publishing, confirm green CI for the final commit, review the uploaded
reports and supported scope, then authorize the tag and release assets.
Do not infer release authorization from a successful verification run.
