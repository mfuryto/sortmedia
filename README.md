# Sortmedia

[![Linux](https://img.shields.io/badge/platform-Linux-2ea44f)](https://github.com/mfuryto/sortmedia)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776ab)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![Package validation](https://github.com/mfuryto/sortmedia/actions/workflows/packages.yml/badge.svg)](https://github.com/mfuryto/sortmedia/actions/workflows/packages.yml)

**Organize your photos and videos. Keep your originals intact.**

Sortmedia is a Linux command-line tool with an interactive menu. It organizes
photos, videos and RAW files into folders by capture date, keeping related
files together. Everything runs locally, using ordinary files and a small
configuration file in your job directory.

Preview first, then copy or move. Embedded metadata stays untouched, existing
files are never overwritten, and recorded operations support hash-verified undo.

## What it handles

- **Photos, videos and RAW:** configurable date-based folders and filenames.
- **Related files:** RAW/JPEG pairs and XMP, AAE and THM sidecars share a basename.
- **Apple Live Photos:** keep paired videos, leave them behind or move confirmed
  companions to recoverable trash.
- **Pixel and Samsung Motion Photos:** preserve embedded videos and MP names,
  protect against visual duplicate mistakes, and optionally export or play MP4s.
- **Duplicates:** exact SHA-256 checks, plus optional visual matching for eligible
  standalone images.
- **Existing libraries:** normalize filenames, review history and undo changes,
  manage recoverable trash, or automate imports with cron.

```text
Incoming/                    Archive/2026/08/22/
├── DSC_1042.NEF              ├── 2026-08-22_16-19-05_DSC_1042.nef
├── DSC_1042.JPG      →       ├── 2026-08-22_16-19-05_DSC_1042.jpg
└── DSC_1042.XMP              └── 2026-08-22_16-19-05_DSC_1042.xmp
```

## Install and try it

Download the DEB and `SHA256SUMS` from the
[latest release: 1.2.0](https://github.com/mfuryto/sortmedia/releases/tag/v1.2.0).
For Debian, Ubuntu or Linux Mint:

```bash
sha256sum --check SHA256SUMS
sudo apt install ./sortmedia_1.2.0-1_all.deb
cd /path/to/your/photos
sortmedia
```

Use the menu to create `.sortmedia.toml`, choose your source and destination,
and keep the operation set to **preview**. Run the local job to review the plan:

```bash
sortmedia -r          # Preview using the local config
sortmedia -r --copy   # Copy after reviewing the preview
```

Linux, Python 3.10+ and ExifTool are required. Pillow enables visual duplicate
matching; Python 3.10 also needs Tomli. The DEB installs these dependencies.
Opening Motion Photo videos requires a graphical player and `xdg-open`.
For other distributions or a source checkout, see [installation](docs/INSTALLATION.md).

## Motion Photos in 1.2.0

Choose **7) Manage Motion Photo videos** to show an export plan, save separate
MP4s or open videos in your desktop player. Select one photo or a folder, with
recursive scanning and folder exclusions. Original photos are always preserved.

Folder reports distinguish ready videos, ordinary photos and problem files.
Exporting only ready videos requires explicit confirmation. You can choose a
temporary-storage folder and review old playback copies before cleaning them up.

Pixel 9 Pro XL HDR and Samsung Galaxy A34 5G samples are verified in CI alongside
generated format fixtures. This does not certify every model or firmware variant.
See the [Motion Photo manual](docs/MOTION_PHOTOS.md) for commands and supported scope.

## Documentation

The **[manual index](docs/README.md)** is the starting point for detailed help.

| Guide | What you will find |
| --- | --- |
| [Installation](docs/INSTALLATION.md) | DEB, source installs, requirements and package builds |
| [Using Sortmedia](docs/USAGE.md) | Interactive menu, CLI overrides, output and multiple jobs |
| [Configuration](docs/CONFIGURATION.md) | TOML, folder exclusions, filename dates and timezones |
| [Media handling](docs/MEDIA_HANDLING.md) | Companion groups, duplicate policies and metadata errors |
| [Library maintenance](docs/MAINTENANCE.md) | Live Photo cleanup, filename normalization and trash |
| [Motion Photos](docs/MOTION_PHOTOS.md) | Pixel/Samsung support, export, playback and temporary storage |
| [Safety and recovery](docs/SAFETY_AND_RECOVERY.md) | Preflight, verified transfers, history, undo and interruptions |
| [Automation and integrations](docs/AUTOMATION.md) | Cron jobs and Plex exclusions |

For command help, run `sortmedia --help` or `man sortmedia`.

## Safety and supported scope

Keep a backup of your media and `.sortmedia` history, and review a preview before
applying changes. Undo checks recorded contents and refuses uncertain or changed
files. Filesystem behavior and runtime failures still matter: read
[safety and recovery](docs/SAFETY_AND_RECOVERY.md) and
[verification evidence and limits](docs/RELEASE_READINESS.md) for storage guidance.

## Project

[Release notes](CHANGELOG.md) · [Development](docs/DEVELOPMENT.md) ·
[Contributing](CONTRIBUTING.md) · [Report an issue](https://github.com/mfuryto/sortmedia/issues) ·
[Security](SECURITY.md) · [MIT license](LICENSE)
