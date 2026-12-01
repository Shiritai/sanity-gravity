"""Shared machinery for the guards that read the repo instead of running it.

The meta layer of this suite - the exit ratchet, the naming guard, the
matrix guards, the docs/packaging/architecture contracts - does not
import the package under test; it reads the tree as text or AST. Six of
those modules had independently derived the same four things: where the
repo root is, how to walk a tree of .py files, how to key a hit by its
enclosing qualname, and what "this frozen list may only shrink" means.
Four hand-rolled copies of one scan is four chances for one copy to go
quietly blind - the one failure mode a guard cannot survive, because a
guard that stops seeing things still passes.

Not tests/conftest.py: conftest is itself under test (
test_requires_image_marker.py replays its source inside a pytester
session), so it must stay importable standing alone. Not
test_support.py: test_matrix_guards requires every ``test_*.py`` under
tests/ to live in a test area, and this is shared by all of them.

The conftest takes the target-tag rules from here for the same reason:
they are plain functions of the manifests and the environment, and a
guard can ask them the same question the conftest does.
"""
from __future__ import annotations

import ast
import functools
import os
import re
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import TypeVar

import pytest

from sanity_gravity.core.registry import VALID_TAGS, generate_tag_values, get_registry
from sanity_gravity.domain.naming import Naming
from sanity_gravity.domain.tags import Tag
from sanity_gravity.plugins.manifest import KIND_DIRS, TIERS

#: ``<root>/tests/support.py`` -> ``<root>``. Derived once: every guard
#: that recomputed it hard-coded its own distance to the root, which is
#: correct until a file moves one directory and then scans nothing.
REPO_ROOT = Path(__file__).resolve().parent.parent
PKG_ROOT = REPO_ROOT / "sanity_gravity"

#: Under mutmut the scanned files are the generated mutant tree, where
#: every guarded function is cloned once per mutant and per-site counts
#: multiply. These guards execute no package code and can never kill a
#: mutant, so skipping them there loses nothing; the real suite always
#: runs them.
source_tree_guard = pytest.mark.skipif(
    "MUTANT_UNDER_TEST" in os.environ,
    reason="source-tree guard is meaningless against mutmut's generated tree",
)


def py_files(*roots: Path, pattern: str = "*.py") -> Iterator[tuple[Path, str]]:
    """``(path, repo-relative posix path)`` for each match, root by root.

    The relative path is yielded rather than left to the caller because
    it is what every allowlist, ratchet key and failure message keys on.
    Sorted within each root so failures list offenders stably.
    """
    for root in roots:
        for path in sorted(root.rglob(pattern)):
            yield path, path.relative_to(REPO_ROOT).as_posix()


def dockerfile_code(line: str) -> str:
    """One Dockerfile line with any comment removed.

    ``#`` opens a comment at the start of a word and outside quotes;
    anywhere else it is data - a launcher is written by a line reading
    ``printf '%s\\n' '#!/bin/sh' ... > /usr/local/bin/desktop-session``.
    """
    quote = ""
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i]
    return line


def dockerfile_lines(path: Path) -> list[str]:
    """One Dockerfile's lines, comments stripped.

    A build step that only appears in a comment does not run, and that
    is exactly the shape a half-done port leaves behind - whether the
    comment is the whole line or the tail of one.
    """
    return [
        dockerfile_code(line)
        for line in path.read_text(encoding="utf-8").splitlines()
    ]


def parse(path: Path) -> ast.Module:
    """One file's AST, tagged with its path for parse errors."""
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def walk(path: Path) -> Iterator[ast.AST]:
    """Every node in one file, for guards that need no scope tracking."""
    return ast.walk(parse(path))


def node_name(node: ast.AST | None) -> str | None:
    """The trailing name a node spells - ``sys.exit`` and bare ``exit``
    both answer "exit" - else None.

    Matching the trailing name is what lets a guard see through import
    aliases without tracking them: an alias is not a different act.
    """
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return None


