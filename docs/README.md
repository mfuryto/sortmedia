# Sortmedia manuals

[Project overview](../README.md) · [Release notes](../CHANGELOG.md)

Start with installation and usage. The remaining guides cover individual tasks
and the safety rules behind them. These manuals describe Sortmedia 1.2.0, with newer source features marked as unreleased.

## Recommended first run

1. [Install Sortmedia](INSTALLATION.md#install-the-published-deb).
2. [Create a local job](USAGE.md#interactive-menu-and-local-jobs) and choose source/destination folders.
3. Keep `operation = "preview"` and [review the plan](USAGE.md#preview-and-run-a-job).
4. Read [safety and undo](SAFETY_AND_RECOVERY.md), then choose copy or move.

## Get started

- [Installation](INSTALLATION.md): dependencies, published DEB, source install and package builds.
- [Using Sortmedia](USAGE.md): interactive menu, local jobs, overrides, progress and CLI output.
- [Configuration](CONFIGURATION.md): hidden TOML files, paths, exclusions, date parsing and timezones.

## Organize and maintain a library

- [Related files, duplicates and metadata](MEDIA_HANDLING.md): shared names, sidecars and date fallback.
- [Library maintenance](MAINTENANCE.md): Apple Live Photo cleanup, trash and filename normalization.
- [Android Motion Photos](MOTION_PHOTOS.md): recognition, protected duplicates, export plans, MP4 export, playback and temporary storage.
- [Run history and selected undo](HISTORY.md): inspect past operations and choose a run in the menu (unreleased).
- [Safety, history and recovery](SAFETY_AND_RECOVERY.md): preflight, directory locks, integrity verification and undo.
- [Automation and integrations](AUTOMATION.md): scheduled jobs and Plex library exclusions.

## Development and verification

- [Development](DEVELOPMENT.md): local setup and contribution workflow.
- [Release verification](RELEASE_READINESS.md): test matrix, measured performance, storage scope and recovery limits.
- [Real-device Motion Photo verification](MOTION_DEVICE_VERIFICATION.md): sample provenance, pinned hashes and reproduction.
- [Release publication checklist](RELEASE_CHECKLIST.md): requirements for publishing a version.

Run `sortmedia --help` for CLI options or `man sortmedia` for the installed
command manual. Source-checkout commands in these guides assume the repository
root unless a different working directory is shown.
