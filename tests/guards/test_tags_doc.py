"""docs/tags.md shows the versions the manifests pin, and nothing else.

A version written in prose is a second copy that a bump leaves behind.
The Agents and Connectors tables carry a Version column and the Bases
table the upstream image; each cell must be what the manifest says, so a
bump edits the manifest and this test points at the cell to follow it.
"""
from __future__ import annotations

import pytest

from sanity_gravity.plugins.registry import PluginRegistry
from tests.support import REPO_ROOT

_TAGS_DOC = REPO_ROOT / "docs" / "tags.md"

#: (section heading, manifest kind, column checked).
_TABLES = (
    ("### Agents", "agent", "Version"),
    ("### Connectors", "connector", "Version"),
    ("### Bases", "base-image", "Upstream (digest-pinned)"),
)


def _table(heading: str) -> list[dict[str, str]]:
    """The first markdown table under ``heading``, one dict per row."""
    lines = _TAGS_DOC.read_text(encoding="utf-8").splitlines()
    start = lines.index(heading)
    rows = []
    for line in lines[start + 1:]:
        if line.startswith("#"):
            break
        if line.startswith("|"):
            rows.append([c.strip() for c in line.strip("|").split("|")])
        elif rows:
            break
    header, _rule, *body = rows
    return [dict(zip(header, row)) for row in body]


@pytest.mark.parametrize("heading, kind, column", _TABLES,
                         ids=[t[0].lstrip("# ") for t in _TABLES])
def test_the_table_shows_each_manifest_version(heading, kind, column):
    reg = PluginRegistry.from_dir(REPO_ROOT / "plugins")
    expected = {
        slug: reg.get(kind, slug).display_version or "unpinned"
        for slug in reg.all_slugs(kind)
    }
    shown = {row["Slug"].strip("`"): row[column].strip("`")
             for row in _table(heading)}
    assert shown == expected, (
        f"docs/tags.md {heading} {column!r} column differs from the "
        "manifests; the manifest is the source"
    )
