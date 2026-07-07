# AlphaForge Documentation Pack

This pack contains the cleaned-up, AlphaForge-branded content for the main project docs.

---

# README.md

# AlphaForge

DeepSeek-first WorldQuant alpha research and mining framework with consultant biometric login, shared authenticated sessions, GUI workflow, operator/data discovery, template generation, simulation tooling, and Ollama fallback.

## Overview

AlphaForge is my WorldQuant alpha research framework.

It is built for alpha idea generation, template validation, mining, and simulation around the WorldQuant Brain platform.

The project is designed to help me:

* authenticate to WorldQuant Brain accounts, including consultant accounts that require Persona / biometric verification
* fetch and cache operators, data fields, and dataset metadata
* generate new alpha templates with DeepSeek as the primary route
* fall back to Ollama when DeepSeek is unavailable
* fall back again to algorithmic template generation when no LLM is available
* run simulations, monitor results, and manage backtest storage
* use a GUI to manage the workflow end-to-end

## What this project does

AlphaForge is built around a practical alpha-research workflow:

1. Authenticate to WorldQuant Brain
2. Load operators and data fields
3. Generate alpha expressions or template ideas
4. Validate and deduplicate candidate expressions
5. Submit simulations to WorldQuant Brain
6. Track results and store backtests locally
7. Improve generation quality over time using feedback, caching, and evolution utilities

The project is focused on alpha research and template generation, not on blindly submitting huge volumes of garbage. The goal is to improve template quality, validation, and iteration speed.

## Key features

* **Consultant biometric authentication**

  * Supports accounts that trigger Persona / face verification
  * Reuses a single authenticated session instead of logging in repeatedly
  * Uses the working browser-verification flow when required

* **DeepSeek-first generation**

  * DeepSeek API is the primary LLM route
  * Ollama is used as fallback
  * Algorithmic generation is the final fallback
  * Legacy unreachable DeepSeek code has been cleaned up

* **Session reuse architecture**

  * One login
  * One authenticated `requests.Session`
  * The same session is reused across the GUI, generator, and simulator

* **Alpha generation pipeline**

  * Template generation from prompts
  * Duplicate detection and avoidance
  * Region-aware theme requirements
  * Operator and field guidance
  * Retry and repair behavior

* **WorldQuant data discovery**

  * Operator fetch support
  * Data field fetch support
  * Dataset caching for multiple regions and universes
  * Local caches for faster startup and reuse

* **Simulation and mining**

  * Simulation submission and monitoring
  * Backtest storage
  * Continuous mining tools
  * Correlation and duplicate tracking utilities

* **GUI workflow**

  * Guided step-by-step interface
  * Data field loading
  * Operator loading
  * Configuration
  * Generation
  * Simulation
  * Mining

* **Local fallback support**

  * Ollama remains available if DeepSeek cannot be used
  * Final algorithmic fallback keeps the system alive even if both LLMs are unavailable

## What I built / improved

This version includes major improvements compared with the earlier architecture:

* Added consultant biometric / Persona support for WorldQuant Brain accounts
* Fixed repeated authentication by reusing the same session
* Connected the GUI to the authenticated session flow
* Added DeepSeek API wiring through the GUI and template generation stack
* Cleaned up redundant authentication calls
* Preserved Ollama as a fallback rather than removing it entirely
* Kept algorithmic fallback so the system still works without an API key
* Added and used local operator / field caches for speed
* Improved the alpha generation workflow around duplicate detection and template repair

## Architecture

```text
User
  ↓
GUI
  ↓
CredentialManager
  ↓
Authenticated requests.Session
  ↓
EnhancedTemplateGeneratorV3
  ↓
TemplateGenerator
  ↓
LLM Router
    ├─ DeepSeek API (primary)
    ├─ Ollama (fallback)
    └─ Algorithmic template generation (final fallback)
  ↓
Simulator / Backtest / Storage
```

## Repository structure

```text
core/                Main generation, auth, validation, simulation logic
core/mining/         Continuous mining and mining helpers
core/config/         Configuration management
storage/             Backtest storage, clustering, retrospection
data_fetcher/        Operators / data field fetching and search
ollama/              Ollama integration and local LLM support
evolution/           Optimization and alpha quality utilities
self_evolution/      Code generation and evaluation utilities
gui/                 GUI application and workflow panels
constants/           Cached operator and data-field metadata
tests/               Integration and behavior tests
spec/                Design and technical documentation
```

## Requirements

* Python 3.10+
* WorldQuant Brain credentials
* DeepSeek API key for primary LLM usage
* Ollama installed locally if you want fallback generation
* A valid network connection for WorldQuant Brain API calls

## Quick start

### 1. Clone the repository

```bash
git clone git@github.com:RiteshGmoger/AlphaForge.git
cd AlphaForge
```

