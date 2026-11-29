"""tags_to_build / verify_runs: which official tags a PR's paths reach."""
from __future__ import annotations

import json
import subprocess
import sys

import pytest

from sanity_gravity.core.changes import KernelNeeds, tags_to_build, verify_runs
from sanity_gravity.core.registry import OFFICIAL_TAG_VALUES
from tests.support import REPO_ROOT

CANDIDATES = tuple(OFFICIAL_TAG_VALUES)
NAMES = [str(t) for t in CANDIDATES]

DOCS_ONLY = (
    "README.md",
    "README_ja.md",
    "README_zh-TW.md",
    "CONTRIBUTING.md",
    "LICENSE",
    "SECURITY.md",
    "assets/logo.png",
    "docs/tags.md",
    "docs/a/b/c.md",
)

BUILDS_ALL = (
    "sanity-cli",
    "pyproject.toml",
    "sanity_gravity/core/changes.py",
    "sandbox/Dockerfile.base",
    ".github/workflows/ci-pr.yml",
    "tests/images/test_core.py",
    "tests/conftest.py",
    # Not test modules, so not read through collection.
    "tests/kernel/__init__.py",
    "tests/kernel/cli/conftest.py",
    # Cross-plugin contracts sit above any one plugin's directory.
    "tests/plugins/test_desktop_session_contract.py",
    # Patterns are anchored at the repo root, as in GitHub's filters: a
    # README inside a build context is part of that image.
    "sandbox/rootfs/usr/share/doc/README.md",
    # "*" stops at "/", and a pattern names a whole path, not a prefix.
    "README_ja/notes.md",
    "README.md.orig",
    "LICENSE.txt",
    "docsx/tags.md",
)


def _build(*paths, kernel=None):
    return tags_to_build(paths, CANDIDATES, kernel or {})


def _with(kind: str, slug: str) -> tuple[str, ...]:
    attr = {"base-image": "base"}.get(kind, kind)
    return tuple(t for t in CANDIDATES if getattr(t, attr) == slug)


# ---- one test per row of the pr_tags table --------------------------------


@pytest.mark.parametrize(
    ("path", "kind", "slug", "count"),
    [
        ("plugins/agents/ag/Dockerfile", "agent", "ag", 3),
        ("tests/plugins/agents/ag/test_ag_agent.py", "agent", "ag", 3),
        ("plugins/connectors/kasm/startup.sh", "connector", "kasm", 5),
        ("plugins/desktops/xfce/Dockerfile", "desktop", "xfce", 15),
        ("plugins/base-images/ubuntu/manifest.toml", "base-image", "ubuntu", 19),
        ("plugins/agents/ag/README.md", "agent", "ag", 3),
        # No official tag holds a community plugin.
        ("plugins/agents/ocd/Dockerfile", "agent", "ocd", 0),
        ("tests/plugins/desktops/openbox/test_launch_gui_agent.py", "desktop", "openbox", 0),
    ],
)
def test_a_plugin_path_builds_the_tags_with_that_plugin(path, kind, slug, count):
    tags = _build(path)
    assert tags == _with(kind, slug)
    assert len(tags) == count


@pytest.mark.parametrize("path", [*DOCS_ONLY, "tests/guards/test_ci_checks.py"])
def test_a_docs_or_guard_path_builds_nothing(path):
    assert _build(path) == ()
    assert verify_runs([path], (), {}) is False


@pytest.mark.parametrize("path", BUILDS_ALL)
def test_any_other_path_builds_every_candidate(path):
    assert _build(path) == CANDIDATES


# ---- the kernel test row, per kernel_change --------------------------------


def test_a_kernel_test_with_image_tests_builds_the_tags_they_reach():
    path = "tests/kernel/cli/test_cli.py"
    reached = [t for t in CANDIDATES if str(t) in ("cx-none-ssh", "ag-xfce-kasm")]
    reach = {path: KernelNeeds(frozenset(reached), verify=True)}
    tags = _build(path, kernel=reach)
    assert [str(t) for t in tags] == ["ag-xfce-kasm", "cx-none-ssh"]
    assert verify_runs([path], tags, reach) is True


def test_a_kernel_test_needing_only_the_daemon_builds_nothing_but_runs_verify():
    path = "tests/kernel/verbs/test_cli_restart.py"
    reach = {path: KernelNeeds(verify=True)}
    assert _build(path, kernel=reach) == ()
    assert verify_runs([path], (), reach) is True


def test_a_hermetic_kernel_test_builds_nothing_and_skips_verify():
    path = "tests/kernel/plugins/test_tiers.py"
    reach = {path: KernelNeeds()}
    assert _build(path, kernel=reach) == ()
    assert verify_runs([path], (), reach) is False


def test_a_kernel_test_without_collected_needs_is_an_error():
    """The caller collects every changed kernel test file; a missing one
    is a broken setup step, not a file that needs nothing."""
    with pytest.raises(KeyError):
        _build("tests/kernel/core/test_changes.py")


# ---- the whole PR ----------------------------------------------------------


def test_the_pr_builds_the_union_in_candidate_order():
    tags = _build("docs/tags.md", "plugins/agents/cx/Dockerfile", "plugins/agents/ag/Dockerfile")
    assert tags == tuple(t for t in CANDIDATES if t in _with("agent", "ag") + _with("agent", "cx"))


def test_no_paths_builds_every_candidate():
    """An empty diff more likely means a wrong range than an empty PR."""
    assert _build() == CANDIDATES
    assert verify_runs([], CANDIDATES, {}) is True


def _entry(stdin: str, *args: str) -> str:
    return subprocess.run(
        (sys.executable, "-m", "sanity_gravity.core.changes", *args),
        input=stdin, cwd=REPO_ROOT, capture_output=True, text=True, check=True,
    ).stdout


def test_entry_point_lists_the_changed_kernel_tests():
    stdin = "docs/a.md\ntests/kernel/cli/test_cli.py\ntests/kernel/__init__.py\n"
    assert _entry(stdin, "kernel-tests") == "tests/kernel/cli/test_cli.py\n"


@pytest.mark.parametrize(
    ("stdin", "kernel", "tags", "verify"),
    [
        ("docs/tags.md\nREADME.md\n", {}, [], "false"),
        ("plugins/agents/ag/Dockerfile\n", {}, ["ag-xfce-kasm", "ag-xfce-ssh", "ag-xfce-vnc"], "true"),
        ("tests/kernel/verbs/test_cli_proxy.py\n",
         {"tests/kernel/verbs/test_cli_proxy.py": {"tags": [], "verify": True}}, [], "true"),
        ("\n", {}, NAMES, "true"),
    ],
    ids=["docs-only", "plugin", "daemon-only", "empty"],
)
def test_entry_point_as_ci_calls_it(stdin, kernel, tags, verify):
    out = _entry(stdin, "build", json.dumps(NAMES), json.dumps(kernel))
    assert out == f"tags_json={json.dumps(tags)}\nverify={verify}\n"
