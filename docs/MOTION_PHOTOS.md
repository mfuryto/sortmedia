# Android Motion Photos

[Documentation index](README.md) · [Project overview](../README.md)

Pixel and Samsung support, safe video export, desktop playback and temporary storage.

**On this page:** [Recognition](#recognition-and-duplicate-protection) · [Names](#filenames-and-companion-groups) · [Menu](#manage-motion-photo-videos) · [Playback](#open-videos-in-a-player) · [Storage and cleanup](#temporary-storage-and-cleanup) · [CLI export](#command-line-export)

## Recognition and duplicate protection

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

## Filenames and companion groups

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
[device-fixture provenance and reproduction](MOTION_DEVICE_VERIFICATION.md).
Basic support was introduced in 1.1.0; 1.2.0 includes the device fixes, folder
reporting and storage management described below.

## Manage Motion Photo videos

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

## Open videos in a player

Opening videos requires a graphical desktop, `xdg-open` and an associated video
player. Each selected video is opened separately. Private temporary copies remain
in the system temporary directory after launch, because the player can continue
reading them after `xdg-open` exits; they last until system cleanup or manual
removal once playback is finished. These copies are not saved exports and have
no undo entry. The menu prints their location. Player errors are reported; on a
partial launch, temporary videos remain available to players already started.

## Temporary storage and cleanup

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

## Command-line export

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

## Format references

Format references: [Android Motion Photo format](https://developer.android.com/media/platform/motion-photo-format),
[ExifTool Google tags](https://github.com/exiftool/exiftool/blob/master/lib/Image/ExifTool/Google.pm),
[ExifTool Samsung tags](https://github.com/exiftool/exiftool/blob/master/lib/Image/ExifTool/Samsung.pm).
