"""Environment detection for the BRAIN Labs-only Python SDK."""


def brainlabs_available() -> bool:
    """Return whether the BRAIN Labs SDK is importable; never raise."""
    try:
        import brain  # noqa: F401
    except Exception:
        return False
    return True