class QualnameVisitor(ast.NodeVisitor):
    """Visitor tracking the enclosing def/class chain, so ratchet keys
    can be ``<file>::<qualname>`` and not line numbers: an unrelated edit
    above a frozen site must not churn the debt list."""

    def __init__(self) -> None:
        self.scope: list[str] = []

    @property
    def qualname(self) -> str:
        return ".".join(self.scope) or "<module>"

    def _scoped(self, node) -> None:
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = _scoped
    visit_AsyncFunctionDef = _scoped
    visit_ClassDef = _scoped


_Amount = TypeVar("_Amount")


def uncovered(
    claim: Mapping[str, _Amount],
    actual: Mapping[str, _Amount],
    *,
    empty: _Amount = 0,
) -> dict[str, tuple[_Amount, _Amount]]:
    """Entries of ``claim`` that ``actual`` does not account for, as
    ``{key: (claimed, actual)}``.

    One primitive serves both halves of a frozen ratchet, which are the
    same question asked in opposite directions:

        uncovered(found, frozen)  -> the ceiling: new or regrown debt
        uncovered(frozen, found)  -> the stale half everyone forgets, an
                                     entry whose debt was paid but never
                                     deleted keeps its slot open at the
                                     old count, so the site can regrow
                                     back up to it and the list stops
                                     being a ceiling and becomes a quota

    Keeping the directions distinct matters as much as sharing the
    comparison: regrowth is deliberately NOT stale, and conflating the
    two would let each hide the other.

    ``>=`` carries both value shapes this repo freezes - "at least as
    many" for counts, "still renders all of them" for family sets.
    Set-shaped callers pass ``empty=frozenset()``, since the default
    zero cannot be compared against a set.
    """
    return {
        key: (want, actual.get(key, empty))
        for key, want in claim.items()
        if not actual.get(key, empty) >= want
    }


# ---------------------------------------------------------------------------
# Target tags: which tags an image test runs on, and the tiers a run keeps
# ---------------------------------------------------------------------------

#: The tags this run tests, space- or comma-separated. CI sets it to the
#: tags its job built, which can be none; unset, :func:`default_target_tags`
#: applies.
TAGS_ENV = "SANITY_TEST_TAGS"
#: The tiers this run keeps; unset or empty keeps every tier.
TIERS_ENV = "SANITY_TEST_TIERS"


def _words(value: str) -> list[str]:
    """One env value's items, order kept, duplicates dropped."""
    return list(dict.fromkeys(re.split(r"[\s,]+", value.strip()))) if value.strip() else []


def tag_plugins(tag: Tag) -> tuple[tuple[str, str], ...]:
    """``(kind, slug)`` for each of a tag's four plugins."""
    return (
        ("agent", tag.agent),
        ("desktop", tag.desktop),
        ("connector", tag.connector),
        ("base-image", tag.base),
    )


def tag_capabilities(tag: Tag) -> frozenset[str]:
    """The union of what a tag's four plugins provide."""
    registry = get_registry()
    return frozenset(
        cap for kind, slug in tag_plugins(tag) for cap in registry.get(kind, slug).provides
    )


@functools.cache
def known_capabilities() -> frozenset[str]:
    """Every capability some plugin provides."""
    return frozenset(cap for m in get_registry().all_manifests() for cap in m.provides)


@functools.cache
def default_target_tags() -> tuple[str, ...]:
    """Every official tag, plus one tag per non-official plugin.

    The extra tag is the first by name among those where the plugin is
    the only non-official one, so each community or deprecated plugin's
    image tests have exactly one tag to run on locally and no plugin
    goes untested. A pure function of the manifests: collection must
    not depend on which images happen to be built, or ask docker.
    """
    registry = get_registry()
    tags = generate_tag_values()
    official = [str(t) for t in tags if registry.tag_tier(t) == "official"]
    extra = []
    for manifest in registry.all_manifests():
        if manifest.tier == "official":
            continue
        plugin = (manifest.kind, manifest.slug)
        alone = sorted(
            str(t) for t in tags
            if plugin in tag_plugins(t) and all(
                registry.get(kind, slug).tier == "official"
                for kind, slug in tag_plugins(t) if (kind, slug) != plugin
            )
        )
        extra += alone[:1]
    return tuple(official + extra)


