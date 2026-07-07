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

### 2. Make sure secrets are not tracked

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

