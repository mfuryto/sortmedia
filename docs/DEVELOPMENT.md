# Development and verification

[Documentation index](README.md) · [Project overview](../README.md)

Work from a repository checkout. User-facing text and documentation are written in English.

## Local setup

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## Contribution process

Read [Contributing](../CONTRIBUTING.md) before starting a user-visible change.
The maintainer uses `staging` and `main`; follow their branch instructions.

## Verification and publishing

- [Release verification and recovery limits](RELEASE_READINESS.md)
- [Real-device Motion Photo fixtures and provenance](MOTION_DEVICE_VERIFICATION.md)
- [Publication checklist](RELEASE_CHECKLIST.md)
- [Release notes](../CHANGELOG.md)

CI package builds validate candidates. A new release requires explicit publication
authorization and green CI for the exact main commit.