### 2. Create and activate the environment

```bash
conda env create -f environment.yml
conda activate wqminer
```

### 3. Configure credentials

Create a `credential.txt` file with your WorldQuant Brain login:

```json
["your_email@example.com", "your_password"]
```

### 4. Configure DeepSeek (recommended)

Set your API key in the conda environment:

```bash
conda activate wqminer
conda env config vars set DEEPSEEK_API_KEY=your_api_key_here
conda deactivate
conda activate wqminer
```

Verify it is available:

```bash
echo $DEEPSEEK_API_KEY
```

### 5. Run the GUI

```bash
cd generation_two
python3 gui/run_gui.py
```

## Ollama fallback setup

If you do not want to use DeepSeek or want a local fallback:

```bash
ollama serve
ollama pull qwen2.5-coder:1.5b
```

The application will use Ollama when DeepSeek is unavailable or when the DeepSeek route fails.

## Authentication behavior

AlphaForge supports both normal and consultant-style WorldQuant accounts.

### Normal account

If the account does not require Persona verification, login completes automatically.

### Consultant account

If WorldQuant requests biometric verification:

1. The program prints the exact Persona verification URL
2. Open that URL in your browser
3. Complete the verification
4. Return to the terminal
5. Press Enter
6. The session resumes automatically

The project reuses the same authenticated session across the app instead of logging in repeatedly.

## LLM routing priority

The generation order is:

1. **DeepSeek API**
2. **Ollama**
3. **Algorithmic fallback**

This means the system stays usable even if one provider fails.

## Data sources and caches

The project includes local caches for data fields and operators so startup and template generation can be faster.

Cached resources include:

* operator metadata
* region-specific data field caches
* dataset discovery output

## Troubleshooting

### DeepSeek is not being used

Check:

```bash
echo $DEEPSEEK_API_KEY
```

If empty, the app will skip DeepSeek and move to Ollama or fallback.

### Ollama is not running

Check:

```bash
ollama list
ollama ps
```

If needed, start it with:

```bash
ollama serve
```

### Authentication keeps repeating

That should not happen anymore. If it does, it usually means a code path is creating a fresh session instead of reusing the authenticated session.

### GUI does not start

Run:

```bash
python3 gui/run_gui.py
```

and inspect the terminal output for the first traceback.

## Development history

This project was significantly expanded and refactored over time. The current version includes major contributions in:

* consultant authentication
* session sharing
* DeepSeek integration
* GUI wiring
* fallback routing
* mining workflow improvements
* cache-based data loading
* template validation and duplicate detection

## Contributing

If you add new functionality, keep the following in mind:

* preserve the shared session architecture
* keep DeepSeek as the primary LLM route unless you intentionally change the routing policy
* keep Ollama as a fallback unless you intentionally remove it
* avoid duplicating authentication logic
* add tests for new behavior

## License

Keep the license and attribution notices required by the code you distribute.

Your own additions and refactors should be documented clearly in the changelog or README.

## Final word

AlphaForge is a research framework for alpha template generation, validation, simulation, and mining. The goal is to keep the system practical, extensible, and understandable while improving template quality and workflow speed.

---

# BUILD.md

# AlphaForge Build Guide

This document explains how to run and package AlphaForge.

## What AlphaForge is

AlphaForge is a DeepSeek-first WorldQuant alpha research and mining framework with:

* consultant biometric / Persona authentication
* shared authenticated sessions
* DeepSeek as the primary LLM route
* Ollama as fallback
* algorithmic fallback when no LLM is available
* GUI workflow for generation and mining
* local caching for operators and data fields

## Prerequisites

### All platforms

* Python 3.10+
* pip
* setuptools
* wheel
* WorldQuant Brain credentials
* Optional: DeepSeek API key
* Optional: Ollama for local fallback

### If you want DeepSeek

Set your API key before running the app:

```bash
conda activate wqminer
conda env config vars set DEEPSEEK_API_KEY=your_api_key_here
conda deactivate
conda activate wqminer
```

### If you want Ollama fallback

Install Ollama and pull the model:

```bash
ollama serve
ollama pull qwen2.5-coder:1.5b
```

## Running the app

### GUI mode

```bash
cd generation_two
python3 gui/run_gui.py
```

### Consultant login flow

If WorldQuant asks for Persona / biometric verification:

1. Open the verification link printed in the terminal.
2. Complete the verification in the browser.
3. Return to the terminal.
4. Press Enter.
5. The app continues automatically.

## Build notes

AlphaForge can still be packaged, but the build should only include what the project actually uses.

### Recommended project files to keep

* `core/`
* `gui/`
* `ollama/`
* `data_fetcher/`
* `evolution/`
* `self_evolution/`
* `storage/`
* `constants/`
* `tests/`
* `README.md`
* `requirements.txt`
* `setup.py`
* `pyproject.toml`

