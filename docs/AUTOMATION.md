# Automation and integrations

[Documentation index](README.md) · [Project overview](../README.md)

Schedule jobs and keep Sortmedia state out of other media-library scanners.

## Cron

Cron is the simplest distribution-independent way to process import folders
automatically. Always use absolute paths and confirm that the selected config
uses `operation = "copy"` or `operation = "move"`; a preview job reports the
plan but intentionally changes nothing.

Run the config in a directory every five minutes:

```cron
*/5 * * * * cd /data/import && /usr/bin/sortmedia -r --quiet
```

Run several independent configs on different schedules:

```cron
*/5 * * * * /usr/bin/sortmedia -c /media/iphone/.sortmedia.toml --quiet
*/10 * * * * /usr/bin/sortmedia -c /media/camera/.sortmedia.toml --quiet
```

Several configs can also run sequentially in one invocation:

```cron
*/5 * * * * /usr/bin/sortmedia -c /media/iphone/.sortmedia.toml -c /media/camera/.sortmedia.toml --quiet
```

Use `flock` to skip a new invocation when the previous run is still active:

```cron
*/5 * * * * /usr/bin/flock -n /tmp/sortmedia-iphone.lock /usr/bin/sortmedia -c /media/iphone/.sortmedia.toml --quiet
```

Use a separate lock file for each independent job. Cron has a restricted
environment, so ensure that `sortmedia`, `exiftool`, source directories, and
destination directories are accessible to the user who owns the crontab.

## Plex

If a Sortmedia working directory is inside a Plex library, do not assume that
Plex will ignore `.sortmedia/trash` merely because the directory is hidden.
Create a file named `.plexignore` in the Plex library root and add:

```text
# Ignore Sortmedia state, history, and recoverable trash
.sortmedia/*
```

The rule excludes only `.sortmedia` and its contents. All other directories in
the library root continue to be scanned normally. Preserve any rules already
present in `.plexignore`, and add the rule to each Plex content root that may
contain a Sortmedia state directory.

After adding the rule, scan the Plex library again. Plex's **Empty Trash**
command removes stale entries from the Plex database; it is separate from
Sortmedia's recoverable `.sortmedia/trash` and does not purge those files.

See [usage](USAGE.md) for JSON output and ordered jobs, and
[safety and recovery](SAFETY_AND_RECOVERY.md) for built-in directory locking.
