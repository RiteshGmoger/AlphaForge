"""Load project-local provider settings without requiring python-dotenv."""

from __future__ import annotations

import os
from pathlib import Path


def load_project_env() -> None:
    """Load simple KEY=VALUE entries from the repository's ignored ``.env``."""
    root = Path(__file__).resolve().parents[1]
    env_path = Path(os.getenv("ALPHAFORGE_ENV_FILE", root / ".env"))
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return

    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        if not name or not name.replace("_", "a").isalnum() or name[0].isdigit():
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        os.environ.setdefault(name, value)

