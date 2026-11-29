"""Which tags a PR's changed paths call for.

The PR pipeline cannot skip a docs-only change with a trigger filter: a
workflow skipped by ``paths-ignore`` reports none of its checks, so the
required ones stay Pending forever, while a job skipped by ``if:``
reports Success. CI's setup job therefore runs ``git diff`` and asks
this module which official tags the change reaches, and the answer
gates the verify jobs, not the trigger.

Each changed path maps to one rule; the PR builds the union:

    plugins/<kind>/<slug>/, tests/plugins/<kind>/<slug>/
                               the candidates containing that plugin
    docs-only paths, tests/guards/
                               nothing: no build or image test reads them
    a kernel test file         the candidates its image tests run on,
                               read from collection (KernelNeeds)
    anything else              every candidate: an unknown path costs a
                               redundant build, never a missed one

Pure on purpose: paths in, answer out, so the rule is unit-tested with
no git, no repo and no runner.
"""
from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from sanity_gravity.core.registry import resolve_tag
from sanity_gravity.domain.tags import Tag
from sanity_gravity.plugins.manifest import KIND_DIRS

#: Paths no image build or integration test reads, in GitHub's filter
#: syntax (``*`` stops at ``/``, ``**`` does not) so that ci-release.yml's
#: ``paths-ignore`` can be checked against this tuple verbatim.
DOCS_ONLY_PATTERNS = (
    "README.md",
    "README_*.md",
    "CONTRIBUTING.md",
    "LICENSE",
    "SECURITY.md",
    "assets/**",
    "docs/**",
)

#: The repo's own rules: they read source and workflows, never an image.
_GUARDS = "tests/guards/"

#: Test modules of the kernel. tests/unit and tests/integration hold them
#: until they move into tests/kernel/<layer>/. Anything else in those
#: directories (``__init__.py``, a shared helper) is "anything else".
_KERNEL_TEST = re.compile(r"tests/(?:unit|integration|kernel)/(?:[^/]+/)*test_[^/]*\.py")

#: A path inside one plugin's directory, or inside its test directory.
_PLUGIN_PATH = re.compile(r"(?:tests/)?plugins/(?P<kind_dir>[^/]+)/(?P<slug>[^/]+)/.+")

_KINDS = {kind_dir: kind for kind, kind_dir in KIND_DIRS.items()}


def _glob(pattern: str) -> re.Pattern[str]:
    parts = re.split(r"(\*\*|\*)", pattern)
    return re.compile("".join(
        ".*" if part == "**" else "[^/]*" if part == "*" else re.escape(part)
        for part in parts
    ))


_DOCS_ONLY = tuple(_glob(p) for p in DOCS_ONLY_PATTERNS)


def _is_docs_only(path: str) -> bool:
    return any(rx.fullmatch(path) for rx in _DOCS_ONLY)


def is_kernel_test(path: str) -> bool:
    """Whether ``path`` is a kernel test module, whose collected markers
    decide what it builds."""
    return _KERNEL_TEST.fullmatch(path) is not None


@dataclass(frozen=True)
class KernelNeeds:
    """What one changed kernel test file asks of the verify job, read
    from its collected markers with the candidates as target tags."""

    #: Candidates its image tests run on.
    tags: frozenset[Tag] = frozenset()
    #: It has a test only the verify job runs that needs no image: one
    #: needing just the daemon, or one that changes the host.
    verify: bool = False


def _contains(tag: Tag, kind: str, slug: str) -> bool:
    parts = {
        "agent": tag.agent,
        "desktop": tag.desktop,
        "connector": tag.connector,
        "base-image": tag.base,
    }
    return parts[kind] == slug


def _reached(path: str, candidates: Sequence[Tag], kernel: Mapping[str, KernelNeeds]) -> set[Tag]:
    if _is_docs_only(path) or path.startswith(_GUARDS):
        return set()
    if is_kernel_test(path):
        # A missing entry is a bug in the caller, not "needs nothing".
        return set(kernel[path].tags)
    match = _PLUGIN_PATH.fullmatch(path)
    if match and match["kind_dir"] in _KINDS:
        kind = _KINDS[match["kind_dir"]]
        return {c for c in candidates if _contains(c, kind, match["slug"])}
    return set(candidates)


def tags_to_build(
    paths: Iterable[str],
    candidates: Sequence[Tag],
    kernel: Mapping[str, KernelNeeds],
) -> tuple[Tag, ...]:
    """The candidates the changed ``paths`` reach, in candidate order.

    No paths at all reads as "unknown", not as "nothing changed": a wrong
    diff range must cost a redundant build, never a PR whose images were
    not built.
    """
    paths = list(paths)
    if not paths:
        return tuple(candidates)
    reached: set[Tag] = set()
    for path in paths:
        reached |= _reached(path, candidates, kernel)
    return tuple(c for c in candidates if c in reached)


def verify_runs(
    paths: Iterable[str],
    tags: Sequence[Tag],
    kernel: Mapping[str, KernelNeeds],
) -> bool:
    """Whether the verify job runs: it has tags to build, or a changed
    kernel test file has a test only that job runs."""
    return bool(tags) or any(kernel[p].verify for p in paths if is_kernel_test(p))


def _main(argv: Sequence[str]) -> None:
    # CI entry point, changed paths on stdin one per line (git diff
    # --name-only):
    #   kernel-tests                -> the kernel test files among them
    #   build CANDIDATES [KERNEL]   -> tags_json=<JSON list>, verify=<bool>
    # CANDIDATES is a JSON list of tags, KERNEL the JSON tests/collect.py
    # prints for the kernel test files.
    changed = [line.rstrip("\r\n") for line in sys.stdin]
    changed = [path for path in changed if path]
    if argv[0] == "kernel-tests":
        for path in changed:
            if is_kernel_test(path):
                print(path)
        return
    candidates = [resolve_tag(t) for t in json.loads(argv[1])]
    kernel = {
        path: KernelNeeds(frozenset(resolve_tag(t) for t in needs["tags"]), needs["verify"])
        for path, needs in json.loads(argv[2] if len(argv) > 2 else "{}").items()
    }
    tags = tags_to_build(changed, candidates, kernel)
    print(f"tags_json={json.dumps([str(t) for t in tags])}")
    print(f"verify={'true' if verify_runs(changed, tags, kernel) else 'false'}")


if __name__ == "__main__":
    _main(sys.argv[1:])