def target_tags() -> tuple[str, ...]:
    """The tags this run tests: ``SANITY_TEST_TAGS``, else the default.

    Set but empty means no tags: a PR job that built nothing still runs
    the tests needing only the daemon. An unknown tag is a usage error:
    a typo would otherwise leave every image test without a tag and read
    as a green, empty run.
    """
    value = os.environ.get(TAGS_ENV)
    if value is None:
        return default_target_tags()
    tags = _words(value)
    unknown = [t for t in tags if t not in VALID_TAGS]
    if unknown:
        raise pytest.UsageError(f"{TAGS_ENV} names unknown tags: {unknown}")
    return tuple(tags)


def run_tiers() -> frozenset[str] | None:
    """The tiers this run keeps, or None for every tier."""
    tiers = _words(os.environ.get(TIERS_ENV, ""))
    unknown = [t for t in tiers if t not in TIERS]
    if unknown:
        raise pytest.UsageError(
            f"{TIERS_ENV} names unknown tiers {unknown}; known: {list(TIERS)}"
        )
    return frozenset(tiers) or None


def plugin_under_test(path: Path, tests_root: Path) -> tuple[str, str] | None:
    """``(kind, slug)`` when ``path`` is in ``tests/plugins/<kind>/<slug>/``.

    ``tests_root`` is passed in rather than taken from REPO_ROOT so the
    conftest can be exercised against a synthetic tree.
    """
    try:
        parts = path.relative_to(tests_root / "plugins").parts
    except ValueError:
        return None
    kinds = {kind_dir: kind for kind, kind_dir in KIND_DIRS.items()}
    if len(parts) < 3 or parts[0] not in kinds:
        return None
    return kinds[parts[0]], parts[1]


# ---------------------------------------------------------------------------
# The environment compose gives a tag's service
# ---------------------------------------------------------------------------

#: ``${NAME}`` or ``${NAME:-default}`` whose default holds no reference;
#: substituting innermost first lets a default be a reference itself.
_COMPOSE_REF = re.compile(r"\$\{(\w+)(?::-([^${}]*))?\}")


def compose_value(value: str, env: Mapping[str, str]) -> str:
    """One ``[environment]`` value interpolated against ``env`` as compose
    does: ``:-`` falls back when the name is unset or empty."""
    while (expanded := _COMPOSE_REF.sub(
        lambda m: env.get(m[1]) or (m[2] or ""), value,
    )) != value:
        value = expanded
    return value


def tag_environment(tag: Tag, env: Mapping[str, str]) -> dict[str, str]:
    """``env`` plus each of the tag's plugins' ``[environment]``, as the
    generated compose file would set them.

    A bare ``docker run`` of a tag's image has none of these, and an image
    whose startup reads one fails: the vnc connector's supervisord cannot
    expand ``VNC_RESOLUTION`` and exits. Values the caller sets win, the
    same way a shell variable wins over the manifest default.
    """
    registry = get_registry()
    out = dict(env)
    for kind, slug in tag_plugins(tag):
        for name, value in registry.get(kind, slug).environment:
            out[name] = compose_value(value, env)
    return out


def image_environment(image: str, env: Mapping[str, str]) -> dict[str, str]:
    """:func:`tag_environment` for an image ref; ``env`` unchanged when the
    ref names no tag."""
    repo, _, name = image.partition(":")
    if repo != Naming.IMAGE_REPO or name not in VALID_TAGS:
        return dict(env)
    return tag_environment(Tag.parse(name), env)
