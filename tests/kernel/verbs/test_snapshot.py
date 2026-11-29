"""The ``snapshot`` verb and ``up --image``, ``verbs/snapshot.py`` and
``verbs/up.py``.

Every subprocess outcome is scripted through the shared ``fake_proc``
fixture, which fakes the whole ``core.proc`` boundary; a command no test
scripted is an error, not a silent rc=0.
"""
from __future__ import annotations

import os
from unittest.mock import MagicMock, patch

import pytest

from sanity_gravity.verbs import snapshot as snapshot_mod
from sanity_gravity.verbs import up as up_mod


class TestSnapshot:
    """Tests for snapshot and image features."""

    @pytest.fixture(autouse=True)
    def _isolate_cwd(self, tmp_path, monkeypatch):
        # up() writes ./config and ./workspace
        # relative to the CWD via the real compose generators.
        monkeypatch.chdir(tmp_path)

    def test_snapshot_command(self, fake_proc):
        # docker inspect -> succeed so the container is "found".
        fake_proc.script("docker inspect", stdout='[{"Id": "abc"}]')

        # Use a real-looking args; dry_run=False so the kernel enqueues
        # the docker commit action (the executor is stubbed below, so
        # nothing runs).
        args = MagicMock()
        args.name = "my-proj"
        args.variant = "ag-xfce-ssh"
        args.tag = "my-image:v1"
        args.dry_run = False
        # Use a real reporter instance so .info / .header / .success exist.
        from sanity_gravity.core.reporter import Reporter
        args.reporter = Reporter(sinks=[], run_id="test")

        from sanity_gravity.effects.actions import RunSubprocess
        from sanity_gravity.hooks import snapshot as sh

        captured: list = []

        # Stub the executor so we don't actually run docker commit.
        with patch.object(
            sh, "register_builtin_snapshot_hooks",
            wraps=sh.register_builtin_snapshot_hooks,
        ):
            with patch(
                "sanity_gravity.verbs.snapshot.build_default_executor"
            ) as mk_exec:
                fake_exec = MagicMock()
                fake_exec.drain.side_effect = lambda actions, phase=None: captured.extend(actions)
                fake_exec.close = lambda: None
                mk_exec.return_value = fake_exec
                snapshot_mod.snapshot_cmd(args)

        # The plan must have inspected the container.
        assert fake_proc.ran("docker inspect my-proj-ag-xfce-ssh-1")
        # And queued exactly one docker commit Action.
        commits = [
            a for a in captured
            if isinstance(a, RunSubprocess) and "commit" in a.argv
        ]
        assert len(commits) == 1
        assert commits[0].argv == (
            "docker", "commit", "my-proj-ag-xfce-ssh-1", "my-image:v1",
        )

    @patch("sanity_gravity.verbs.up.get_uid_gid_user", return_value=(1000, 1000, "dev"))
    @patch("sanity_gravity.compose.generators.ProxyManager")
    def test_up_with_custom_image(self, mock_pm, mock_user, fake_proc):
        mock_instance = mock_pm.return_value
        mock_instance.is_enabled.return_value = False
        with patch.dict(os.environ, {}, clear=True):
            args = MagicMock()
            args.variant = "ag-xfce-ssh"
            args.skip_check = True
            args.ssh_port = "2222"
            args.kasm_port = "8444"
            args.vnc_port = "5901"
            args.novnc_port = "6901"
            args.workspace = None
            args.name = "sanity-gravity"
            args.password = "pass"
            args.cpus = None
            args.memory = None

            args.image = "my-custom:v1"
            args.pull = False
            args.dry_run = True

            up_mod.up(args)

            assert os.environ.get("SANITY_IMAGE_AG_XFCE_SSH") == "my-custom:v1"
