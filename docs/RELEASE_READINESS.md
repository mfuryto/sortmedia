# Verification before Sortmedia 1.0

No 1.0 release has been published. The source/package version remains 0.4.0
until a release is explicitly authorized. CI package builds are validation
artifacts, not new published DEB releases.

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
| Copy/move and undo | Same tool: 150 groups / 450 files per operation in CI | Full journaled transfers and undo, original byte hashes restored, no published files left after undo. This is a sample, not a 10,500-file write benchmark. |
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
  --groups 3500 --apply-groups 150 --report library-verification.json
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

Before publishing 1.0, review the latest CI reports and these limitations,
choose the supported platform/filesystem claims, then update the version in
all packaging metadata together, add release notes and publish the authorized
packages. Do not infer release authorization from a successful verification run.
