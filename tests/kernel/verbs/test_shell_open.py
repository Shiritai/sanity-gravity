"""The ``shell`` and ``open`` verbs, ``verbs/shell.py`` and ``verbs/open.py``.

Every subprocess outcome is scripted through the shared ``fake_proc``
fixture, which fakes the whole ``core.proc`` boundary; a command no test
scripted is an error, not a silent rc=0.
"""
from __future__ import annotations

import argparse
import subprocess
from unittest.mock import MagicMock, patch

import pytest

from sanity_gravity.verbs import open as open_mod
from sanity_gravity.verbs import shell as shell_mod
from tests.conftest import container_record

_RUNNING_MATCH = [container_record("ag-xfce-kasm")]


class TestNewCommands:
    """Tests for shell and open commands.

    ``shell`` execs interactively through ``subprocess.check_call`` /
    ``call`` rather than the proc boundary (it hands the tty to the
    child), so those stay patched directly.
    """

    @patch("sanity_gravity.verbs.shell.get_project_env", return_value={})
    @patch("sanity_gravity.verbs.shell.find_project_containers")
    @patch("subprocess.check_call")
    def test_shell_command(self, mock_check_call, mock_run, mock_env):
        mock_run.return_value = _RUNNING_MATCH

        args = argparse.Namespace(name="sanity-gravity", user=None)

        with patch(
            "sanity_gravity.verbs.shell.get_active_projects",
            return_value=["sanity-gravity"],
        ):
            shell_mod.shell_cmd(args)

            expected_cmd = ("docker", "exec", "-it", "-u", "developer",
                            "sanity-gravity-ag-xfce-kasm-1", "zsh")
            mock_check_call.assert_called_with(expected_cmd)

    @patch("sanity_gravity.verbs.shell.get_project_env", return_value={})
    @patch("sanity_gravity.verbs.shell.find_project_containers")
    @patch("subprocess.check_call")
    def test_shell_command_with_user(self, mock_check_call, mock_run, mock_env):
        mock_run.return_value = _RUNNING_MATCH

        args = argparse.Namespace(name="sanity-gravity", user="root")

        with patch(
            "sanity_gravity.verbs.shell.get_active_projects",
            return_value=["sanity-gravity"],
        ):
            shell_mod.shell_cmd(args)

            expected_cmd = ("docker", "exec", "-it", "-u", "root",
                            "sanity-gravity-ag-xfce-kasm-1", "zsh")
            mock_check_call.assert_called_with(expected_cmd)

    @patch("sanity_gravity.verbs.shell.get_project_env", return_value={})
    @patch("sanity_gravity.verbs.shell.find_project_containers")
    @patch("subprocess.check_call")
    def test_shell_command_with_use_bash(self, mock_check_call, mock_run, mock_env):
        mock_run.return_value = _RUNNING_MATCH

        args = argparse.Namespace(name="sanity-gravity", user=None, use="bash")

        with patch(
            "sanity_gravity.verbs.shell.get_active_projects",
            return_value=["sanity-gravity"],
        ):
            shell_mod.shell_cmd(args)

            expected_cmd = ("docker", "exec", "-it", "-u", "developer",
                            "sanity-gravity-ag-xfce-kasm-1", "bash")
            mock_check_call.assert_called_with(expected_cmd)

    @patch("sanity_gravity.verbs.shell.get_project_env", return_value={})
    @patch("sanity_gravity.verbs.shell.find_project_containers")
    @patch("subprocess.check_call")
    @patch("subprocess.call")
    def test_shell_command_zsh_fallback_to_bash(
        self, mock_call, mock_check_call, mock_run, mock_env
    ):
        mock_run.return_value = _RUNNING_MATCH
        mock_check_call.side_effect = subprocess.CalledProcessError(1, "zsh")
        mock_call.return_value = 0  # bash fallback succeeds

        args = argparse.Namespace(name="sanity-gravity", user=None)

        with patch(
            "sanity_gravity.verbs.shell.get_active_projects",
            return_value=["sanity-gravity"],
        ):
            shell_mod.shell_cmd(args)

            mock_check_call.assert_any_call(
                ("docker", "exec", "-it", "-u", "developer",
                 "sanity-gravity-ag-xfce-kasm-1", "zsh")
            )
            mock_call.assert_called_once_with(
                ("docker", "exec", "-it", "-u", "developer",
                 "sanity-gravity-ag-xfce-kasm-1", "bash")
            )

    @patch("sanity_gravity.verbs.shell.get_project_env", return_value={})
    @patch("sanity_gravity.verbs.shell.find_project_containers")
    @patch("subprocess.check_call")
    @patch("subprocess.call")
    def test_shell_command_no_fallback_when_use_specified(
        self, mock_call, mock_check_call, mock_run, mock_env
    ):
        mock_run.return_value = _RUNNING_MATCH
        mock_check_call.side_effect = subprocess.CalledProcessError(1, "zsh")

        args = argparse.Namespace(name="sanity-gravity", user=None, use="zsh")

        from sanity_gravity.domain.errors import SanityError

        with patch(
            "sanity_gravity.verbs.shell.get_active_projects",
            return_value=["sanity-gravity"],
        ):
            # An explicitly chosen shell that fails is a real failure:
            # no fallback, and the child's rc becomes the exit code.
            with pytest.raises(SanityError) as ei:
                shell_mod.shell_cmd(args)
            assert ei.value.exit_code == 1

            mock_check_call.assert_any_call(
                ("docker", "exec", "-it", "-u", "developer",
                 "sanity-gravity-ag-xfce-kasm-1", "zsh")
            )
            mock_call.assert_not_called()

    @patch("sanity_gravity.verbs.open.find_project_containers")
    @patch("webbrowser.open")
    def test_open_command_kasm(self, mock_browser, mock_find, fake_proc):
        mock_find.return_value = _RUNNING_MATCH
        fake_proc.script("port ag-xfce-kasm 8444", stdout="0.0.0.0:12345")

        args = MagicMock()
        args.name = "sanity-gravity"
        with patch(
            "sanity_gravity.verbs.open.get_active_projects",
            return_value=["sanity-gravity"],
        ):
            open_mod.open_cmd(args)

            mock_browser.assert_called_with("https://localhost:12345")
