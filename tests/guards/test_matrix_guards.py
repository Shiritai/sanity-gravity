"""Matrix guards: coverage assumptions as executable contracts.

A manifest edit can widen the official matrix without touching a test.
These guards make the two implicit rules fail closed on a developer
laptop instead:

1. A new official tag ships with an integration test declaring it via
   ``requires_image``, or is explicitly declared as debt (a list that
   may only shrink). The marker is the coverage record: substring
   grepping used to count docstrings and mock strings as coverage.
2. Tag-list filters in tests must parse tags, not match their ends:
   ``t.startswith("ag-")`` silently stops matching the moment another
   dimension prefixes the tag, and ``t.endswith("-ssh")`` the moment a
   tag spells out its trailing base segment, so invariants keep passing
   while covering ever less of the matrix.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from sanity_gravity.core.registry import OFFICIAL_TAGS, VALID_TAGS
from sanity_gravity.plugins.manifest import KIND_DIRS
from sanity_gravity.plugins.registry import PluginRegistry
from tests.support import PKG_ROOT, REPO_ROOT, py_files, walk

_TESTS_DIR = REPO_ROOT / "tests"
_PLUGIN_TESTS_DIR = _TESTS_DIR / "plugins"

# Official tags no integration test declares via requires_image, frozen
# 2026-08 when the guard landed (re-verified against marker truth when
# the evidence moved from substring grep to markers - same 13 entries).
# This list may only SHRINK: add a test that boots the tag and declares
# it, then delete its entry. New official tags must not join it.
KNOWN_UNTESTED_OFFICIAL_TAGS = frozenset({
    "agy-none-ssh", "agy-xfce-kasm", "agy-xfce-ssh", "agy-xfce-vnc",
    "cc-xfce-kasm", "cc-xfce-vnc",
    "cx-xfce-kasm", "cx-xfce-ssh", "cx-xfce-vnc",
    "oc-xfce-kasm", "oc-xfce-ssh", "oc-xfce-vnc",
})


def _mark_name(node: ast.AST) -> str | None:
    """``pytest.mark.foo`` -> "foo"; anything else -> None."""
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute):
        if node.value.attr == "mark":
            return node.attr
    return None


def _declared_tags(path: Path) -> set[str]:
    """The tags one module's ``requires_image`` markers name.

    Static AST rather than a pytest collection hook: the guard must tell
    the truth when someone runs one directory alone, and it must not
    need a docker daemon to answer a question about source text.
    """
    tags: set[str] = set()
    for node in walk(path):
        if isinstance(node, ast.Call) and _mark_name(node.func) == "requires_image":
            for arg in node.args:
                assert isinstance(arg, ast.Constant) and isinstance(arg.value, str), (
                    f"{path.name}: requires_image() takes literal tag strings; a "
                    "computed argument is invisible to the coverage ratchet"
                )
                tags.add(arg.value)
    return tags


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


def _marker_coverage() -> set[str]:
    """Tags a test anywhere under tests/ declares it needs an image for."""
    covered: set[str] = set()
    for path, _ in py_files(_TESTS_DIR, pattern="test_*.py"):
        covered |= _declared_tags(path)
    return covered


def test_official_tags_are_exercised_or_declared_debt():
    referenced = _marker_coverage()

    # A typo'd tag is not coverage, and it is not silent either.
    unknown = referenced - set(VALID_TAGS)
    assert not unknown, (
        f"requires_image() names tags that do not exist: {sorted(unknown)}. "
        "The marker is the coverage record; a typo here used to read as "
        "'this tag is untested' with no other symptom."
    )

    missing = set(OFFICIAL_TAGS) - referenced - KNOWN_UNTESTED_OFFICIAL_TAGS
    assert not missing, (
        f"official tags with no integration test: {sorted(missing)}. Add a "
        "test that boots the image and declare it with "
        '@pytest.mark.requires_image("<tag>") - promoting a tag to the '
        "official matrix means promising it works."
    )

    # Ratchet: entries that gained coverage or left the official matrix
    # must be removed so the debt list only ever shrinks.
    stale = KNOWN_UNTESTED_OFFICIAL_TAGS - set(OFFICIAL_TAGS)
    assert not stale, f"debt entries no longer official - delete them: {sorted(stale)}"
    now_covered = KNOWN_UNTESTED_OFFICIAL_TAGS & referenced
    assert not now_covered, (
        f"debt entries now covered by an integration test - delete them: "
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
