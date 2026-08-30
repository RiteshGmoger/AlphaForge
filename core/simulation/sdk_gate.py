"""Is the BrainLabs SDK here? (§5.8, §10.4)

Pure except for one `importlib.util.find_spec` call, which reads the import path and nothing
else — no module is executed, so a broken SDK cannot take the process down while being
detected.

Three rules shape everything in this module.

**Absence is normal, not an error.** The SDK exists only inside BRAIN Labs
(`B7.md:352`, MEASURED). It is absent on a developer machine and absent in CI, which is the
only environment the suite ever runs in, so every function here returns a *verdict* and none
of them raises. A gate that raised on absence would make "the SDK is not installed" and "the
SDK is broken" the same event, and only one of those is worth waking somebody for.

**The import is lazy.** Nothing at module import time touches the SDK — not even a `try:
import`. §5.8 says so, and the reason is that an import-time probe runs during
`core.simulation`'s own import, so an SDK whose top-level code hangs or calls out would hang
or call out before any of B7's refusals exist to stop it.

**Availability is two facts, not one.** The SDK being importable is necessary and not
sufficient: local screening also has to be *switched on*. They are separate because they
fail for opposite reasons — a missing SDK is an environment we cannot change, a disabled
setting is a decision somebody made — and collapsing them into one boolean loses which one
it was, which is exactly what the operator needs to know.

What this module deliberately does not do: it never installs anything, never sets an
environment variable, and never reads a credential (§19 rule 3 and rule 10 — the local path
receives no credential either). The check is `find_spec`, and `find_spec` looks at names.
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass
from typing import Any, Callable, Mapping

#: The module the SDK ships as. A tuple because the platform's own docs name the package and
#: the import differently in places (`labs.md`), and a probe that only tried one spelling
#: would report a present SDK as absent. Order is preference order.
SDK_MODULES: tuple[str, ...] = ("brain", "wqb", "brainlabs")

#: The submodule that carries `generate_alpha_matrix` (`labs.md:3586`). Probed separately
#: because a top-level package that imports without it is an SDK we cannot screen with, and
#: reporting that as available would produce a `LOCAL_SCREEN` job that fails at the call.
SDK_ENTRY_ATTRIBUTES: tuple[str, ...] = ("generate_alpha_matrix", "simulate")

#: Reason codes. `SDK_ABSENT` is the ordinary case and is not a fault.
SDK_ABSENT = "LOCAL_SDK_ABSENT"
SDK_DISABLED = "LOCAL_SCREENING_DISABLED"
SDK_PRESENT = "LOCAL_SDK_PRESENT"
SDK_PROBE_FAILED = "LOCAL_SDK_PROBE_FAILED"

#: The settings key. Read through a mapping the caller supplies rather than from the
#: environment, so this module has no ambient state to mock and §19 rule 3's "reads no
#: environment variable" is true by construction rather than by inspection.
SETTINGS_KEY = "local_screening_enabled"


@dataclass(frozen=True)
class SdkVerdict:
    """What the probe found, in a form an event payload can carry verbatim.

    ``available`` is the only field a caller should branch on. ``reason_code`` is what the
    operator reads, and the two are separate because there are three ways to be unavailable
    and a single boolean would flatten them into "no".
    """

    available: bool
    reason_code: str
    module: str | None = None
    detail: str = ""

    @property
    def absent(self) -> bool:
        """The SDK is not installed — the expected state outside BRAIN Labs."""
        return self.reason_code == SDK_ABSENT

    @property
    def disabled(self) -> bool:
        """The SDK is here and somebody turned local screening off."""
        return self.reason_code == SDK_DISABLED

    def as_event(self) -> dict[str, Any]:
        """A `LOCAL_SDK_UNAVAILABLE` payload (§10). No paths: a module *name* is safe to log,
        a filesystem location tells a reader about the host (S-13)."""
        payload: dict[str, Any] = {"reason_code": self.reason_code}
        if self.module:
            payload["module"] = self.module
        if self.detail:
            payload["detail"] = self.detail
        return payload


def sdk_present(*, finder: Callable[[str], Any] | None = None) -> SdkVerdict:
    """Is an SDK module importable? One `find_spec` per candidate name, no execution.

    ``finder`` is injectable so a test can assert both branches without installing anything;
    it defaults to the real `importlib.util.find_spec`. The exception arm exists because
    `find_spec` genuinely raises for a name whose *parent* package is broken, and a probe
    that propagated that would turn a third-party defect into B7 failing to start.
    """
    probe = finder or importlib.util.find_spec
    for name in SDK_MODULES:
        try:
            spec = probe(name)
        except Exception as failure:  # noqa: BLE001 - a broken parent package is not our bug
            return SdkVerdict(
                available=False,
                reason_code=SDK_PROBE_FAILED,
                module=name,
                detail=type(failure).__name__,
            )
        if spec is not None:
            return SdkVerdict(available=True, reason_code=SDK_PRESENT, module=name)
    return SdkVerdict(available=False, reason_code=SDK_ABSENT)


def local_screening_available(
    settings: Mapping[str, Any] | None = None,
    *,
    finder: Callable[[str], Any] | None = None,
) -> bool:
    """`brainlabs_available() + settings check` (`B7.md:389`). Never raises.

    The settings check runs **second**, so a machine without the SDK reports `SDK_ABSENT`
    rather than `LOCAL_SCREENING_DISABLED` — the honest reason, and the one that does not
    send somebody looking for a config flag that would not have helped.

    A `settings` mapping without the key reads as **enabled**: the SDK's presence is already
    the hard gate, and an unset flag in an environment that has the SDK is BRAIN Labs
    itself, where screening is the point.
    """
    return verdict(settings, finder=finder).available


def verdict(
    settings: Mapping[str, Any] | None = None,
    *,
    finder: Callable[[str], Any] | None = None,
) -> SdkVerdict:
    """:func:`local_screening_available` with its reasoning attached.

    Exposed because `LOCAL_SDK_UNAVAILABLE` carries a `reason_code` (§10) and a caller that
    only had the boolean would have to invent one.
    """
    found = sdk_present(finder=finder)
    if not found.available:
        return found
    if settings is not None and not _enabled(settings):
        return SdkVerdict(available=False, reason_code=SDK_DISABLED, module=found.module)
    return found


def _enabled(settings: Mapping[str, Any]) -> bool:
    """The flag, read permissively but not credulously.

    Strings are compared against an explicit false list rather than passed to `bool`, because
    `bool("false")` is `True` and a settings file that said `local_screening_enabled: "false"`
    would otherwise enable it.
    """
    raw = settings.get(SETTINGS_KEY, True)
    if isinstance(raw, str):
        return raw.strip().lower() not in ("", "0", "false", "no", "off")
    return bool(raw)


def sdk_version(*, loader: Callable[[str], Any] | None = None) -> str | None:
    """The SDK's `__version__`, or `None` when there is nothing to ask.

    This is the one function that *imports* the SDK, and it is separate from the probe for
    that reason: `sim_local_screen.sdk_version` records which build produced a screen, so it
    is only ever called on a path that is about to run one anyway. A caller that merely wants
    to know whether screening is possible must use :func:`local_screening_available` and pay
    no import cost.
    """
    found = sdk_present()
    if not found.available or not found.module:
        return None
    importer = loader or _import
    try:
        module = importer(found.module)
    except Exception:  # noqa: BLE001 - an SDK that cannot import has no version to report
        return None
    raw = getattr(module, "__version__", None)
    return None if raw is None else str(raw)


def _import(name: str) -> Any:
    import importlib

    return importlib.import_module(name)


def describe(
    settings: Mapping[str, Any] | None = None,
    *,
    finder: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """The gate's state for an operator dump or a startup log line."""
    found = verdict(settings, finder=finder)
    return {
        "available": found.available,
        "reason_code": found.reason_code,
        "module": found.module,
        "candidates": list(SDK_MODULES),
        "settings_key": SETTINGS_KEY,
    }
