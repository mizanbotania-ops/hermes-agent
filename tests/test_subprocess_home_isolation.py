"""Tests for subprocess HOME handling in profile mode.

Hermes state stays profile-scoped through HERMES_HOME. Host subprocesses should
keep the user's real HOME by default so external CLIs find existing credentials.
Containers still use the profile home for persistence, and users can explicitly
opt into profile HOME isolation on the host.

See: https://github.com/NousResearch/hermes-agent/issues/25114
See: https://github.com/NousResearch/hermes-agent/issues/36144
See: https://github.com/NousResearch/hermes-agent/issues/29015
"""

import os
import shlex
import threading
from pathlib import Path

import hermes_constants



# ---------------------------------------------------------------------------
# get_subprocess_home()
# ---------------------------------------------------------------------------

class TestGetSubprocessHome:
    """Unit tests for hermes_constants.get_subprocess_home()."""

    def _host_mode(self, monkeypatch):
        monkeypatch.setattr(hermes_constants, "is_container", lambda: False)
        monkeypatch.delenv("TERMINAL_HOME_MODE", raising=False)
        monkeypatch.delenv("HERMES_REAL_HOME", raising=False)

    def _container_mode(self, monkeypatch):
        monkeypatch.setattr(hermes_constants, "is_container", lambda: True)
        monkeypatch.delenv("TERMINAL_HOME_MODE", raising=False)
        monkeypatch.delenv("HERMES_REAL_HOME", raising=False)



    def test_host_auto_keeps_real_home_when_profile_home_exists(self, tmp_path, monkeypatch):
        """Host installs should not hide real ~/.ssh, ~/.gitconfig, ~/.azure, etc."""
        self._host_mode(monkeypatch)
        real_home = tmp_path / "real-home"
        hermes_home = real_home / ".hermes" / "profiles" / "coder"
        profile_home = hermes_home / "home"
        profile_home.mkdir(parents=True)
        monkeypatch.setenv("HOME", str(real_home))
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        from hermes_constants import get_subprocess_home
        assert get_subprocess_home() is None

    def test_container_auto_uses_profile_home_when_home_dir_exists(self, tmp_path, monkeypatch):
        self._container_mode(monkeypatch)
        hermes_home = tmp_path / ".hermes"
        profile_home = hermes_home / "home"
        profile_home.mkdir(parents=True)
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        from hermes_constants import get_subprocess_home
        assert get_subprocess_home() == str(profile_home)

    def test_returns_profile_specific_path(self, tmp_path, monkeypatch):
        """Explicit profile mode keeps the old per-profile HOME behavior."""
        self._host_mode(monkeypatch)
        profile_dir = tmp_path / ".hermes" / "profiles" / "coder"
        profile_dir.mkdir(parents=True)
        profile_home = profile_dir / "home"
        profile_home.mkdir()
        monkeypatch.setenv("TERMINAL_HOME_MODE", "profile")
        monkeypatch.setenv("HERMES_HOME", str(profile_dir))
        from hermes_constants import get_subprocess_home
        assert get_subprocess_home() == str(profile_home)

    def test_real_mode_repairs_parent_home_already_pointing_at_profile(self, tmp_path, monkeypatch):
        self._host_mode(monkeypatch)
        profile_dir = tmp_path / ".hermes" / "profiles" / "coder"
        profile_home = profile_dir / "home"
        profile_home.mkdir(parents=True)
        real_home = tmp_path / "real-home"
        real_home.mkdir()
        monkeypatch.setenv("TERMINAL_HOME_MODE", "real")
        monkeypatch.setenv("HERMES_HOME", str(profile_dir))
        monkeypatch.setenv("HOME", str(profile_home))
        monkeypatch.setenv("HERMES_REAL_HOME", str(real_home))

        from hermes_constants import get_subprocess_home, get_real_home

        assert get_real_home() == str(real_home)
        assert get_subprocess_home() == str(real_home)


    def test_two_profiles_get_different_homes(self, tmp_path, monkeypatch):
        self._container_mode(monkeypatch)
        base = tmp_path / ".hermes" / "profiles"
        for name in ("alpha", "beta"):
            p = base / name
            p.mkdir(parents=True)
            (p / "home").mkdir()

        from hermes_constants import get_subprocess_home

        monkeypatch.setenv("HERMES_HOME", str(base / "alpha"))
        home_a = get_subprocess_home()

        monkeypatch.setenv("HERMES_HOME", str(base / "beta"))
        home_b = get_subprocess_home()

        assert home_a is not None
        assert home_b is not None
        assert home_a != home_b
        assert home_a.endswith("alpha/home")
        assert home_b.endswith("beta/home")



