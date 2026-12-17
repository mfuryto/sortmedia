# Release publication checklist

[Documentation index](README.md) · [Project overview](../README.md)

This is the publication procedure for 1.2.0 and a reference for future
releases. It does not itself authorize publishing another release. Historical
releases remain available; the published 1.1.0 DEB is the upgrade baseline.

1. Confirm all checks pass on the exact final `main` commit. Use only `main`
   and `staging`; synchronize their contents after merging the reviewed PR.
2. Review the `library-verification` artifact: the real-ExifTool large preview,
   the larger copy/move/undo sample, durable journal measurements and the private
   genuinely-full-filesystem report must pass. Do not count skipped system
   checks as evidence. Also require the pinned Pixel/Samsung device report to
   pass, including exact video hashes and preserved originals; do not publish
   third-party sample media.
3. Review the larger local 3,000-file write profile and documented journal cost.
   Review the SQLite comparison and preserved commit boundaries. Accept the supported scope and avoid promising unlimited library throughput,
   NAS semantics or power-loss guarantees that were not verified.
4. Confirm the published 1.1.0 DEB installed and upgraded to 1.2.0 in Debian CI,
   installed `sortmedia --version` reports the candidate version, all package
   formats build, and notes/readiness documentation are included.
5. Review the relevant `CHANGELOG.md` section as the release description and the recovery guidance.
   Keep personal library/configuration paths and private metadata out of notes
   and artifacts.
6. Obtain explicit authorization to publish. Until then do not create a release,
   publish a `v1.2.0` tag or upload DEB/release assets.
7. After authorization, tag the verified commit as `v1.2.0`, build packages from
   that exact tree, generate SHA-256 checksums and publish the approved assets
   with the approved release notes. Verify asset version/checksums and download
   links after publication.
8. Update the README's latest-published installation example and the prepared
   status labels in documentation to reflect the actual publication. Preserve
   historical release history and the measured verification evidence.

CI builds candidates for validation; creating those artifacts is not the same
as publishing a new DEB release. Do not reuse a stale local `dist/` directory as
release input without confirming every asset came from the verified commit.
