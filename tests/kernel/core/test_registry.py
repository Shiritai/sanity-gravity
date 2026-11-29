"""Tag constraints of ``core/registry.py``: which dimension combinations
resolve and how the registries project them.
"""
from __future__ import annotations

import pytest

from sanity_gravity.core.registry import (
    AGENTS,
    CONNECTORS,
    DESKTOPS,
    VALID_TAGS,
    get_registry,
    resolve_tag,
)


class TestDimensionConstraints:
    """Tests for dimension-based tag constraint filtering."""

    def test_valid_tags_count(self):
        """At least 11 valid combinations."""
        assert len(VALID_TAGS) >= 11

    def test_bs_agent_removed(self):
        """bs (base) agent should not exist."""
        assert "bs" not in AGENTS

    def test_ag_requires_gui_desktop(self):
        """ag (antigravity) must have a GUI desktop."""
        with pytest.raises(ValueError, match="requires a GUI desktop"):
            resolve_tag("ag-none-ssh")

    def test_gui_connector_requires_gui_desktop(self):
        """kasm/vnc connectors must have a GUI desktop."""
        for connector in ["kasm", "vnc"]:
            with pytest.raises(ValueError, match="requires a GUI desktop"):
                resolve_tag(f"gc-none-{connector}")

    def test_headless_cli_agents_valid(self):
        """gc and cc can run headless with SSH."""
        for agent in ["gc", "cc"]:
            parsed = resolve_tag(f"{agent}-none-ssh")
            assert parsed.agent == agent
            assert parsed.desktop == "none"
            assert parsed.connector == "ssh"

    def test_all_ag_tags_have_gui_desktop(self):
        """ag (Antigravity IDE) requires a display, so every ag tag pairs
        it with a GUI desktop - three of them now, never the headless one."""
        ag_tags = [t for t in VALID_TAGS if resolve_tag(t).agent == "ag"]
        assert len(ag_tags) == 9 * len(get_registry().base_images)
        for tag in ag_tags:
            assert DESKTOPS[resolve_tag(tag).desktop]["has_gui"]

    def test_no_headless_gui_connector_in_valid_tags(self):
        """No *-none-kasm/vnc should appear in VALID_TAGS."""
        from sanity_gravity.domain.tags import Tag

        for tag in VALID_TAGS:
            t = Tag.parse(tag)
            if t.desktop == "none":
                assert t.connector == "ssh", f"Invalid combo in VALID_TAGS: {tag}"

    def test_registry_attributes(self):
        """Registries should have correct attribute structure."""
        for info in AGENTS.values():
            assert "name" in info
            assert "requires_gui" in info
        for info in CONNECTORS.values():
            assert "name" in info
            assert "requires_gui" in info
        for info in DESKTOPS.values():
            assert "name" in info
            assert "has_gui" in info

    def test_unknown_agent_rejected(self):
        with pytest.raises(ValueError, match="Unknown agent"):
            resolve_tag("bs-xfce-ssh")

    def test_invalid_format_rejected(self):
        with pytest.raises(ValueError, match="Invalid tag format"):
            resolve_tag("ag-xfce")
        with pytest.raises(ValueError, match="Invalid tag format"):
            resolve_tag("ag-xfce-kasm-ubuntu-extra")