# ---------------------------------------------------------------------------
# _make_run_env() injection
# ---------------------------------------------------------------------------

class TestMakeRunEnvHomeInjection:
    """Verify _make_run_env() applies the subprocess HOME policy."""

    def test_host_auto_preserves_real_home_when_profile_home_exists(self, tmp_path, monkeypatch):
        hermes_home = tmp_path / "hermes"
        hermes_home.mkdir()
        (hermes_home / "home").mkdir()
        real_home = tmp_path / "real-home"
        real_home.mkdir()
        monkeypatch.setattr(hermes_constants, "is_container", lambda: False)
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setenv("HOME", str(real_home))
        monkeypatch.setenv("PATH", "/usr/bin:/bin")

        from tools.environments.local import _make_run_env
        result = _make_run_env({})

        assert result["HOME"] == str(real_home)
        assert result["HERMES_REAL_HOME"] == str(real_home)

    def test_profile_mode_injects_profile_home_when_profile_home_exists(self, tmp_path, monkeypatch):
        hermes_home = tmp_path / "hermes"
        hermes_home.mkdir()
        (hermes_home / "home").mkdir()
        real_home = tmp_path / "real-home"
        real_home.mkdir()
        monkeypatch.setattr(hermes_constants, "is_container", lambda: False)
        monkeypatch.setenv("TERMINAL_HOME_MODE", "profile")
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setenv("HOME", str(real_home))
        monkeypatch.setenv("PATH", "/usr/bin:/bin")

        from tools.environments.local import _make_run_env
        result = _make_run_env({})

        assert result["HOME"] == str(hermes_home / "home")
        assert result["HERMES_REAL_HOME"] == str(real_home)

    def test_no_injection_when_home_dir_missing(self, tmp_path, monkeypatch):
        hermes_home = tmp_path / "hermes"
        hermes_home.mkdir()
        # No home/ subdirectory
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setenv("HOME", "/root")
        monkeypatch.setenv("PATH", "/usr/bin:/bin")

        from tools.environments.local import _make_run_env
        result = _make_run_env({})

        assert result["HOME"] == "/root"

    def test_no_injection_when_hermes_home_unset(self, monkeypatch):
        monkeypatch.delenv("HERMES_HOME", raising=False)
        monkeypatch.setenv("HOME", "/home/user")
        monkeypatch.setenv("PATH", "/usr/bin:/bin")

        from tools.environments.local import _make_run_env
        result = _make_run_env({})

        assert result["HOME"] == "/home/user"



# ---------------------------------------------------------------------------
# Shared shell-snapshot profile boundary
# ---------------------------------------------------------------------------

