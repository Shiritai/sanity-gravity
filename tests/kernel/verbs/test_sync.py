"""Config sync into a running container, ``verbs/sync.py``.

Every subprocess outcome is scripted through the shared ``fake_proc``
fixture, which fakes the whole ``core.proc`` boundary; a command no test
scripted is an error, not a silent rc=0.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from unittest.mock import patch

import pytest

from sanity_gravity.verbs import sync as sync_mod


class TestConfigSync:
    """Tests for sync_config function.

    ``sync_config`` speaks both proc intents it needs: try_run for the
    user-poll / mkdir / chown calls, run_shell for the tar pipe.
    ``fake_proc`` records both in one ordered list, so ordering and
    content assertions read the same way for either intent. The
    filesystem side (exists / makedirs / copy2) is still simulated with
    mocks: it is not the subprocess boundary.
    """

    #: A container name that genuinely needs shell quoting. A plain name
    #: like "test-container" is returned UNCHANGED by shlex.quote, so it
    #: cannot tell a quoted rendering apart from an unquoted one -- which
    #: is precisely why the old assertion here accepted both spellings
    #: and could never fail.
    UNSAFE_CONTAINER = "proj; rm -rf /"
    QUOTED_CONTAINER = "'proj; rm -rf /'"

    @pytest.fixture
    def mock_env(self, fake_proc):
        """Filesystem mocks + the docker answers sync_config expects."""
        # The poll answers a uid; mkdir/chown succeed quietly. mkdir runs
        # with capture=False, so it is scripted with an rc only.
        fake_proc.script("id -u", stdout="1000")
        fake_proc.script("mkdir -p")
        fake_proc.script("chown -R")
        fake_proc.script("tar -cf -")  # the run_shell pipe

        with patch("os.path.exists") as mock_exists, \
             patch("os.makedirs") as mock_makedirs, \
             patch("shutil.copy2") as mock_copy, \
             patch("builtins.print"):
            yield mock_exists, mock_makedirs, mock_copy, fake_proc

    def test_sync_config_non_interactive(self, mock_env):
        mock_exists, _, _, fake_proc = mock_env

        mock_exists.side_effect = lambda p: p != "config"

        with patch("sys.stdin.isatty", return_value=False):
            sync_mod.sync_config("test-proj", "test-container", "user")

            fake_proc.assert_never_ran("docker cp")

    def test_sync_config_interactive_copy(self, mock_env):
        mock_exists, mock_makedirs, mock_copy, _ = mock_env

        def exists_side_effect(path):
            if path == "config":
                return False
            if "GEMINI.md" in path:
                return True
            if "settings.json" in path:
                return True
            return False
        mock_exists.side_effect = exists_side_effect

        with patch("sys.stdin.isatty", return_value=True), \
             patch("builtins.input", return_value="a"):

            sync_mod.sync_config("test-proj", "test-container", "user")

            assert mock_copy.call_count >= 2

    def test_sync_config_interactive_flow(self, mock_env):
        mock_exists, mock_makedirs, mock_copy, fake_proc = mock_env
        fs_state = {"config": False}

        def exists_mock(path):
            if path == "config":
                return fs_state["config"]
            if ".gemini" in path:
                return True
            return False

        def makedirs_mock(path, exist_ok=True):
            if path == "config":
                fs_state["config"] = True

        mock_exists.side_effect = exists_mock
        mock_makedirs.side_effect = makedirs_mock

        with patch("sys.stdin.isatty", return_value=True), \
             patch("builtins.input", return_value="a"):

            sync_mod.sync_config("test-proj", self.UNSAFE_CONTAINER, "user")

            assert mock_copy.call_count >= 2

            assert fake_proc.ran("tar -cf -")
            # The container name is interpolated into a genuine shell
            # command, so it must arrive shlex.quote()d. Pinned as the
            # exact quoted literal: accepting the bare spelling as well
            # would accept a command injection.
            pipe = fake_proc.assert_ran("tar -cf -").text
            assert f"docker exec -i {self.QUOTED_CONTAINER} tar -xf -" in pipe
            assert f"docker exec -i {self.UNSAFE_CONTAINER} tar" not in pipe

    def test_config_dir_is_shell_quoted_in_the_tar_pipe(self, mock_env):
        """The other interpolated value in the same pipe. Same reasoning:
        a path with a space or a ';' must not be re-parsed by the shell."""
        mock_exists, _, _, fake_proc = mock_env
        unsafe_dir = "/tmp/my configs; touch pwned"

        mock_exists.side_effect = lambda p: p == unsafe_dir
        sync_mod.sync_config(
            "p", "c", "user", config_source=unsafe_dir,
        )

        pipe = fake_proc.assert_ran("tar -cf -").text
        assert "tar -cf - -C '/tmp/my configs; touch pwned'" in pipe

    def test_excludes_keep_runtime_state_out_and_config_in(self, tmp_path):
        """Real tar over a copy of a host's whole ~/.gemini, with the
        flags the pipe uses: the browser profile and the IDE's agy stay
        behind, while config, agent data and other bin dirs (a plugin's,
        agy's own helpers) still travel. Patterns are matched by tar,
        not by Python, so only running tar can show what they catch."""
        src = tmp_path / "gemini"
        for rel in (
            "GEMINI.md",
            "antigravity-browser-profile/SingletonLock",
            "antigravity-browser-profile-bak/SingletonLock",
            "bin/agy",
            "bin/agy.version.json",
            "antigravity/brain/note.md",
            "antigravity/bin/webm_encoder",
            "config/plugins/p/bin/tool",
        ):
            (src / rel).parent.mkdir(parents=True, exist_ok=True)
            (src / rel).write_text("x")
        archive = tmp_path / "sync.tar"
        subprocess.run(
            ["tar", "-cf", str(archive), "-C", str(src),
             *sync_mod.SYNC_EXCLUDES, "."],
            check=True,
        )
        listing = subprocess.run(
            ["tar", "-tf", str(archive)],
            check=True, capture_output=True, text=True,
        ).stdout
        members = {m.removeprefix("./") for m in listing.split()}

        assert not any(m.startswith("antigravity-browser-profile")
                       for m in members)
        assert "bin/agy" not in members
        assert "bin/agy.version.json" not in members
        for kept in ("GEMINI.md", "antigravity/brain/note.md",
                     "antigravity/bin/webm_encoder",
                     "config/plugins/p/bin/tool"):
            assert kept in members

    def test_sync_config_safe_simulation(self, mock_env):
        """Test sync_config with a custom source directory (simulation)."""
        mock_exists, _, _, fake_proc = mock_env
        with tempfile.TemporaryDirectory() as temp_config_dir:
            gemini_path = os.path.join(temp_config_dir, "GEMINI.md")
            with open(gemini_path, "w") as f:
                f.write("# Safe Simulation Test")
            mock_exists.side_effect = lambda p: p == temp_config_dir

            sync_mod.sync_config(
                "safe-proj", "safe-container", "user",
                config_source=temp_config_dir,
            )

            import shlex as _shlex
            expected_tar_part = (
                f"tar -cf - -C {_shlex.quote(temp_config_dir)}"
            )

            tar_commands = fake_proc.calls_matching("tar -cf -")

            assert len(tar_commands) > 0, "No tar sync command found"
            assert any(expected_tar_part in c.text for c in tar_commands)

            assert fake_proc.ran("mkdir -p /home/user/.gemini")
            assert fake_proc.ran("chown -R user:user /home/user/.gemini")

    def test_user_poll_requires_a_uid_not_just_rc_zero(self, mock_env,
                                                       monkeypatch):
        """``docker exec ... id -u`` answering rc=0 with EMPTY stdout is
        not proof the user exists.

        Guards ``if res.ok and res.stdout.isdigit()``. Keying on the rc
        alone would declare the user ready on the first poll, so the
        30s timeout warning -- the only signal the sync is about to land
        in a container without that user -- would never be emitted.
        """
        mock_exists, _, _, fake_proc = mock_env
        # The poll sleeps a second per attempt; the property under test
        # is the predicate, not the wall clock.
        monkeypatch.setattr(sync_mod.time, "sleep", lambda _s: None)
        fake_proc.script("id -u", rc=0, stdout="")

        with tempfile.TemporaryDirectory() as temp_config_dir:
            mock_exists.side_effect = lambda p: p == temp_config_dir
            with patch.object(sync_mod, "print_warning") as warn:
                sync_mod.sync_config(
                    "p", "c", "user", config_source=temp_config_dir,
                )

        warned = [c.args[0] for c in warn.call_args_list]
        assert any("not found in container after 30s" in w for w in warned)
        # ...and it really did keep polling rather than accepting the
        # first empty answer.
        assert len(fake_proc.calls_matching("id -u")) == 30

    def test_chown_failure_warns_on_rc(self, mock_env):
        """chown reports failure on STDERR + rc; the old code keyed the
        warning on stdout, so a real failure printed 'synced
        successfully'. The rc now drives the warning."""
        mock_exists, _, _, fake_proc = mock_env
        fake_proc.script("chown -R", rc=1, stderr="chown: invalid user")

        with tempfile.TemporaryDirectory() as temp_config_dir:
            mock_exists.side_effect = lambda p: p == temp_config_dir
            with patch.object(sync_mod, "print_warning") as warn:
                sync_mod.sync_config(
                    "p", "c", "user", config_source=temp_config_dir,
                )
        warned = [c.args[0] for c in warn.call_args_list]
        assert any("Failed to set permissions" in w for w in warned)
        assert any("chown: invalid user" in w for w in warned)

    def test_chown_failure_never_claims_success(self, mock_env):
        """A failed chown must not be followed by 'synced successfully':
        the closing line is the one the user acts on, so it has to be
        keyed on the same rc the warning is keyed on."""
        mock_exists, _, _, fake_proc = mock_env
        fake_proc.script("chown -R", rc=1, stderr="chown: invalid user")

        with tempfile.TemporaryDirectory() as temp_config_dir:
            mock_exists.side_effect = lambda p: p == temp_config_dir
            with patch.object(sync_mod, "print_warning") as warn, \
                 patch.object(sync_mod, "print_success") as ok:
                sync_mod.sync_config(
                    "p", "c", "user", config_source=temp_config_dir,
                )
        claimed = [c.args[0] for c in ok.call_args_list]
        assert not any("synced successfully" in s for s in claimed), (
            "sync declared success after a failed chown"
        )
        warned = [c.args[0] for c in warn.call_args_list]
        assert any("ownership" in w for w in warned)

    def test_chown_success_still_claims_success(self, mock_env):
        """The success line survives on the happy path."""
        mock_exists, _, _, _ = mock_env
        with tempfile.TemporaryDirectory() as temp_config_dir:
            mock_exists.side_effect = lambda p: p == temp_config_dir
            with patch.object(sync_mod, "print_success") as ok:
                sync_mod.sync_config(
                    "p", "c", "user", config_source=temp_config_dir,
                )
        claimed = [c.args[0] for c in ok.call_args_list]
        assert any("synced successfully" in s for s in claimed)

    def test_chown_stdout_chatter_with_rc_zero_does_not_warn(self, mock_env):
        """The flip side of the stdout-keyed warning: rc==0 with stdout
        chatter used to trigger a bogus 'Failed to set permissions'."""
        mock_exists, _, _, fake_proc = mock_env
        fake_proc.script("chown -R", rc=0, stdout="some chatter")

        with tempfile.TemporaryDirectory() as temp_config_dir:
            mock_exists.side_effect = lambda p: p == temp_config_dir
            with patch.object(sync_mod, "print_warning") as warn:
                sync_mod.sync_config(
                    "p", "c", "user", config_source=temp_config_dir,
                )
        warned = [c.args[0] for c in warn.call_args_list]
        assert not any("Failed to set permissions" in w for w in warned)
