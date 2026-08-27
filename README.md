# AlphaForge

DeepSeek-first WorldQuant alpha research and mining framework with consultant biometric login, shared authenticated sessions, GUI workflow, operator/data discovery, template generation, simulation tooling, and Ollama fallback.

## Overview

AlphaForge is my WorldQuant alpha research framework.

It was built into a DeepSeek-first system for alpha idea generation, template validation, mining, and simulation around the WorldQuant Brain platform.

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
6. Persist one canonical Trial Record and run eligible post-Trial research
7. Review the complete evidence lifecycle in the Research Workbench
8. Improve generation quality over time using feedback, caching, and evolution utilities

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
  * Unified Trial Research Workbench with one-click analysis, retry, and timeline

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
Simulator → ResearchPipeline → Trial Record
  ↓
Post-Trial ResearchOrchestrator
  ├─ existing Critic / Defender evidence
  ├─ eligible Leakage / Crowding / Portfolio / Health
  ├─ conditional Skeptic / Judge / Retirement assessment
  └─ Cost readback / Alerts / Digest availability
  ↓
Dashboard 7.1 Research Workbench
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
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install -e '.[dev]'
```

### 3. Configure credentials

Create a `credential.txt` file with your WorldQuant Brain login (keep it local and owner-readable):

```json
["your_email@example.com", "your_password"]
```

### 4. Configure DeepSeek (recommended)

Set your API key in the current shell (or your preferred secret manager):

```bash
export DEEPSEEK_API_KEY=your_api_key_here
```

Verify it is available:

```bash
echo $DEEPSEEK_API_KEY
```

### 5. Run the GUI

```bash
python3 gui/run_gui.py
```

To inspect the complete fixture-backed AlphaForge UI without loading credentials
or making WorldQuant requests:

```bash
python3 gui/run_gui.py --fixture
```

Fixture mode is read-only and visibly marked `MOCK DATA — NOT CONNECTED TO CONTROL PLANE`.

The first real run is interactive: authenticate, complete Persona verification if requested, generate an expression in Step 4, select it in Step 5, and submit/monitor it. After final simulation persistence, AlphaForge automatically invokes the shared post-Trial orchestrator. The Dashboard tab shows the Trial lifecycle, persisted evidence, blockers, retryable failures, and timeline. `Refresh` is read-only; `ANALYZE TRIAL` executes only missing eligible stages, while `RETRY FAILED` resumes failed work.

A successful simulation remains a pending Trial Record until a real human/policy decision marks it kept or submitted. Therefore Skeptic and Judge normally wait after the first simulation. Crowding and Portfolio wait for comparison history, retirement waits for sufficient health and marginal-value evidence, and retirement application remains human-controlled. Explainer, Region/Universe Advisor, Research Git, calibration, irreversible WorldQuant submission, live Sleep Mode, and self-modification remain deliberately on-demand or blocked by their existing contracts.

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

The project now reuses the same authenticated session across the app instead of logging in repeatedly.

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

## Safety boundaries

Sleep Mode is dry-run only and rejects live/unattended execution. Self-evolution proposals stop at the governance gate until a human explicitly approves the exact diff. The repository does not call WorldQuant or modify source files from these features automatically.

## Notes on development history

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


AlphaForge is a research framework for alpha template generation, validation, simulation, and mining. The goal is to keep the system practical, extensible, and understandable while improving template quality and workflow speed.
