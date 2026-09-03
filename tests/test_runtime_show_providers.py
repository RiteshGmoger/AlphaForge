"""`--show-providers` as the command a human actually runs before a run exists.

Its own help says "print each configured link … and exit", and argparse required `--research`
and `--author` anyway — so the only way to check whether a credential file resolved was to
invent a hypothesis and an author for a command that runs nothing. That is a check people skip,
and the failure it would have caught is the expensive one: four gateways declared, one live, no
evidence that the other three were never contacted.

Separate module rather than rows in `tests/test_runtime_surfaces.py` because the B8 gate's
`test_tree` step permits *added* files under `tests/` and fails a modification to anything that
is not one of B8's own modules. Its docstring in `scripts/b8_review_gate.py` says why: B8 must
not have been made to pass by editing tests elsewhere. Adding a file keeps that guarantee
intact and keeps this session's own work honest about where it lives.

Offline: `_show_providers` builds the chain for endpoint resolution only and asks it nothing.
"""

from __future__ import annotations

import io
from contextlib import redirect_stderr, redirect_stdout

from core.runtime import __main__ as cli

#: A key value that must not reach stdout. Any resemblance to a real key is the point.
SECRET = "sk-live-show-providers-must-not-print-this"

#: Two accounts on one gateway, one model: the case that used to collapse into a single link.
TWO_ACCOUNTS_ENV = (
    "ALPHAFORGE_CHAIN=justworker\n"
    "JUSTWORKER_BASE_URL=https://api.example.invalid/v1\n"
    "JUSTWORKER_MODELS=claude-opus-5-thinking\n"
    f"JUSTWORKER_API_KEY={SECRET}-one\n"
    f"JUSTWORKER_API_KEY_2={SECRET}-two\n"
)


def _run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(argv)
    return code, out.getvalue(), err.getvalue()


def _envfile(tmp_path, body: str):
    path = tmp_path / "creds.env"
    path.write_text(body, encoding="utf-8")
    return path


class TestReachableWithoutAHypothesis:
    def test_a_credential_file_can_be_checked_on_its_own(self, tmp_path):
        code, printed, _ = _run(
            ["--show-providers", "--credentials", str(_envfile(tmp_path, TWO_ACCOUNTS_ENV))]
        )
        assert code == 0
        assert "2 configured link(s)" in printed

    def test_it_still_prints_no_key_and_no_url(self, tmp_path):
        _, printed, _ = _run(
            ["--show-providers", "--credentials", str(_envfile(tmp_path, TWO_ACCOUNTS_ENV))]
        )
        assert SECRET not in printed
        assert "https://" not in printed and "api.example.invalid" not in printed

    def test_the_two_accounts_are_visibly_two_links(self, tmp_path):
        """The operator's own proof that a second key is a second link and not a duplicate: the
        same gateway and model twice, with a different fingerprint on each."""
        _, printed, _ = _run(
            ["--show-providers", "--credentials", str(_envfile(tmp_path, TWO_ACCOUNTS_ENV))]
        )
        fingerprints = [
            line.rsplit("fingerprint=", 1)[1].strip()
            for line in printed.splitlines()
            if "fingerprint=" in line
        ]
        assert len(fingerprints) == 2
        assert len(set(fingerprints)) == 2
        assert printed.count("justworker/claude-opus-5-thinking") == 2

    def test_an_unconfigured_chain_is_still_an_answer(self):
        code, printed, _ = _run(["--show-providers"])
        assert code == cli.REFUSED_EXIT
        assert "no model chain resolved" in printed


class TestARunStillNeedsBoth:
    """Relaxing argparse must not make a run possible without a named human author: the freeze
    that a run performs is I4's, and an unattributed preregistration is the thing it forbids."""

    def test_neither_flag_is_a_refusal_that_names_both(self):
        code, _, refusal = _run([])
        assert code == cli.USAGE_EXIT
        assert "--research" in refusal and "--author" in refusal

    def test_a_hypothesis_without_an_author_is_refused(self):
        code, _, refusal = _run(["--research", "an idea"])
        assert code == cli.USAGE_EXIT
        assert "--author" in refusal

    def test_an_author_without_a_hypothesis_is_refused(self):
        code, _, refusal = _run(["--author", "Ritesh G. Moger"])
        assert code == cli.USAGE_EXIT
        assert "--research" in refusal

    def test_the_refusal_points_at_the_flag_that_needs_neither(self):
        _, _, refusal = _run([])
        assert "--show-providers" in refusal

    def test_a_blank_hypothesis_is_still_the_intake_refusal(self):
        """Absent and blank are different failures. Blank reaches intake, which refuses it by
        name, and that message must not be replaced by the usage one."""
        code, _, refusal = _run(["--research", "   ", "--author", "A Human", "--expression", "x"])
        assert code == cli.USAGE_EXIT
        assert "hypothesis" in refusal


