"""Cross-session HERMES_SESSION_ID leak via the shared bash snapshot.

Regression coverage for the bug where a single long-lived backend serves many
sessions through ONE ``_active_environments["default"]`` LocalEnvironment (the
messaging gateway, TUI, and desktop/web dashboard all collapse the terminal to
"default"). That environment persists a bash *session snapshot* file and
``source``s it before every command. ``export -p`` dumped the FIRST session's
``HERMES_SESSION_ID`` into the snapshot, so every LATER session ``source``d that
stale value and its ``echo $HERMES_SESSION_ID`` reported a FOREIGN session's id
— overriding the correct per-command Popen env injected by
``_inject_session_context_env``.

The fix strips the per-session bridged vars (HERMES_SESSION_* / UI /
CRON_AUTO_DELIVER_) from the snapshot at both dump sites in
``tools/environments/base.py``; they are re-injected fresh on every command.
"""

import os
import re
import sys

import pytest

from tools.environments.base import (
    _SNAPSHOT_EXCLUDED_ENV_REGEX,
    _export_dump_excluding_session_vars,
)


# ---------------------------------------------------------------------------
# Unit: the exclusion regex matches exactly the bridged vars, nothing else.
# ---------------------------------------------------------------------------

def test_regex_matches_bridged_session_vars():
    rx = re.compile(_SNAPSHOT_EXCLUDED_ENV_REGEX)
    # Every var the gateway bridges must be excluded.
    from gateway.session_context import _VAR_MAP

    for name in _VAR_MAP:
        line = f'declare -x {name}="whatever"'
        assert rx.search(line), f"{name} should be excluded from the snapshot"

    for name in ("HERMES_HOME", "HERMES_PROFILE", "HERMES_CONFIG", "HERMES_ENV"):
        line = f'declare -x {name}="whatever"'
        assert rx.search(line), f"{name} should be excluded from the snapshot"


def test_export_snippet_shape():
    snippet = _export_dump_excluding_session_vars('"$__hermes_snap_tmp"')
    assert "export -p" in snippet
    # Unset-by-name (not line-grep): multi-line declare values must not leave
    # continuation lines in the snapshot (issue #71296).
    assert "builtin unset" in snippet
    assert "builtin export -p" in snippet
    assert "${!HERMES_SESSION_*}" in snippet
    assert "${!HERMES_CRON_AUTO_DELIVER_*}" in snippet
    assert "HERMES_UI_SESSION_ID" in snippet
    for name in ("HERMES_HOME", "HERMES_PROFILE", "HERMES_CONFIG", "HERMES_ENV"):
        assert name in snippet
    assert "grep -vE" not in snippet
    assert '"$__hermes_snap_tmp"' in snippet
    # The redirection must be attached to a brace group wrapping the dump,
    # NOT to a pipeline segment: a redirect on a pipeline segment expands the
    # temp-path variable inside that segment's subshell (potentially
    # inconsistently with the parent that expands the follow-up ``mv``
    # operand), silently orphaning the dump and breaking snapshot env
    # persistence entirely.
    assert snippet.lstrip().startswith("{ ")
    assert "|| true; }" in snippet
    assert snippet.rstrip().endswith('> "$__hermes_snap_tmp"')


# ---------------------------------------------------------------------------
# Integration: real LocalEnvironment, two sessions, no cross-contamination.
# ---------------------------------------------------------------------------

@pytest.mark.skipif(sys.platform == "win32", reason="POSIX bash snapshot path")
def test_shared_snapshot_no_cross_session_leak(tmp_path):
    import threading

    from gateway.session_context import _VAR_MAP, _UNSET, set_session_vars
    from tools.environments.local import LocalEnvironment

    env = LocalEnvironment(cwd=str(tmp_path), timeout=30)
    env.init_session()
    try:
        def run_as(sid):
            out = {}

            def worker():
                for v in _VAR_MAP.values():
                    v.set(_UNSET)
                set_session_vars(session_key="k" + sid, session_id=sid, source="desktop")
                out["r"] = env.execute('echo "[$HERMES_SESSION_ID]"')

            t = threading.Thread(target=worker)
            t.start()
            t.join()
            return out["r"].get("output", "")

        out_a = run_as("SIDAAA")
        out_b = run_as("SIDBBB")

        assert "SIDAAA" in out_a, f"session A saw {out_a!r}"
        # The core assertion: B must see its OWN id, not A's leaked via snapshot.
        assert "SIDBBB" in out_b, f"session B saw {out_b!r}"
        assert "SIDAAA" not in out_b, f"session B leaked A's id: {out_b!r}"

        # And the snapshot file must not carry the session id at all.
        snap = env._snapshot_path
        if os.path.exists(snap):
            with open(snap) as f:
                assert "HERMES_SESSION_ID" not in f.read()
    finally:
        env.cleanup()