### Files to keep out of Git and releases

* `credential.txt`
* `credential.txt.backup`
* `*.bak`
* `*.pre_session_reuse.bak`
* `__pycache__/`
* `*.pyc`
* `*.db`
* `project_tree.txt`

## Packaging

If you later create release artifacts, use your build script from the repository root.

Example:

```bash
python build.py
```

or use platform-specific options if your build script supports them.

## Development workflow

### 1. Check the repo state

```bash
git status
```

### 2. Make sure secrets are not committed

```bash
python verify_secrets.py
```

### 3. Run the app

```bash
python3 gui/run_gui.py
```

### 4. Test DeepSeek routing

Confirm that:

* DeepSeek is used first
* Ollama is fallback
* algorithmic fallback still works

### 5. Commit changes

```bash
git add .
git commit -m "Update AlphaForge build and release guide"
```

## Release checklist

Before publishing:

* confirm `credential.txt` is ignored
* confirm database files are ignored
* confirm backup files are ignored
* confirm `__pycache__/` is ignored
* confirm README matches AlphaForge branding
* confirm DeepSeek routing works
* confirm Ollama fallback still works
* confirm consultant login still works

## Notes

* Do not commit credentials.
* Do not ship local databases.
* Do not include backup files in releases.
* Keep the build guide aligned with the current DeepSeek-first architecture.

## Final word

This project is no longer just a generic WorldQuant miner. It is AlphaForge: a DeepSeek-first alpha research framework with consultant authentication, shared sessions, fallback LLM routing, and a GUI workflow.

---

# DOCUMENTATION.md

# AlphaForge Technical Documentation

## Overview

AlphaForge is a DeepSeek-first WorldQuant alpha research and mining framework built for template generation, validation, simulation, and continuous mining.

It includes:

* consultant biometric / Persona authentication
* shared authenticated sessions
* DeepSeek as primary LLM
* Ollama as fallback
* algorithmic fallback when no LLM is available
* GUI-based workflow control
* local operator and data-field discovery
* duplicate detection and template repair
* simulation and backtest storage

## System architecture

```text
User
  ↓
GUI
  ↓
CredentialManager
  ↓
Authenticated requests.Session
  ↓
EnhancedTemplateGeneratorV3
  ↓
TemplateGenerator
  ↓
LLM Router
    ├─ DeepSeek API (primary)
    ├─ Ollama (fallback)
    └─ Algorithmic template generation (final fallback)
  ↓
Simulator / Backtest / Storage
```

## Core components

### CredentialManager

Handles loading and validating WorldQuant Brain credentials.

Responsibilities:

* load credentials from file or memory
* validate login
* support Persona / biometric verification when required
* store and reuse the authenticated session

### TemplateGenerator

Generates candidate alpha templates.

Responsibilities:

* route generation through DeepSeek first
* fall back to Ollama when needed
* fall back to algorithmic generation when no LLM is available
* collect operators, data fields, and successful patterns
* detect and avoid duplicates

### EnhancedTemplateGeneratorV3

Acts as the orchestrator for the modular system.

Responsibilities:

* connect credential handling to generation and simulation
* reuse authenticated sessions
* initialize backtest storage
* initialize mining and evolution components
* keep GUI and core logic connected

### SimulatorTester

Submits templates for simulation and monitors progress.

Responsibilities:

* manage concurrent execution
* submit simulations
* poll for results
* handle retries
* preserve session reuse

### MiningCoordinator

Coordinates continuous alpha mining.

Responsibilities:

* search strategies
* duplicate detection
* correlation tracking
* slot-based concurrency
* daily simulation limits

### TemplateValidator

Validates and repairs templates.

Responsibilities:

* syntax and structure checks
* AST-based validation
* prompt-based repair suggestions
* error learning
* knowledge integration

### ExpressionCompiler

Converts expressions into a validated FASTEXPR pipeline.

Stages:

1. Lexical analysis
2. Parsing
3. Semantic analysis
4. IR generation
5. Code generation
6. Optional optimization

## Authentication flow

### Standard account

1. Load credentials
2. Authenticate to WorldQuant Brain
3. Reuse the session
4. Continue to generation and mining

### Consultant account

1. Load credentials
2. Authenticate to WorldQuant Brain
3. If Persona verification is required, print the verification URL
4. Complete verification in browser
5. Return to terminal and press Enter
6. Reuse the session
7. Continue to generation and mining

## LLM routing order

1. DeepSeek API
2. Ollama
3. Algorithmic fallback

This order keeps the system practical:

* best quality first
* local fallback second
* guaranteed survival last

## Data discovery

AlphaForge uses local caches and fetchers to load:

* operators
* data fields
* dataset metadata
* region themes

This helps reduce startup time and improves template generation quality.

## Mining workflow

