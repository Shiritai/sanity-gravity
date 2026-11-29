"""No build input outside a plugin's manifest carries a pinned value.

Every version, build id and checksum a plugin pins lives in its
manifest's ``[build]`` and reaches the Dockerfile as a build arg, so a
bump edits the manifest and nothing else. Three rules hold that, each
against a different way of breaking it:

* a value the manifest declares does not also appear in the Dockerfile
  or the build context - a pin moved and its old copy left behind;
* nothing there is shaped like a pin - a new plugin that writes one
  straight into its Dockerfile;
* the ``ARG``\\s after ``FROM`` are exactly the build args the planner
  passes, without defaults, and each is read - a misspelt name, which
  Docker would otherwise build with an empty value.

A plugin's build inputs are its Dockerfile and every text file in its
build context except the manifest itself. Comments are stripped first:
a bump note may name the updater a value comes from.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

import sanity_gravity.hooks.build as build_hooks
from sanity_gravity.domain.layers import LayerRef
from sanity_gravity.domain.tags import Tag
from sanity_gravity.plugins.manifest import PluginManifest
from sanity_gravity.plugins.registry import default_registry
from tests.support import REPO_ROOT, dockerfile_code

_HEX = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{40,}(?![0-9a-fA-F])")
_VERSION = re.compile(r"(?<![0-9.])\d+\.\d+\.\d+(?![0-9.])")
_BUILD_ID = re.compile(r"(?<!\d)\d{12,}(?!\d)")
_ARG = re.compile(r"^\s*ARG\s+([A-Za-z_][A-Za-z0-9_]*)(=.*)?$", re.IGNORECASE)
_FROM = re.compile(r"^\s*FROM\s", re.IGNORECASE)

_MANIFESTS = sorted(
    default_registry(REPO_ROOT / "plugins").all_manifests(),
    key=lambda m: (m.kind, m.slug),
)


def pin_shapes(line: str) -> list[str]:
    """The pin-shaped literals in one line's code.

    Thresholds: sha1, the shortest common digest, is 40 hex digits; the
    IDE and agy build ids are 16 digits, and 12 still clears an 8-digit
    date. A digit run between ``-`` and ``.`` is a hostname label (a
    Cloud Run URL carries its Google project number there), not a pin;
    ``<version>-<build id>/`` in a download path still counts.
    """
    code = dockerfile_code(line)
    hits = [m[0] for m in _HEX.finditer(code)]
    hits += [m[0] for m in _VERSION.finditer(code)]
    for m in _BUILD_ID.finditer(code):
        start, end = m.span()
        if code[start - 1:start] == "-" and code[end:end + 1] == ".":
            continue
        hits.append(m[0])
    return hits


def _build_inputs(m: PluginManifest) -> dict[Path, list[str]]:
    """Each build input's lines with comments stripped. A file that is
    not UTF-8 text is not something a bump edits by hand."""
    paths = {m.dockerfile_path} | {
        p for p in m.context_path.rglob("*")
        if p.is_file() and p != m.source_path
    }
    inputs = {}
    for path in sorted(paths):
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        inputs[path] = [dockerfile_code(line) for line in text.splitlines()]
    return inputs


def _passed_args(m: PluginManifest) -> set[str]:
    """The build args the planner hands this plugin's layer, besides the
    BASE_IMAGE every layer declares before its FROM."""
    ref = {
        "base-image": LayerRef.of_base(m.slug),
        "desktop": LayerRef.of_desktop("ubuntu", m.slug),
        "agent": LayerRef.of_agent("ubuntu", "none", m.slug),
        "connector": LayerRef.of_tag(Tag("cc", "none", m.slug)),
    }[m.kind]
    return {name for name, _ in build_hooks._bind(ref).build_args}


def _rel(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


@pytest.mark.parametrize("line", [
    "curl -fsSL https://example.com/v1.5.2/x.tgz",
    "deb=kasmvncserver_noble_1.5.2_amd64.deb",
    "pkg==0.1.5rc1",
    'sha="' + "ab" * 32 + '"',
    "https://dl.example.com/1.5.13-5999302598852608/linux-x64/cli.tar.gz",
])
def test_pin_shapes_match(line):
    assert pin_shapes(line)


@pytest.mark.parametrize("line", [
    "# since 1.5.2",
    "RUN true  # since 1.5.2",
    "ARG BASE_IMAGE=ubuntu:24.04",
    "pkg==${VERSION} --hash=sha256:${PKG_SHA256}",
    "AG_UPDATER_API=https://antigravity-ide-auto-updater-974169037036.us-central1.run.app",
    "AGY_RELEASE_OFF=http://127.0.0.1:9",
    'os="${os#*:}"',
])
def test_pin_shapes_skip(line):
    assert pin_shapes(line) == []


@pytest.mark.parametrize("m", _MANIFESTS, ids=lambda m: m.slug)
def test_no_manifest_value_is_repeated_in_a_build_input(m):
    values = ([m.version] if m.version else []) + [v for _, v in m.build_args]
    found = [
        f"{_rel(path)}:{n}: {value}"
        for path, lines in _build_inputs(m).items()
        for n, line in enumerate(lines, 1)
        for value in values
        if value in line
    ]
    assert not found, (
        f"{m.slug}: values its manifest declares are also written in its "
        "build inputs; read the build arg instead:\n" + "\n".join(found)
    )


@pytest.mark.parametrize("m", _MANIFESTS, ids=lambda m: m.slug)
def test_no_build_input_carries_a_pin_shaped_literal(m):
    found = [
        f"{_rel(path)}:{n}: {hit}"
        for path, lines in _build_inputs(m).items()
        for n, line in enumerate(lines, 1)
        for hit in pin_shapes(line)
    ]
    assert not found, (
        f"{m.slug}: pin-shaped literals outside the manifest; move each to "
        "[build].version or [build.args]:\n" + "\n".join(found)
    )


@pytest.mark.parametrize("m", _MANIFESTS, ids=lambda m: m.slug)
def test_the_args_after_from_are_the_passed_ones(m):
    lines = _build_inputs(m)[m.dockerfile_path]
    first_from = next(i for i, line in enumerate(lines) if _FROM.match(line))
    declared = {}
    for line in lines[first_from:]:
        if (a := _ARG.match(line)):
            declared[a[1]] = a[2]
    assert set(declared) == _passed_args(m), (
        f"{m.slug}: the Dockerfile declares {sorted(declared)} after FROM; "
        f"the manifest passes {sorted(_passed_args(m))}"
    )
    defaulted = sorted(name for name, default in declared.items() if default)
    assert not defaulted, (
        f"{m.slug}: {defaulted} carry a default; a pin's value belongs in "
        "the manifest only"
    )


@pytest.mark.parametrize("m", _MANIFESTS, ids=lambda m: m.slug)
def test_every_passed_arg_is_read(m):
    code = [
        line
        for lines in _build_inputs(m).values()
        for line in lines
        if not _ARG.match(line)
    ]
    unread = sorted(
        name for name in _passed_args(m)
        if not any(re.search(rf"\$\{{?{name}\b", line) for line in code)
    )
    assert not unread, f"{m.slug}: nothing reads {unread}"
