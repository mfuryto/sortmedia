# Real-device Motion Photo verification (since 1.2.0)

[Documentation index](README.md) · [Project overview](../README.md)

Generated JPEG/MP4 fixtures remain separate from device samples. Public files
in [NightMean/MotionPhotoSamples](https://github.com/NightMean/MotionPhotoSamples)
are explicitly supplied for analysis by the upstream README. No general media
redistribution license was found. Sortmedia does not vendor the images/videos,
include them in packages, or upload them in CI artifacts. CI explicitly downloads
only the two pinned samples for analysis and uploads a JSON verification report.

The [fixture manifest](../tests/fixtures/motion-devices.json) records the source
revision, upstream paths, models, byte sizes and whole-file/video SHA-256 values:

| Device | Observed layout | Regression covered |
| --- | --- | --- |
| Pixel 9 Pro XL | JPEG + HDR GainMap + video | Google container auxiliary items and exact video bytes |
| Samsung Galaxy A34 5G | JPEG + Google metadata + native SEF mpv2 | Native video payload vs Google field containing 80 trailer bytes |

Device names are supported by upstream labels and embedded camera metadata.
We did not capture these files on physical devices ourselves and cannot certify
all firmware variants. The manifest does not include GPS, faces, thumbnails or
private metadata dumps. The files are processed as bytes, not displayed.

To reproduce in a repository checkout with Python and ExifTool:

```sh
PYTHONPATH=src python3 scripts/verify-motion-devices.py \
  --download --directory /path/to/analysis-fixtures \
  --report motion-device-verification.json
```

`--download` is explicit; ordinary unit tests do not use the network. To verify
previously downloaded files, omit `--download`. Downloads must match pinned sizes
and SHA-256 values; different existing files are never replaced. No media is
uploaded by the verifier. Review upstream's current terms before redistributing
samples outside this analysis workflow. Private device files should not be
committed to this public repository.

The verifier checks recognized metadata/model, preview with no saved exports,
exact exported video size/SHA-256, verified batch publication, undo and unchanged
originals. Both ExifTool 12.40 and 13.44 passed locally. Debian CI runs its
installed ExifTool against the same pinned files. The script's report records
the actual ExifTool version; inspect that report instead of assuming coverage.

Use `TMPDIR` to place the verifier's disposable test library on a suitable volume.
The application menu separately offers a scratch-folder choice, and CLI export
accepts `--temp-directory`. Neither changes the original media files.

These results cover two specific public device files, alongside generated
format/failure regressions. They do not certify every Pixel/Samsung model,
HEIC variant, gallery export, playable codec or desktop player association.
Version 1.2.0 includes these improvements; release assets remain separate from
the analysis-only source samples.
