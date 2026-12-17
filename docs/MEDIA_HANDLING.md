# Related files, duplicates and metadata

[Documentation index](README.md) · [Project overview](../README.md)

How Sortmedia preserves companion groups and chooses capture dates.

## Companion groups

Related files with the same base name are handled as one companion group. This
includes RAW+JPEG pairs, Apple Live Photo image+video pairs, and `.xmp`, `.aae`,
or `.thm` sidecars. Every companion keeps its original bytes and metadata while
receiving the same destination folder and base filename. Qualified sidecars
such as `IMG.CR3.xmp` and `IMG.JPG.xmp` follow their respective media files as
`<new-name>.cr3.xmp` and `<new-name>.jpg.xmp`; a shared `IMG.xmp` remains
`<new-name>.xmp`. Orphan sidecars and symlinks are left untouched. Ambiguous
roles (for example, two XMP files differing only in case) stop the job before
any file is changed.

## Exact duplicates and group collisions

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

## Visual duplicates

Set `perceptual_duplicates = true` or pass `--perceptual` to detect visually
similar images with a difference hash. This is optional and never replaces the
exact SHA-256 check. Perceptual skipping applies only to images without
companions, so similarity cannot split or discard a RAW/JPEG/sidecar group.
Internal `.sortmedia` directories, including recoverable trash, are excluded
from both exact and perceptual destination indexes. Similarity decisions also
include earlier planned images, consistently in preview, copy and move.

## Capture dates and metadata errors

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

Read [Motion Photo handling](MOTION_PHOTOS.md) for embedded-video protection and
[configuration](CONFIGURATION.md) for date-order and timezone settings.
