# Installation

[Documentation index](README.md) · [Project overview](../README.md)

Install Sortmedia on Linux, run from a checkout, or build a distribution package.

## Requirements

- Python 3.10 or newer
- ExifTool available as `exiftool`

Python 3.10 systems also need Tomli. The Debian package installs the official
`python3-tomli` dependency automatically.

Pillow enables visual duplicate detection. The DEB installs Python dependencies
and ExifTool automatically and recommends `xdg-utils` for opening videos in a
graphical desktop player. FFmpeg is used by integration tests, not required for
normal sorting or Motion Photo export.

## Install the published DEB

Download the DEB and `SHA256SUMS` from the
[1.2.0 release](https://github.com/mfuryto/sortmedia/releases/tag/v1.2.0), then run:

```bash
sha256sum --check SHA256SUMS
sudo apt install ./sortmedia_1.2.0-1_all.deb
sortmedia --version
```

## Install from a checkout

```bash
sudo ./install.sh
sortmedia -h
man sortmedia
```

The command is available to every user, but normal Linux permissions still
apply to config, source, and destination directories.

## Build distribution packages

Build all package formats supported by the current host:

```bash
./scripts/build-packages.sh
```

Available package targets:

- Debian, Ubuntu, and Linux Mint: `.deb`
- Fedora, RHEL, Rocky Linux, AlmaLinux, and openSUSE: `.rpm`
- Arch Linux and Manjaro: `PKGBUILD`
- Alpine Linux: `APKBUILD`
- Other Linux distributions: generic `.tar.gz`

GitHub Actions builds and validates DEB, RPM, Arch, and Alpine packages in
their native environments on every push and pull request.

Install the Debian package:

```bash
sudo apt install ./dist/sortmedia_1.2.0-1_all.deb
```

The generic archive installs under `/usr/local` when extracted at the root:

```bash
sudo tar -xzf dist/sortmedia-1.2.0-linux-any.tar.gz -C /
```
