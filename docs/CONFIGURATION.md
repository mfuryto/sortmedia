# Configuration

[Documentation index](README.md) · [Project overview](../README.md)

A hidden TOML file defines each job. Start with preview and review its paths before copying or moving.

**On this page:** [Settings](#settings-at-a-glance) · [Templates](#directory-and-filename-templates) · [Exclusions](#folder-exclusions) · [Filename dates](#dates-from-filenames) · [Timezones](#timezones)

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

## Settings at a glance

| Setting | Default / accepted values | Purpose |
| --- | --- | --- |
| `operation` | `preview`, `copy`, `move`; default `preview` | Select whether files change |
| `recursive` | `false` | Include subdirectories when `true` |
| `max_depth` | Omitted, or a non-negative integer | Limit recursive depth; `0` means the source directory only |
| `layout` | `{year}/{month}/{day}` | Destination directory pattern |
| `filename` | `{date}_{time}_{original}` | Basename pattern; the original extension is appended automatically |
| `duplicates` | `hash`, `rename`, `skip`; default `hash` | [Duplicate policy](MEDIA_HANDLING.md#exact-duplicates-and-group-collisions) |
| `perceptual_duplicates` | `false` | [Visual matching](MEDIA_HANDLING.md#visual-duplicates) for eligible images |
| `live_photo_videos` | `include`, `leave`, `trash`; default `include` | [Confirmed Apple video policy](MAINTENANCE.md#apple-live-photo-policy-during-sorting) |
| `exclude_folders` | `[]` | Source-folder exclusion rules |
| `filename_date_order` | `ymd`, `dmy`, `mdy`; default `ymd` | Date order for filename fallback |
| `timezone` | `local`, `UTC`, or an IANA name | Timestamp conversion before rendering |

`folder` and `destination` default to the configuration directory. Paths in the
example above are relative to that directory, not the terminal's current directory.
Motion Photo export and temporary storage are separate menu/CLI actions, not TOML
sorting settings; see [Motion Photos](MOTION_PHOTOS.md).

## Directory and filename templates

| Placeholder | Example |
| --- | --- |
| `{year}` | `2026` |
| `{month}` | `08` |
| `{day}` | `22` |
| `{date}` | `2026-08-22` |
| `{time}` | `16-19-05` |
| `{original}` | `DSC_1042` |
| `{extension}` | `nef` (lowercase, without the dot) |

For example, `layout = "{year}/{month}"` produces `2026/08/`. Absolute output
paths and `..` traversal are rejected. The filename template defines a basename;
do not add the extension unless you intend it to appear twice. Companion groups
retain shared names, and Motion Photos retain their `MP` ending.

## Folder exclusions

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

Filename normalization and Live Photo cleanup ask for a JSON array of exclusions, for example
`["Cache", "backups/**/raw"]`. Press Enter to use local config rules, or enter
`[]` to clear them for that run. Without a config the default is `[]`; no config
is created. Maintenance paths are rooted at the current directory. If local
rules belong to a different configured source, maintenance stops rather than
silently reinterpret those paths. Changes to the prompt are temporary.

Exclusions control source operations, not the destination duplicate index.
Destination files, including excluded folders when source and destination are
the same, may still be read and cause an incoming duplicate to be skipped.
History, undo, and explicit permanent trash cleanup do not use these rules.

## Dates from filenames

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

## Timezones

`timezone` may be `local`, `UTC`, or an IANA name such as `Europe/Oslo`.
Timezone-aware video timestamps are converted before directory and filename
templates are rendered.

## Preview before applying

Keep `operation = "preview"` while adjusting settings. CLI overrides apply only
to that run. See [usage](USAGE.md) for examples and [safety and recovery](SAFETY_AND_RECOVERY.md)
for preflight checks, locking, run history and undo.
