"""Resource quota arguments of ``verbs/up.py``.

Every subprocess outcome is scripted through the shared ``fake_proc``
fixture, which fakes the whole ``core.proc`` boundary; a command no test
scripted is an error, not a silent rc=0.
"""
from __future__ import annotations

import argparse
from unittest.mock import patch

import pytest

from sanity_gravity.verbs import up as up_mod


class TestRunResourceArgs:
    """Tests for resource quota arguments."""

    @pytest.fixture(autouse=True)
    def _isolate_cwd(self, tmp_path, monkeypatch):
        # up() runs the real compose generators, which write
        # ./config/*.yml and ./workspace/ relative to the CWD. Without
        # this a test run dirties the working tree it runs in.
        monkeypatch.chdir(tmp_path)

    @patch("sanity_gravity.verbs.up.get_uid_gid_user", return_value=(1000, 1000, "dev"))
    @patch("sanity_gravity.verbs.up.generate_resource_compose")
    @patch("sanity_gravity.compose.generators.ProxyManager")
    def test_run_with_resources(self, mock_pm, mock_gen_res, mock_user,
                                fake_proc, tmp_path):
        mock_instance = mock_pm.return_value
        mock_instance.is_enabled.return_value = False
        mock_gen_res.return_value = "config/docker-compose.resources.yml"

        from sanity_gravity.core.reporter import Reporter
        args = argparse.Namespace(
            variant="ag-xfce-ssh",
            cpus="1.5",
            memory="2G",
            skip_check=True,
            ssh_port="2222",
            kasm_port="8444",
            vnc_port="5901",
            novnc_port="6901",
            workspace=None,
            name="sanity-gravity",
            password="pass",
            image=None,
            dry_run=True,
            # The executor appends every planned action to
            # <base_dir>/<run_id>/actions.jsonl even in dry-run; the
            # default base is the developer's ~/.cache.
            reporter=Reporter(sinks=[], run_id="t", base_dir=tmp_path / "runs"),
        )

        from sanity_gravity.effects.executor import Executor as _Exec
        captured_actions = []
        orig_drain = _Exec.drain

        def _capture(self, actions, *, phase=None):
            for a in actions:
                captured_actions.append((phase, a))
            return orig_drain(self, actions, phase=phase)

        with patch.object(_Exec, "drain", _capture):
            try:
                up_mod.up(args)
            except SystemExit:
                pass

        mock_gen_res.assert_called_with("1.5", "2G", "ag-xfce-ssh")

        from sanity_gravity.effects.actions import RunSubprocess
        up_actions = [
            a for _, a in captured_actions
            if isinstance(a, RunSubprocess)
            and "up" in a.argv and "-d" in a.argv
        ]
        assert len(up_actions) > 0
        argv = up_actions[0].argv
        assert "config/docker-compose.resources.yml" in argv
