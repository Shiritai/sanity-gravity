"""Matrix guards: coverage assumptions as executable contracts.

A manifest edit can widen the official matrix without touching a test.
These guards make the two implicit rules fail closed on a developer
laptop instead:

1. A new official tag ships with an image test that collection reaches,
   or is explicitly declared as debt (a list that may only shrink). The
   collected ``requires_image`` markers are the coverage record:
   substring grepping used to count docstrings and mock strings as
   coverage, and the conftest, not the source, decides which tags a
   test runs on.
2. Tag-list filters in tests must parse tags, not match their ends:
   ``t.startswith("ag-")`` silently stops matching the moment another
   dimension prefixes the tag, and ``t.endswith("-ssh")`` the moment a
   tag spells out its trailing base segment, so invariants keep passing
   while covering ever less of the matrix.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from sanity_gravity.core.registry import OFFICIAL_TAGS
from sanity_gravity.plugins.manifest import KIND_DIRS
from sanity_gravity.plugins.registry import PluginRegistry
from tests.support import PKG_ROOT, REPO_ROOT, TAGS_ENV, TIERS_ENV, py_files, source_tree_guard

_TESTS_DIR = REPO_ROOT / "tests"
_PLUGIN_TESTS_DIR = _TESTS_DIR / "plugins"

# Official tags no image test is collected for, frozen 2026-08 when the
# guard landed (re-verified when the evidence moved from substring grep
# to markers, and again when it moved to collection). This list may only
# SHRINK: add a test that reaches the tag, then delete its entry. New
# official tags must not join it.
KNOWN_UNTESTED_OFFICIAL_TAGS = frozenset({
    "agy-none-ssh", "agy-xfce-kasm", "agy-xfce-ssh", "agy-xfce-vnc",
    "cc-xfce-kasm", "cc-xfce-vnc",
    "cx-xfce-kasm", "cx-xfce-ssh", "cx-xfce-vnc",
    "oc-xfce-kasm", "oc-xfce-ssh", "oc-xfce-vnc",
})


# The nine layers are the subpackages of sanity_gravity/; tests/kernel/
# mirrors them one directory each.
_LAYERS = frozenset(p.parent.name for p in PKG_ROOT.glob("*/__init__.py"))


def _is_test_area(directory: Path) -> bool:
    """Whether a test module may live directly in ``directory``.

    tests/unit and tests/integration are transitional: they hold the
    kernel tests until those move into tests/kernel/<layer>/.
    """
    match directory.relative_to(_TESTS_DIR).parts:
        case ("guards" | "images" | "plugins" | "unit" | "integration",):
            return True
        case ("plugins", kind_dir, _slug):
            return kind_dir in KIND_DIRS.values()
        case ("kernel", layer):
            return layer in _LAYERS
    return False


def test_no_test_files_outside_the_two_suites():
    """``testpaths = tests`` collects the whole tree, so a test module
    parked anywhere joins every full run. The directory states which
    unit a test verifies; a module outside the known areas states
    nothing and escapes the guards that key on the area."""
    strays = [
        rel for path, rel in py_files(_TESTS_DIR, pattern="test_*.py")
        if not _is_test_area(path.parent)
    ]
    assert not strays, (
        "test modules must live in tests/guards, tests/images, tests/plugins, "
        "tests/plugins/<kind>/<slug> or tests/kernel/<layer> (or the "
        f"transitional tests/unit and tests/integration): {strays}"
    )


def test_plugin_test_dirs_name_registered_plugins():
    """tests/plugins/<kind>/<slug>/ parallels plugins/<kind>/<slug>/, so
    a directory there must name a plugin the registry loads: a typo'd
    or deleted slug would otherwise keep tests that verify nothing."""
    registry = PluginRegistry.from_dir(REPO_ROOT / "plugins")
    known = {
        f"{kind_dir}/{slug}"
        for kind, kind_dir in KIND_DIRS.items()
        for slug in registry.all_slugs(kind)
    }
    orphans = sorted(
        d.relative_to(_PLUGIN_TESTS_DIR).as_posix()
        for d in _PLUGIN_TESTS_DIR.glob("*/*")
        if d.is_dir() and d.name != "__pycache__"
    )
    orphans = [d for d in orphans if d not in known]
    assert not orphans, (
        f"tests/plugins/ directories with no plugin in the registry: {orphans}"
    )


# Collects in a child process: the guard must tell the truth when someone
# runs one directory alone, and an in-process session would share this
# one's conftest state and hermetic hooks.
_COLLECT = """
import json, sys, pytest

class Recorder:
    tags = set()

    def pytest_collection_finish(self, session):
        for item in session.items:
            for mark in item.iter_markers("requires_image"):
                self.tags.update(mark.args)

code = pytest.main(["--collect-only", "-q", "-p", "no:cacheprovider", "tests"], plugins=[Recorder()])
with open(sys.argv[1], "w") as out:
    json.dump(sorted(Recorder.tags), out)
sys.exit(code)
"""


def _collected_tags(tmp_path: Path) -> set[str]:
    """Tags the collected image tests run on, with the local default
    target tags: the guard asks what the tree reaches, not what this
    run's environment narrowed it to."""
    out = tmp_path / "tags.json"
    env = {k: v for k, v in os.environ.items() if k not in (TAGS_ENV, TIERS_ENV)}
    result = subprocess.run(
        [sys.executable, "-c", _COLLECT, str(out)],
        cwd=REPO_ROOT, env=env, capture_output=True, text=True,
    )
    assert result.returncode == 0, f"collection failed:\n{result.stdout}\n{result.stderr}"
    return set(json.loads(out.read_text()))


@source_tree_guard
def test_official_tags_are_exercised_or_declared_debt(tmp_path):
    referenced = _collected_tags(tmp_path)

    missing = set(OFFICIAL_TAGS) - referenced - KNOWN_UNTESTED_OFFICIAL_TAGS
    assert not missing, (
        f"official tags no image test is collected for: {sorted(missing)}. "
        "Add a test that boots the image - promoting a tag to the "
        "official matrix means promising it works."
    )

    # Ratchet: entries that gained coverage or left the official matrix
    # must be removed so the debt list only ever shrinks.
    stale = KNOWN_UNTESTED_OFFICIAL_TAGS - set(OFFICIAL_TAGS)
    assert not stale, f"debt entries no longer official - delete them: {sorted(stale)}"
    now_covered = KNOWN_UNTESTED_OFFICIAL_TAGS & referenced
    assert not now_covered, (
        f"debt entries now covered by an image test - delete them: "
        f"{sorted(now_covered)}"
    )


def test_no_prefix_or_suffix_matching_on_tag_lists():
    """Filters over VALID_TAGS/OFFICIAL_TAGS must parse, not match ends.

    Every .py under tests/, not only test modules: tests/support.py and
    tests/utils.py are exactly where a shared helper would hide such a
    filter from a test-file-only scan.
    """
    offenders = []
    for path, rel in py_files(_TESTS_DIR):
        if path.name == Path(__file__).name:
            continue
        for lineno, line in enumerate(path.read_text().splitlines(), 1):
            if re.search(r"\b(starts|ends)with\(", line) and re.search(
                r"\b(VALID|OFFICIAL)_TAGS\b", line
            ):
                offenders.append(f"{rel}:{lineno}: {line.strip()}")
    assert not offenders, (
        "prefix- or suffix-matching a tag list goes silently blind when "
        "a tag gains a segment at that end; filter via "
        "resolve_tag(t).<dim> instead:\n"
        + "\n".join(offenders)
    )