1. Generate template
2. Validate template
3. Deduplicate
4. Submit simulation
5. Store results
6. Feed useful outputs back into generation and evolution

## Configuration

Configuration can come from:

* code defaults
* environment variables
* credential files
* GUI settings

## Security rules

* Never commit `credential.txt`
* Never commit backup files
* Never commit local databases
* Never hardcode API keys
* Never hardcode passwords

## Troubleshooting

### DeepSeek does not run

Check whether `DEEPSEEK_API_KEY` is set.

### Ollama does not run

Check whether the service is running and the model is available.

### Authentication repeats

That means a session is not being reused somewhere.

### GUI fails to launch

Inspect terminal logs and traceback output.

## Development notes

This project was heavily improved over time. Current improvements include:

* consultant auth
* session reuse
* DeepSeek routing
* fallback routing
* GUI wiring
* mining improvements
* cache-based data loading
* duplicate detection

---

# RELEASE_CHECKLIST.md

# AlphaForge Release Checklist

## Pre-release security check

### Credentials and secrets

* [ ] Verify `.gitignore` includes all credential files:

  * `credential.txt`
  * `credentials.txt`
  * `credential.json`
  * `credentials.json`
  * `*.pem`
  * `*.key`
  * `.env`
  * `*.db`
  * `*.tables_created`
* [ ] Check for hardcoded credentials in code
* [ ] Verify no credentials are in version control history
* [ ] Ensure `credential.example.txt` exists as a template if needed

### Code quality

* [ ] All tests pass
* [ ] No syntax errors
* [ ] Code follows style guidelines
* [ ] Documentation is up to date

### Dependencies

* [ ] `requirements.txt` is up to date
* [ ] All dependencies are pinned to specific versions
* [ ] No development dependencies in production build

### Build configuration

* [ ] `setup.py` is configured correctly
* [ ] `pyproject.toml` is configured correctly
* [ ] `build.py` works on target platforms
* [ ] Build scripts do not include credentials

## Building releases

### Windows (EXE)

```bash
cd generation_two
python build.py --exe
```

### Linux (DEB)

```bash
cd generation_two
python build.py --deb
```

### macOS (DMG)

```bash
cd generation_two
python build.py --dmg
```

## Post-build verification

* [ ] Test executable on a clean system
* [ ] Verify GUI launches correctly
* [ ] Verify authentication works
* [ ] Verify no credentials are bundled
* [ ] Test template generation and simulation
* [ ] Verify DeepSeek route works when configured
* [ ] Verify Ollama fallback works when DeepSeek is unavailable

## Release notes

Create `RELEASE_NOTES.md` with:

* version number
* new features
* bug fixes
* breaking changes
* installation instructions
* known issues

## GitHub release

1. Create git tag: `git tag -a v1.0.0 -m "Release v1.0.0"`
2. Push tag: `git push origin v1.0.0`
3. Create GitHub release
4. Upload build artifacts
5. Include release notes
6. Mark as latest release

---

# PRE_RELEASE_SUMMARY.md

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

Exclude from git:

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
6. Commit cleanly
7. Push only the intended files

## Release process

1. Update version files
2. Update release notes
3. Create a git tag
4. Build artifacts
5. Create GitHub release
6. Push the tag

---

# CONSOLIDATION_SUMMARY.md

# AlphaForge Migration Summary

## Completed work

* consultant biometric / Persona authentication added
* session reuse fixed
* DeepSeek wiring added
* Ollama fallback preserved
* GUI connected to the orchestrator
* operator and field caches are in place
* duplicate detection and template repair are part of the workflow
* old redundant auth flow was cleaned up

## Current architecture

* DeepSeek first
* Ollama fallback
* algorithmic fallback last
* one shared authenticated session
* GUI orchestration
* local caching for speed

## Remaining work

* DeepSeek API key setup
* final routing test
* cleanup of old legacy docs if desired
* final commit and push

## Notes

This repository is now positioned as AlphaForge: a DeepSeek-first WorldQuant alpha research framework with biometric login support, GUI workflow, and fallback generation.

---

# .gitignore notes

Make sure `.gitignore` contains at least:

```gitignore
__pycache__/
*.py[cod]
.venv/
venv/
env/
ENV/
.vscode/
.idea/
.DS_Store
Thumbs.db
*.log
credential.txt
credential.txt.backup
.env
.env.*
*.bak
*.backup
*.orig
*.old
*.pre_session_reuse.bak
*.db
*.sqlite
*.sqlite3
*.tables_created
project_tree.txt
.pytest_cache/
.mypy_cache/
.ruff_cache/
.ipynb_checkpoints/
build/
dist/
*.egg-info/
```

## Final pending items

* set `DEEPSEEK_API_KEY`
* confirm `*.tables_created` is ignored
* keep `credential.txt` out of git
* make the first clean commit

