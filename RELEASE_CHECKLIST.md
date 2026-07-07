# AlphaForge Release Checklist

## Pre-release security check

### Credentials & secrets
- [ ] Verify `.gitignore` includes all credential files:
  - `credential.txt`
  - `credential.txt.backup`
  - `credentials.txt`
  - `credential.json`
  - `credentials.json`
  - `.env`
  - `*.pem`
  - `*.key`
  - `*.db`
  - `*.sqlite`
  - `*.sqlite3`
  - `*.tables_created`
  - `*.bak`
  - `*.backup`
  - `*.orig`
  - `*.old`
  - `*.pre_session_reuse.bak`
- [ ] Check for hardcoded credentials in code:
  - `password=`
  - `api_key=`
  - `token=`
- [ ] Verify no credentials are in version control history
- [ ] Ensure `credential.example.txt` exists if you want a template for users

### Code quality
- [ ] All tests pass
- [ ] No syntax errors
- [ ] Code follows style guidelines
- [ ] Documentation is up to date

### Dependencies
- [ ] `requirements.txt` is up to date
- [ ] All dependencies are pinned to specific versions
- [ ] No development dependencies in production build
- [ ] DeepSeek / Ollama routing is documented correctly

### Build configuration
- [ ] `setup.py` is configured correctly
- [ ] `pyproject.toml` is configured correctly
- [ ] `build.py` works on target platforms
- [ ] Build scripts do not include credentials
- [ ] Build outputs use AlphaForge branding where applicable

## Building releases

### Windows (EXE)
```bash
python build.py --exe
```

###Linux (DEB)
```bash
python build.py --deb
```

###macOS (DMG)
```bash
python build.py --dmg
```

###Post-build verification
```text
- Test executable on a clean system
- Verify GUI launches correctly
- Verify authentication works
- Verify no credentials are bundled
- Test core functionality:
template generation
simulation
mining
duplicate detection
- Verify DeepSeek works when configured
- Verify Ollama fallback works when DeepSeek is unavailable
Release notes
```

##Create RELEASE_NOTES.md with:
```text
Version number
New features
Bug fixes
Breaking changes
Installation instructions
Known issues
GitHub release
Create git tag: git tag -a v1.0.0 -m "Release v1.0.0"
Push tag: git push origin v1.0.0
Create GitHub release
Upload build artifacts
Include release notes
Mark as latest release
```