# ---------------------------------------------------------------------------
# Readonly session declarations survive the unset-based dump exclusion.
# ---------------------------------------------------------------------------
#
# ``_export_dump_excluding_session_vars`` strips the bridged session vars by
# ``builtin unset`` before ``export -p``. But ``unset`` cannot remove a
# *readonly* variable, so a command that runs ``readonly HERMES_SESSION_ID``
# leaves the value in ``export -p`` and it is persisted into the shared
# snapshot as ``declare -rx HERMES_SESSION_ID=…``. A later session that sources
# that snapshot then sees a FOREIGN session id — the exact leak the exclusion
# was meant to prevent. The Local preflight must therefore fail closed on ANY
# runtime-owned (session / cron / UI) declaration in the snapshot, not just the
# four profile-routing keys, and refresh it before the next command.


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX bash snapshot path")
def test_readonly_session_decl_in_snapshot_fails_closed_and_refreshes(tmp_path):
    from pathlib import Path

    from gateway.session_context import _UNSET, _VAR_MAP, set_session_vars
    from tools.environments.local import LocalEnvironment

    env = LocalEnvironment(cwd=str(tmp_path), timeout=30)
    try:
        snap = Path(env._snapshot_path)
        snap.write_text(
            snap.read_text() + '\ndeclare -rx HERMES_SESSION_ID="FOREIGN"\n'
        )
        for v in _VAR_MAP.values():
            v.set(_UNSET)
        set_session_vars(session_key="kB", session_id="SIDBBB", source="desktop")

        blocked = env.execute('echo "[$HERMES_SESSION_ID]"')
        assert blocked["returncode"] == 78
        assert "[HERMES_PROFILE_MISMATCH]" in blocked["output"]
        assert "HERMES_SESSION_ID" in blocked["output"]
        # The foreign id must never be sourced or echoed back.
        assert "FOREIGN" not in blocked["output"]
        assert "declare -rx HERMES_SESSION_ID" not in snap.read_text()

        retry = env.execute('echo "[$HERMES_SESSION_ID]"')
        assert retry["returncode"] == 0
        assert "SIDBBB" in retry["output"]
        assert "FOREIGN" not in retry["output"]
    finally:
        env.cleanup()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX bash snapshot path")
def test_readonly_session_var_does_not_leak_across_sessions(tmp_path):
    """End-to-end: a readonly session var in session A cannot leak into B."""
    import threading
    from pathlib import Path

    from gateway.session_context import _UNSET, _VAR_MAP, set_session_vars
    from tools.environments.local import LocalEnvironment

    env = LocalEnvironment(cwd=str(tmp_path), timeout=30)
    env.init_session()
    try:
        def run_as(sid, command):
            out = {}

            def worker():
                for v in _VAR_MAP.values():
                    v.set(_UNSET)
                set_session_vars(session_key="k" + sid, session_id=sid, source="desktop")
                out["r"] = env.execute(command)

            t = threading.Thread(target=worker)
            t.start()
            t.join()
            return out["r"]

        # Session A freezes its session id readonly; the dump cannot unset it.
        run_as("SIDAAA", "readonly HERMES_SESSION_ID; true")

        # Session B: first command may be blocked+refreshed; it must never see A.
        first = run_as("SIDBBB", 'echo "[$HERMES_SESSION_ID]"')
        assert "SIDAAA" not in first.get("output", "")
        second = run_as("SIDBBB", 'echo "[$HERMES_SESSION_ID]"')
        assert second["returncode"] == 0
        assert "SIDBBB" in second["output"]
        assert "SIDAAA" not in second["output"]

        snap = env._snapshot_path
        if os.path.exists(snap):
            with open(snap) as f:
                assert "HERMES_SESSION_ID" not in f.read()
    finally:
        env.cleanup()
