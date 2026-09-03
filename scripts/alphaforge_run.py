#!/usr/bin/env python3
"""Start one research run from a shell, from any directory.

Two reasons this exists next to `python3 -m core.runtime`, which does the same thing:

`-m` requires the working directory to be `generation_two/`, because the package is imported as
`core.runtime` and there is no installed distribution — `pyproject.toml` lists the packages but
nothing in this repository is `pip install`ed. This script puts the two directories the repository
needs on `sys.path` and then hands over.

Both parents are needed, and that is a repository condition rather than a preference:
`core/governance/calibration_seed.py` imports `from core.compliance.untrusted_text import ...`
absolutely, while `gui/main_window.py` uses `from ..core...` relatively. So `core` must be
importable as a top-level package *and* `generation_two` must be importable as one. Neither import
style is wrong on its own; together they mean both paths.

Nothing else is here. The argument parsing, the run and the exit code all belong to
`core.runtime.__main__`, so this file cannot drift from the command it wraps.
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve()
PACKAGE_ROOT = HERE.parents[1]
WORKSPACE_ROOT = HERE.parents[2]

for candidate in (PACKAGE_ROOT, WORKSPACE_ROOT):
    text = str(candidate)
    if text not in sys.path:
        sys.path.insert(0, text)

from core.runtime.__main__ import main  # noqa: E402 - after the path is set, by necessity

if __name__ == "__main__":
    raise SystemExit(main())
