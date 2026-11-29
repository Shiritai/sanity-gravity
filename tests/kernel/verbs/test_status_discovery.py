"""Project discovery in ``verbs/lifecycle.py``.

Every subprocess outcome is scripted through the shared ``fake_proc``
fixture, which fakes the whole ``core.proc`` boundary; a command no test
scripted is an error, not a silent rc=0.
"""
from __future__ import annotations

import pytest

from sanity_gravity.verbs import lifecycle as lifecycle_mod


class TestStatusDiscovery:
    """Tests for get_active_projects function.

    ``get_active_projects`` speaks ``capture``: stdout is the value and a
    docker failure raises rather than collapsing into "no projects".
    """

    def test_get_active_projects_discovery(self, fake_proc):
        fake_proc.script("docker ps", stdout="project-a\nproject-b\nproject-c")

        projects = lifecycle_mod.get_active_projects()

        assert "project-a" in projects
        assert "project-b" in projects
        assert "project-c" in projects
        assert len(projects) == 3

    def test_get_active_projects_empty(self, fake_proc):
        """Ok("") is the legitimate domain answer: no projects."""
        fake_proc.script("docker ps", stdout="")
        assert lifecycle_mod.get_active_projects() == []

    def test_get_active_projects_error_raises(self, fake_proc):
        from sanity_gravity.domain.errors import CommandError

        # rc drives it: the fake capture raises exactly as the real one
        # does, so Err is not collapsed into the Ok-empty value.
        fake_proc.script("docker ps", rc=1, stderr="daemon down")
        with pytest.raises(CommandError):
            lifecycle_mod.get_active_projects()
