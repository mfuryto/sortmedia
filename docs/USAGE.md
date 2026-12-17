# Using Sortmedia

[Documentation index](README.md) · [Project overview](../README.md)

Use the interactive menu or run directory-local jobs from the command line.

## Interactive menu and local jobs

```bash
./bin/sortmedia -c /path/to/job/.sortmedia.toml
```

Run without arguments in a terminal to open the interactive menu for the
current working directory:

```bash
cd /path/to/media-job
sortmedia
```

The menu can create `.sortmedia.toml` in that directory or run an existing
local config. Non-interactive scripts and cron jobs must use `--config`.

When a local config already exists, the menu can update its operation and
directory layout in place. The same `.sortmedia.toml` is overwritten while its
other settings and comments are preserved.

Run the config in the current working directory without opening the menu:

```bash
sortmedia -r
```

The wizard displays the current working directory as both the suggested source
and destination. The default layout uses year as the primary level:

```text
<current directory>/<year>/<month>/<day>/
```

The create and update menus show described layout choices with examples:

```text
1) Year only: {year}                         -> 2026/
2) Year and month: {year}/{month}            -> 2026/08/
3) Year, month, and day: {year}/{month}/{day} -> 2026/08/22/
```

A custom template may use `{year}`, `{month}`, `{day}`, `{date}`, `{time}`,
`{original}`, and `{extension}`.

Settings can be overridden with multiple flags. Overrides affect only the
current run and do not modify the config file:

```bash
sortmedia -r --move --recursive
sortmedia -r -d /archive --layout "{year}/{month}"
sortmedia -f /media/camera -d /photos --copy
```

## Output, recursion and multiple jobs

Use `--quiet` for cron jobs, `--json` for newline-delimited machine-readable
events, and `--max-depth N` to limit recursive scanning (`0` means only the
source directory):

```bash
sortmedia -r --quiet
sortmedia -r --json
sortmedia -r --recursive --max-depth 2
```

Multiple configs are executed in the order given:

```bash
sortmedia -c ~/photos/.sortmedia.toml -c /media/camera/.import.toml
```

## More commands

Use `sortmedia --help` or `man sortmedia` for the command reference.
[Configuration](CONFIGURATION.md) describes TOML settings and templates.
[Maintenance](MAINTENANCE.md) covers Live Photo cleanup and filename normalization;
[Motion Photos](MOTION_PHOTOS.md) covers menu option 7.
For scheduling, see [automation and integrations](AUTOMATION.md).
