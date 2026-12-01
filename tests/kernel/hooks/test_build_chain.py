"""The FROM-chained layer structure that ``hooks/build.py`` binds to
Dockerfiles.
"""
from __future__ import annotations

import os

from sanity_gravity.core.registry import CONNECTORS, VALID_TAGS
from sanity_gravity.domain.layers import LayerRef
from sanity_gravity.domain.tags import Tag
from sanity_gravity.hooks.build import _bind
from sanity_gravity.plugins.registry import default_registry
from sanity_gravity.verbs.build import generate_intermediates
from tests.support import REPO_ROOT as _REPO_ROOT


class TestLayeredBuildSystem:
    """Tests for the FROM-chained layered build structure.

    Asserts identity (LayerRef), not plan shape: the rendered command
    sequences are pinned by the golden master (test_build_golden.py)."""

    def test_chain_is_base_desktop_agent_connector(self):
        ref = LayerRef.of_tag(Tag.parse("gc-none-ssh"))
        assert ref.ancestors == (
            LayerRef.of_base("ubuntu"),
            LayerRef.of_desktop("ubuntu", "none"),
            LayerRef.of_agent("ubuntu", "none", "gc"),
        )

    def test_parent_rule(self):
        assert LayerRef.of_tag(Tag.parse("ag-xfce-kasm")).parent == \
            LayerRef.of_agent("ubuntu", "xfce", "ag")
        assert LayerRef.of_tag(Tag.parse("cc-xfce-vnc")).parent == \
            LayerRef.of_agent("ubuntu", "xfce", "cc")

    def test_shared_intermediates(self):
        """Two connectors on the same agent-desktop share their parent."""
        assert LayerRef.of_tag(Tag.parse("ag-xfce-kasm")).parent == \
            LayerRef.of_tag(Tag.parse("ag-xfce-vnc")).parent

    def test_generate_intermediates(self):
        intermediates = generate_intermediates()
        assert "_ubuntu" in intermediates
        assert "_ubuntu-xfce" in intermediates
        assert "_ubuntu-none" in intermediates
        assert "_ubuntu-xfce-ag" in intermediates
        assert "_ubuntu-xfce-cc" in intermediates
        # gc is tier=deprecated: its intermediates leave the automatic
        # enumeration (explicit ``build gc-*`` still resolves the chain).
        assert "_ubuntu-none-gc" not in intermediates
        for name in intermediates:
            assert name.startswith("_"), f"Non-intermediate in list: {name}"

    def test_intermediates_count(self):
        """At least 8 intermediates."""
        assert len(generate_intermediates()) >= 8

    def test_build_chain_dockerfiles_exist(self):
        """Every layer of every valid tag binds to an existing Dockerfile."""
        for tag in VALID_TAGS:
            ref = LayerRef.of_tag(Tag.parse(tag))
            for layer in (*ref.ancestors, ref):
                dockerfile = _bind(layer).dockerfile
                assert os.path.exists(dockerfile), \
                    f"Missing: {dockerfile} (for {tag})"

    def test_layer_dockerfiles_have_from(self):
        """Every registered plugin's Dockerfile takes ARG BASE_IMAGE and
        builds FROM it; walked via manifests, since a base-image
        Dockerfile lives outside its plugin dir."""
        for m in default_registry().all_manifests():
            path = m.dockerfile_path
            content = path.read_text()
            assert "ARG BASE_IMAGE" in content, f"Missing ARG BASE_IMAGE in {path}"
            assert "FROM ${BASE_IMAGE}" in content, f"Missing FROM in {path}"

    def test_rd_connector_removed(self):
        """rd connector should not exist."""
        assert "rd" not in CONNECTORS
        rd_dir = _REPO_ROOT / "plugins" / "connectors" / "rd"
        assert not rd_dir.exists()
