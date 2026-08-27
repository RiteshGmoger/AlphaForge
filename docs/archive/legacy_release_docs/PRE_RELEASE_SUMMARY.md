# AlphaForge Pre-Release Summary

## Security verification complete

### Credentials protection

* `.gitignore` excludes credential files
* `credential.txt` is not meant to be tracked
* backup files are excluded
* database files are excluded
* build artifacts are excluded

### Code security

* no hardcoded credentials should be present
* all credentials should come from files or user input
* API keys must come from environment variables
* no secrets should be printed in logs

### Build artifacts

Exclude from Git:

* `dist/`
* `build/`
* `*.exe`
* `*.deb`
* `*.dmg`
* `*.zip`
* `*.tar.gz`

## Build configuration

### Important files

* `setup.py`
* `pyproject.toml`
* `build.py`
* `BUILD.md`
* `RELEASE_CHECKLIST.md`
* `verify_secrets.py`

## Pre-push checklist

1. Run `git status`
2. Confirm secrets are not tracked
3. Run `python verify_secrets.py`
4. Run the GUI
5. Verify DeepSeek and Ollama paths
6. Commit only the intended files
7. Push only after the repository is clean

## Release process

1. Update version files
2. Update release notes
3. Create a git tag
4. Build artifacts
5. Create GitHub release
6. Push the tag

## Notes

* Do not commit credentials
* Do not ship local databases
* Do not include backup files in releases
* Keep the build and release docs aligned with the current AlphaForge branding

## Final note

AlphaForge is ready for release preparation once the DeepSeek API key is set, the final routing test passes, and the repository is clean.