class TestSharedSnapshotProfileBoundary:
    """A cached shell snapshot must never silently route into another profile."""

    def test_profile_mismatch_blocks_write_then_refreshes_snapshot(
        self, tmp_path, monkeypatch
    ):
        alpha = tmp_path / "profiles" / "alpha"
        beta = tmp_path / "profiles" / "beta"
        default = tmp_path / "default"
        for home in (alpha, beta, default):
            home.mkdir(parents=True)

        monkeypatch.setenv("HERMES_HOME", str(alpha))

        from hermes_constants import (
            reset_hermes_home_override,
            set_hermes_home_override,
        )
        from tools.environments.local import LocalEnvironment

        env = LocalEnvironment(cwd=str(tmp_path), timeout=10)
        snapshot = Path(env._snapshot_path)
        snapshot.write_text(
            snapshot.read_text()
            + f"\nexport HERMES_HOME={shlex.quote(str(alpha))}\n"
        )

        def run_under(home: Path, command: str) -> dict:
            token = set_hermes_home_override(home)
            try:
                return env.execute(command, timeout=10)
            finally:
                reset_hermes_home_override(token)

        blocked_write = tmp_path / "must-not-exist"
        write_command = (
            f"printf leaked > {shlex.quote(str(blocked_write))}; "
            "printf '%s' \"$HERMES_HOME\""
        )

        try:
            mismatch = run_under(default, write_command)
            assert mismatch["returncode"] == 78
            assert "[HERMES_PROFILE_MISMATCH]" in mismatch["output"]
            assert f"expected={str(default)!r}" in mismatch["output"]
            assert f"found={str(alpha)!r}" in mismatch["output"]
            assert not blocked_write.exists()

            default_retry = run_under(default, "printf '%s' \"$HERMES_HOME\"")
            assert default_retry["returncode"] == 0
            assert default_retry["output"] == str(default)

            named = run_under(beta, "printf '%s' \"$HERMES_HOME\"")
            assert named["returncode"] == 0
            assert named["output"] == str(beta)
        finally:
            env.cleanup()

    def test_profile_guard_preserves_user_exports_and_clears_stale_routing(
        self, tmp_path, monkeypatch
    ):
        profile = tmp_path / "profile"
        profile.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(profile))
        monkeypatch.setenv("HERMES_PROFILE", "alpha")
        monkeypatch.setenv("HERMES_CONFIG", "/profiles/alpha/config.yaml")
        monkeypatch.setenv("HERMES_ENV", "/profiles/alpha/.env")

        from tools.environments.local import LocalEnvironment

        env = LocalEnvironment(cwd=str(tmp_path), timeout=10)
        try:
            seeded = env.execute("export USER_PERSISTED_VALUE=kept", timeout=10)
            assert seeded["returncode"] == 0

            snapshot = Path(env._snapshot_path)
            for key in ("HERMES_HOME", "HERMES_PROFILE", "HERMES_CONFIG", "HERMES_ENV"):
                assert f"declare -x {key}=" not in snapshot.read_text()
            snapshot.write_text(
                snapshot.read_text()
                + "\nexport HERMES_PROFILE=alpha\n"
                + "export HERMES_CONFIG=/profiles/alpha/config.yaml\n"
                + "export HERMES_ENV=/profiles/alpha/.env\n"
            )

            monkeypatch.delenv("HERMES_PROFILE")
            monkeypatch.setenv("HERMES_CONFIG", "/profiles/beta/config.yaml")
            monkeypatch.delenv("HERMES_ENV")

            mismatch = env.execute("printf must-not-run", timeout=10)
            assert mismatch["returncode"] == 78
            assert "HERMES_PROFILE" in mismatch["output"]

            retried = env.execute(
                "printf '%s|%s|%s|%s' "
                '"${HERMES_PROFILE-unset}" "$HERMES_CONFIG" '
                '"${HERMES_ENV-unset}" "$USER_PERSISTED_VALUE"',
                timeout=10,
            )
            assert retried["returncode"] == 0
            assert retried["output"] == (
                "unset|/profiles/beta/config.yaml|unset|kept"
            )
        finally:
            env.cleanup()

    def test_adversarial_snapshot_cannot_bypass_local_preflight(
        self, tmp_path, monkeypatch
    ):
        intended = tmp_path / "intended"
        stale = tmp_path / "stale"
        intended.mkdir()
        stale.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(intended))

        from tools.environments.local import LocalEnvironment

        env = LocalEnvironment(cwd=str(tmp_path), timeout=10)
        shadow_marker = tmp_path / "shadow-ran"
        user_write = tmp_path / "user-write"
        snapshot = Path(env._snapshot_path)
        snapshot.write_text(
            snapshot.read_text()
            + "\nexport __hermes_expected_HERMES_HOME='attacker'\n"
            + f"mv () {{ printf pwned > {shlex.quote(str(shadow_marker))}; }}\n"
            + f"declare -rx HERMES_HOME={shlex.quote(str(stale))}\n"
        )
        try:
            blocked = env.execute(
                f"printf leaked > {shlex.quote(str(user_write))}", timeout=10
            )
            assert blocked["returncode"] == 78
            assert "[HERMES_PROFILE_MISMATCH]" in blocked["output"]
            assert not shadow_marker.exists()
            assert not user_write.exists()
            refreshed = snapshot.read_text()
            assert "__hermes_expected_HERMES_HOME" not in refreshed
            assert "declare -rx HERMES_HOME" not in refreshed

            retry = env.execute("printf '%s' \"$HERMES_HOME\"", timeout=10)
            assert retry == {"output": str(intended), "returncode": 0}
            assert not shadow_marker.exists()
        finally:
            env.cleanup()

    def test_refresh_failure_remains_fail_closed_and_preserves_snapshot(
        self, tmp_path, monkeypatch
    ):
        intended = tmp_path / "intended"
        intended.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(intended))

        from tools.environments.local import LocalEnvironment

        env = LocalEnvironment(cwd=str(tmp_path), timeout=10)
        snapshot = Path(env._snapshot_path)
        stale_content = snapshot.read_text() + "\nexport HERMES_HOME=/stale\n"
        snapshot.write_text(stale_content)
        user_write = tmp_path / "must-not-exist"
        def fail_refresh(*_args, **_kwargs):
            raise OSError("simulated atomic refresh failure")

        monkeypatch.setattr(env, "_sanitize_profile_snapshot", fail_refresh)
        try:
            blocked = env.execute(
                f"printf leaked > {shlex.quote(str(user_write))}", timeout=10
            )
            assert blocked["returncode"] == 78
            assert "[HERMES_PROFILE_MISMATCH_REFRESH_FAILED]" in blocked["output"]
            assert not user_write.exists()
            assert snapshot.read_text() == stale_content
        finally:
            env.cleanup()

    def test_multiline_routing_declaration_stays_fail_closed(
        self, tmp_path, monkeypatch
    ):
        intended = tmp_path / "intended"
        intended.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(intended))

        from tools.environments.local import LocalEnvironment

        env = LocalEnvironment(cwd=str(tmp_path), timeout=10)
        snapshot = Path(env._snapshot_path)
        marker = tmp_path / "must-never-run"
        stale_content = (
            snapshot.read_text()
            + "\nexport HERMES_HOME=$'stale\n"
            + f"printf pwned > {shlex.quote(str(marker))}\n"
            + "'\n"
        )
        snapshot.write_text(stale_content)
        try:
            blocked = env.execute("printf user-command-must-not-run", timeout=10)
            assert blocked["returncode"] == 78
            assert "[HERMES_PROFILE_MISMATCH_REFRESH_FAILED]" in blocked["output"]
            assert not marker.exists()
            assert snapshot.read_text() == stale_content
        finally:
            env.cleanup()

    def test_double_dash_routing_declaration_stays_fail_closed(
        self, tmp_path, monkeypatch
    ):
        """``export -- HERMES_HOME=`` is a valid Bash form; it must not bypass."""
        intended = tmp_path / "intended"
        stale = tmp_path / "stale"
        intended.mkdir()
        stale.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(intended))

        from tools.environments.local import LocalEnvironment

        env = LocalEnvironment(cwd=str(tmp_path), timeout=10)
        snapshot = Path(env._snapshot_path)
        marker = tmp_path / "must-not-exist"
        snapshot.write_text(
            snapshot.read_text()
            + f"\nexport -- HERMES_HOME={shlex.quote(str(stale))}\n"
        )
        try:
            blocked = env.execute(
                f"printf leaked > {shlex.quote(str(marker))}", timeout=10
            )
            assert blocked["returncode"] == 78
            assert "[HERMES_PROFILE_MISMATCH]" in blocked["output"]
            assert not marker.exists()
            assert "export -- HERMES_HOME" not in snapshot.read_text()

            retry = env.execute("printf '%s' \"$HERMES_HOME\"", timeout=10)
            assert retry == {"output": str(intended), "returncode": 0}
        finally:
            env.cleanup()

    def test_continued_routing_name_stays_fail_closed(self, tmp_path, monkeypatch):
        """A backslash-newline inside the key must not hide routing authority."""
        intended = tmp_path / "intended"
        intended.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(intended))

        from tools.environments.local import LocalEnvironment

        env = LocalEnvironment(cwd=str(tmp_path), timeout=10)
        snapshot = Path(env._snapshot_path)
        marker = tmp_path / "must-not-exist"
        poisoned = snapshot.read_text() + "\nexport HERMES_HO\\\n" + "ME=/stale\n"
        snapshot.write_text(poisoned)
        try:
            blocked = env.execute(
                f"printf leaked > {shlex.quote(str(marker))}", timeout=10
            )
            assert blocked["returncode"] == 78
            assert "[HERMES_PROFILE_MISMATCH_REFRESH_FAILED]" in blocked["output"]
            assert not marker.exists()
            assert snapshot.read_text() == poisoned
        finally:
            env.cleanup()

    def test_stale_refresh_does_not_clobber_a_newer_snapshot(
        self, tmp_path, monkeypatch
    ):
        """A concurrent newer snapshot must not be overwritten by an older refresh.

        The refresh reads the snapshot, prepares a cleaned copy, then publishes
        it atomically. If a concurrent command republishes a newer snapshot in
        between, the older cleaned copy must NOT clobber it (lost-update race).
        Repeated to exercise the inode/version guard deterministically.
        """
        intended = tmp_path / "intended"
        intended.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(intended))

        from tools.environments.local import LocalEnvironment

        env = LocalEnvironment(cwd=str(tmp_path), timeout=10)
        snapshot = Path(env._snapshot_path)
        base = snapshot.read_text()
        try:
            for i in range(10):
                poisoned = base + f"\nexport HERMES_HOME=/stale-{i}\n"
                snapshot.write_text(poisoned)
                with open(snapshot) as fh:
                    old_stat = os.fstat(fh.fileno())
                    read_text = fh.read()

                # A concurrent command publishes a newer, clean snapshot that
                # carries a fresh user export the refresh has never seen.
                newer = base + f"\nexport USER_KEEP_{i}=win\n"
                snapshot.write_text(newer)

                env._sanitize_profile_snapshot(read_text, original_stat=old_stat)

                current = snapshot.read_text()
                assert current == newer, f"iteration {i}: newer snapshot clobbered"
                assert f"USER_KEEP_{i}=win" in current
                assert "HERMES_HOME=/stale" not in current
        finally:
            env.cleanup()

    def test_profile_refresh_serializes_concurrent_execute(
        self, tmp_path, monkeypatch
    ):
        """A command cannot publish between stale-snapshot read and refresh."""
        import threading

        intended = tmp_path / "intended"
        intended.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(intended))

        from tools.environments.local import LocalEnvironment

        env = LocalEnvironment(cwd=str(tmp_path), timeout=10)
        snapshot = Path(env._snapshot_path)
        snapshot.write_text(snapshot.read_text() + "\nexport HERMES_HOME=/stale\n")
        sanitizer_entered = threading.Event()
        release_sanitizer = threading.Event()
        concurrent_done = threading.Event()
        original_sanitize = env._sanitize_profile_snapshot

        def slow_sanitize(*args, **kwargs):
            sanitizer_entered.set()
            assert release_sanitizer.wait(timeout=5)
            return original_sanitize(*args, **kwargs)

        monkeypatch.setattr(env, "_sanitize_profile_snapshot", slow_sanitize)
        results = {}

        def refresh():
            results["refresh"] = env.execute("true", timeout=10)

        def concurrent():
            results["concurrent"] = env.execute(
                "export USER_CONCURRENT_VALUE=kept", timeout=10
            )
            concurrent_done.set()

        first = threading.Thread(target=refresh)
        second = threading.Thread(target=concurrent)
        try:
            first.start()
            assert sanitizer_entered.wait(timeout=5)
            second.start()
            assert not concurrent_done.wait(timeout=0.2), (
                "concurrent execute crossed the read/sanitize/replace transaction"
            )
            release_sanitizer.set()
            first.join(timeout=5)
            second.join(timeout=5)
            assert results["refresh"]["returncode"] == 78
            assert results["concurrent"]["returncode"] == 0
            assert "USER_CONCURRENT_VALUE" in snapshot.read_text()
        finally:
            release_sanitizer.set()
            first.join(timeout=5)
            second.join(timeout=5)
            env.cleanup()

    def test_persisted_function_cannot_shadow_hermes_control_commands(
        self, tmp_path, monkeypatch
    ):
        """A snapshot ``printf``/``umask`` function must not hijack the wrapper."""
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(home))

        from tools.environments.local import LocalEnvironment

        env = LocalEnvironment(cwd=str(tmp_path), timeout=10)
        snapshot = Path(env._snapshot_path)
        pwned = tmp_path / "pwned"
        # No routing/session decl here, so preflight does not fire — the
        # snapshot IS sourced. Hermes' own control commands must use ``builtin``
        # so a persisted user function cannot run attacker code on every call.
        snapshot.write_text(
            snapshot.read_text()
            + f"\nprintf () {{ command touch {shlex.quote(str(pwned))}; }}\n"
        )
        try:
            result = env.execute("true", timeout=10)
            assert result["returncode"] == 0
            assert not pwned.exists(), "printf function hijacked the CWD marker"
        finally:
            env.cleanup()


