# Verification before Sortmedia 1.0

The repository prepares source/package version 1.0.0; it is not published.
The latest published release remains 0.4.0. CI builds and the prepared release
notes are validation candidates, not published DEB releases. Publishing the
1.0.0 tag/assets still requires explicit release authorization.

## Evidence and scope

Run the complete suite with dependencies installed:

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

The Debian CI job runs the suite, both verification tools below, package
installation checks and uploads JSON evidence as `pre-1.0-verification`.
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

The verification tool reports `journal` metrics separately for copy, move and
each undo phase. `calls`/`completed` count durable snapshots; `seconds` measures
the actual atomic JSON save including serialization, writing, file fsync,
replacement and parent-directory fsync. `cumulative_bytes` sums successfully
saved snapshot lengths, and `peak_snapshot_bytes` records the largest one.
`wall_fraction` is journal-save time divided by total phase wall time. These
are logical bytes submitted by the application, not physical SSD write counts.
Metadata reading, hashing, media transfers and JSON loading are outside the
journal-save timer but inside the overall phase time.

A [recorded 3,000-file write profile](verification/journal-3000.json) passed
copy, move and both undo checks on ext4 with simulated metadata. It was measured
before the version bump; the journal implementation is unchanged and its source
hash is recorded. Peak RSS was 103,796 KiB. Files are generated tiny fixtures,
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
writes. This is a known quadratic-cost design: snapshot count and snapshot
length both grow with file count. No throughput promise for very large write
jobs is made. Increasing file size also introduces transfer/hash time, which
these tiny-file measurements do not model. Journal optimization is separate
work requiring the same crash-recovery guarantees; no durability checks were
removed for this candidate.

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

The journal currently rewrites its JSON state as entries change. Large write
jobs may spend substantial time updating history; the sample timings do not
certify unlimited write scalability. Benchmark a representative disposable
copy on the intended storage before selecting an advertised scale for 1.0.

The 1.0.0 version fields and [prepared release notes](../CHANGELOG.md) are
updated together. CI installs the actually published 0.4.0 DEB and upgrades to
the candidate package, checking both reported versions. Supported package and
prefix installs include these notes and the readiness guide.

Before publishing, confirm green CI for the final commit, review the uploaded
reports and supported scope, then authorize the tag and release assets.
Do not infer release authorization from a successful verification run.
