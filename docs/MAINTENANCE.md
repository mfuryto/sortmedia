# Library maintenance

[Documentation index](README.md) · [Project overview](../README.md)

Maintain existing libraries without running a sort job. Always review the displayed scope and plan.

## Apple Live Photo policy during sorting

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

## Clean up existing Live Photo videos

The main interactive menu also provides a separate cleanup tool for existing
libraries. It scans all subdirectories and lists only image/video pairs with
matching Apple `ContentIdentifier`/`MediaGroupUUID` metadata. Before confirmation it shows the
video, paired image, individual size, duration when available, metadata proof,
and total size. Filename-only matches are explicitly excluded, and the user
must type `MOVE` before videos are moved to recoverable trash. It works with or
without a `.sortmedia.toml` config and does not perform any sorting.
It asks whether subdirectories should be included, with `yes` as the default.

## Permanently empty recoverable trash

Main-menu option 5 permanently removes files from `.sortmedia/trash` after
showing file count and total size. It requires typing `DELETE` exactly and
keeps history files, although runs referencing deleted trash content can no
longer be undone.

## Normalize filenames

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

## Progress and scope

Long maintenance jobs show a moving progress line for discovery, metadata
reading, planning, and applying changes. Preview and completion summaries show
the affected file count out of the total inspected. Live Photo cleanup likewise
reports confirmed companions out of every video scanned.

For embedded Android videos and temporary playback cleanup, use
[Manage Motion Photo videos](MOTION_PHOTOS.md).
See [safety and recovery](SAFETY_AND_RECOVERY.md) before purging trash or recovering a run.