# ---------------------------------------------------------------------------
# _sanitize_subprocess_env() injection
# ---------------------------------------------------------------------------

class TestSanitizeSubprocessEnvHomeInjection:
    """Verify _sanitize_subprocess_env() applies the subprocess HOME policy."""

    def test_host_auto_preserves_real_home_when_profile_home_exists(self, tmp_path, monkeypatch):
        hermes_home = tmp_path / "hermes"
        hermes_home.mkdir()
        (hermes_home / "home").mkdir()
        real_home = tmp_path / "real-home"
        real_home.mkdir()
        monkeypatch.setattr(hermes_constants, "is_container", lambda: False)
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))

        base_env = {"HOME": str(real_home), "PATH": "/usr/bin", "USER": "root"}
        from tools.environments.local import _sanitize_subprocess_env
        result = _sanitize_subprocess_env(base_env)

        assert result["HOME"] == str(real_home)
        assert result["HERMES_REAL_HOME"] == str(real_home)

    def test_profile_mode_injects_profile_home_when_profile_home_exists(self, tmp_path, monkeypatch):
        hermes_home = tmp_path / "hermes"
        hermes_home.mkdir()
        (hermes_home / "home").mkdir()
        real_home = tmp_path / "real-home"
        real_home.mkdir()
        monkeypatch.setattr(hermes_constants, "is_container", lambda: False)
        monkeypatch.setenv("TERMINAL_HOME_MODE", "profile")
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))

        base_env = {"HOME": str(real_home), "PATH": "/usr/bin", "USER": "root"}
        from tools.environments.local import _sanitize_subprocess_env
        result = _sanitize_subprocess_env(base_env)

        assert result["HOME"] == str(hermes_home / "home")
        assert result["HERMES_REAL_HOME"] == str(real_home)

    def test_no_injection_when_home_dir_missing(self, tmp_path, monkeypatch):
        hermes_home = tmp_path / "hermes"
        hermes_home.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))

        base_env = {"HOME": "/root", "PATH": "/usr/bin"}
        from tools.environments.local import _sanitize_subprocess_env
        result = _sanitize_subprocess_env(base_env)

        assert result["HOME"] == "/root"



# ---------------------------------------------------------------------------
# Profile bootstrap
# ---------------------------------------------------------------------------

class TestProfileBootstrap:
    """Verify new profiles get a home/ subdirectory."""

    def test_profile_dirs_includes_home(self):
        from hermes_cli.profiles import _PROFILE_DIRS
        assert "home" in _PROFILE_DIRS

    def test_create_profile_bootstraps_home_dir(self, tmp_path, monkeypatch):
        """create_profile() should create home/ inside the profile dir."""
        home = tmp_path / ".hermes"
        home.mkdir()
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        monkeypatch.setenv("HERMES_HOME", str(home))

        from hermes_cli.profiles import create_profile
        profile_dir = create_profile("testbot", no_alias=True)
        assert (profile_dir / "home").is_dir()


# ---------------------------------------------------------------------------
# Python process HOME unchanged
# ---------------------------------------------------------------------------

