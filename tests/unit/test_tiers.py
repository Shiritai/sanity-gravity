"""Tests for the plugin tier policy (official / community / deprecated).

Tier semantics:

- ``official``   - included in the CI build/verify and release publish
  matrix (the status quo for undeclared manifests).
- ``community``  - tag is valid and locally buildable, but absent from
  every CI matrix and never published to GHCR.
- ``deprecated`` - tag still parses (lifecycle/clean/status keep working
  for existing containers); local build/up print a warning but proceed;
  absent from every CI matrix.

CI enumerates its matrices from a single source (``sanity-cli list
--json`` for the publish/scan/test matrices, ``sanity-cli build all``
for the build set), so the filter is pinned at that source:
``PluginRegistry.valid_tags(tiers=...)`` feeding ``OFFICIAL_TAGS``.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from sanity_gravity.domain.tags import DEFAULT_BASE, Tag
from sanity_gravity.plugins.registry import PluginRegistry
from tests.support import REPO_ROOT as _REPO_ROOT


def _write_manifest(
    slug_dir: Path,
    slug: str,
    kind: str,
    tier: str | None = None,
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
) -> None:
    slug_dir.mkdir(parents=True, exist_ok=True)
    tier_line = f'tier = "{tier}"\n' if tier else ""
    provides_toml = ", ".join(f'"{c}"' for c in provides)
    requires_toml = ", ".join(f'"{c}"' for c in requires)
    (slug_dir / "manifest.toml").write_text(
        f'[plugin]\nslug = "{slug}"\nname = "{slug}"\n'
        f'kind = "{kind}"\napi_version = "1"\n{tier_line}'
        f"[capabilities]\nprovides = [{provides_toml}]\n"
        f"requires = [{requires_toml}]\n"
        f'[build]\ndockerfile = "Dockerfile"\n'
    )
    (slug_dir / "Dockerfile").write_text("FROM scratch\n")


def _write_base(plugins: Path, slug: str, tier: str = "official") -> None:
    """A base-image plugin; the default base is the grammar's, so a
    three-segment tag resolves against the tree."""
    default = "default = true\n" if slug == DEFAULT_BASE else ""
    slug_dir = plugins / "base-images" / slug
    slug_dir.mkdir(parents=True)
    (slug_dir / "manifest.toml").write_text(
        f'[plugin]\nslug = "{slug}"\nname = "{slug}"\nkind = "base-image"\n'
        f'api_version = "1"\ntier = "{tier}"\n{default}'
        f'[build]\ndockerfile = "Dockerfile"\n'
        f'version = "{slug}:1@sha256:{"0" * 64}"\n'
    )
    (slug_dir / "Dockerfile").write_text("FROM scratch\n")


@pytest.fixture
def tiered_registry(tmp_path) -> PluginRegistry:
    """Two agents (official + deprecated), one community connector, and
    a community base beside the default one."""
    _write_base(tmp_path, DEFAULT_BASE)
    _write_base(tmp_path, "cb", tier="community")
    _write_manifest(tmp_path / "agents" / "aa", "aa", "agent")
    _write_manifest(tmp_path / "agents" / "dd", "dd", "agent", tier="deprecated")
    _write_manifest(tmp_path / "desktops" / "none", "none", "desktop")
    _write_manifest(tmp_path / "connectors" / "ssh", "ssh", "connector")
    _write_manifest(
        tmp_path / "connectors" / "co", "co", "connector", tier="community"
    )
    return PluginRegistry.from_dir(tmp_path)


# ---------------------------------------------------------------------------
# Registry: tag tier resolution.
# ---------------------------------------------------------------------------


class TestTagTier:
    def test_all_official_plugins_yield_official_tag(self, tiered_registry):
        assert tiered_registry.tag_tier(Tag("aa", "none", "ssh")) == "official"

    def test_deprecated_plugin_taints_the_tag(self, tiered_registry):
        assert tiered_registry.tag_tier(Tag("dd", "none", "ssh")) == "deprecated"

    def test_community_plugin_taints_the_tag(self, tiered_registry):
        assert tiered_registry.tag_tier(Tag("aa", "none", "co")) == "community"

    def test_deprecated_outranks_community(self, tiered_registry):
        """The most restrictive tier across the plugins wins."""
        assert tiered_registry.tag_tier(Tag("dd", "none", "co")) == "deprecated"

    def test_community_base_taints_the_tag(self, tiered_registry):
        """The base is in every image, so it counts like any other plugin."""
        assert tiered_registry.tag_tier(Tag("aa", "none", "ssh", "cb")) == "community"


# ---------------------------------------------------------------------------
# Registry: enumeration filter.
# ---------------------------------------------------------------------------


class TestValidTagsTierFilter:
    def test_default_includes_all_tiers(self, tiered_registry):
        """Lifecycle/clean/status resolve tags via the unfiltered view, so
        deprecated tags must stay enumerable by default."""
        tags = tiered_registry.valid_tags()
        assert Tag("dd", "none", "ssh") in tags
        assert Tag("aa", "none", "co") in tags
        assert Tag("aa", "none", "ssh", "cb") in tags

    def test_the_default_base_tags_lead_as_one_block(self, tiered_registry):
        """'cb' is listed before the default base, yet the default's tags
        lead: adding a base never reorders the tags users already write."""
        bases = [t.base for t in tiered_registry.valid_tags()]
        n = bases.count(DEFAULT_BASE)
        assert 0 < n < len(bases)
        assert bases == [DEFAULT_BASE] * n + ["cb"] * (len(bases) - n)

    def test_official_filter_excludes_community_and_deprecated(
        self, tiered_registry
    ):
        tags = tiered_registry.valid_tags(tiers=("official",))
        assert tags == [Tag("aa", "none", "ssh")]

    def test_filter_can_admit_multiple_tiers(self, tiered_registry):
        tags = tiered_registry.valid_tags(tiers=("official", "community"))
        assert Tag("aa", "none", "ssh") in tags
        assert Tag("aa", "none", "co") in tags
        assert Tag("dd", "none", "ssh") not in tags


# ---------------------------------------------------------------------------
# CLI projections: OFFICIAL_TAGS / list --json.
# ---------------------------------------------------------------------------


class TestCliEnumeration:
    def test_official_tags_subset_of_valid_tags(self):
        from sanity_gravity.core.registry import OFFICIAL_TAGS, VALID_TAGS

        assert set(OFFICIAL_TAGS) <= set(VALID_TAGS)

    def test_gc_tags_left_the_matrix_but_stay_valid(self):
        """gc (Gemini CLI) is deprecated: every gc-* tag leaves the
        CI/publish matrix while remaining parseable for lifecycle."""
        from sanity_gravity.core.registry import (
            OFFICIAL_TAGS,
            VALID_TAGS,
            resolve_tag,
            tag_tier,
        )

        gc_tags = [t for t in VALID_TAGS if resolve_tag(t).agent == "gc"]
        # Derived from the tier filter rather than counted: gc is the only
        # deprecated plugin, so every desktop that lands widens both sides
        # at once and no literal can quietly stop matching the tree.
        deprecated = [
            t for t in VALID_TAGS if tag_tier(resolve_tag(t)) == "deprecated"
        ]
        assert gc_tags and sorted(gc_tags) == sorted(deprecated)
        assert not any(resolve_tag(t).agent == "gc" for t in OFFICIAL_TAGS)
        # Everything else is untouched by gc's retirement. Named by
        # tier, not by slug: gc is no longer the only non-official agent.
        non_official = {
            t for t in VALID_TAGS if tag_tier(resolve_tag(t)) != "official"
        }
        assert set(gc_tags) <= non_official
        assert set(VALID_TAGS) - non_official == set(OFFICIAL_TAGS)
        for t in gc_tags:
            assert tag_tier(resolve_tag(t)) == "deprecated"
            resolve_tag(t)  # must not raise

    def test_list_json_emits_official_tags_only(self, capsys):
        """``list --json`` is the CI matrix source; it must enumerate the
        official tier only."""
        from sanity_gravity.verbs import status as status_mod

        with patch.object(status_mod, "OFFICIAL_TAGS", ["aa-none-ssh"]), \
             patch.object(
                 status_mod, "VALID_TAG_VALUES",
                 (Tag.parse("aa-none-ssh"), Tag.parse("dd-none-ssh")),
             ):
            status_mod.list_variants(argparse.Namespace(json_output=True))
        assert json.loads(capsys.readouterr().out) == ["aa-none-ssh"]

    def test_list_human_output_marks_non_official_tags(self, capsys):
        from sanity_gravity.verbs import status as status_mod

        def fake_tier(tag):
            return {"dd-none-ssh": "deprecated", "co-none-ssh": "community"}.get(
                tag, "official"
            )

        with patch.object(
                 status_mod, "VALID_TAG_VALUES",
                 ["aa-none-ssh", "dd-none-ssh", "co-none-ssh"],
             ), \
             patch.object(status_mod, "tag_tier", side_effect=fake_tier):
            status_mod.list_variants(argparse.Namespace(json_output=False))
        out = capsys.readouterr().out
        assert "deprecated" in out
        assert "community" in out

    def test_list_human_output_names_the_bases(self, capsys):
        """The matrix lists every base and the tag format shows where
        it goes, so a ``-debian`` tag in the list below is explained."""
        from sanity_gravity.verbs import status as status_mod

        status_mod.list_variants(argparse.Namespace(json_output=False))
        out = capsys.readouterr().out
        assert "Bases:" in out
        assert "{agent}-{desktop}-{connector}[-{base}]" in out
        for m in status_mod.get_registry().base_images.values():
            assert m.name in out

    def test_display_version_shows_a_base_ref_up_to_its_digest(self, tiered_registry):
        base = tiered_registry.base_images[DEFAULT_BASE]
        assert base.version == f"{DEFAULT_BASE}:1@sha256:{'0' * 64}"
        assert base.display_version == f"{DEFAULT_BASE}:1"

    def test_display_version_is_the_version_or_none(self, tiered_registry):
        from dataclasses import replace

        aa = tiered_registry.agents["aa"]
        assert aa.display_version is None
        assert replace(aa, version="1.2.3").display_version == "1.2.3"

    def test_list_human_output_shows_each_version(self, capsys):
        """The upstream version follows the name, read from the
        manifest; a plugin that pins none says so instead of showing
        nothing."""
        import re

        from sanity_gravity.verbs import status as status_mod

        status_mod.list_variants(argparse.Namespace(json_output=False))
        out = re.sub(r"\x1b\[[0-9;]*m", "", capsys.readouterr().out)
        reg = status_mod.get_registry()
        ag, ubuntu = reg.agents["ag"], reg.base_images["ubuntu"]
        assert f"    ag = antigravity {ag.version} (requires GUI)\n" in out
        assert f"    ubuntu = Ubuntu 24.04 {ubuntu.display_version} (default)\n" in out
        for m in (*reg.agents.values(), *reg.connectors.values(),
                  *reg.base_images.values()):
            shown = m.display_version or "(unpinned)"
            assert f"    {m.slug} = {m.name} {shown}" in out

    def test_plugins_list_shows_the_version_field(self, capsys):
        """``version=<value>`` exactly as the manifest writes it, a
        base's digest included; nothing for a plugin that pins none."""
        import re

        from sanity_gravity.verbs import status as status_mod

        status_mod.plugins_list(argparse.Namespace())
        out = re.sub(r"\x1b\[[0-9;]*m", "", capsys.readouterr().out)
        lines = {line.split(" = ")[0].strip(): line for line in out.splitlines()
                 if " = " in line}
        for m in status_mod.get_registry().all_manifests():
            if m.version:
                assert f"  version={m.version} " in lines[m.slug]
            else:
                assert "version=" not in lines[m.slug]


# ---------------------------------------------------------------------------
# Build enumeration: ``build all`` follows the official set.
# ---------------------------------------------------------------------------


def _layer_name(node):
    """Rendered layer name of a PlanNode, via the one grammar owner."""
    from sanity_gravity.domain.naming import Naming

    return Naming.layer(node.layer)


class TestBuildAllTierFilter:
    def _run_build_all(self):
        from sanity_gravity.core.eventbus import EventBus
        from sanity_gravity.core.orchestrator import (
            _BUILD_PHASES,
            BuildContext,
            Orchestrator,
        )
        from sanity_gravity.core.reporter import Reporter
        from sanity_gravity.hooks.build import register_builtin_build_hooks

        bus = EventBus()
        register_builtin_build_hooks(bus)
        ctx = BuildContext(
            reporter=Reporter(sinks=[], run_id="test"),
            dry_run=True,
            targets=["all"],
        )
        Orchestrator(bus, ctx.reporter).run(_BUILD_PHASES, ctx)
        return ctx

    def test_build_all_plans_only_official_tags(self, monkeypatch):
        import sanity_gravity.hooks.build as build_hooks

        monkeypatch.setattr(build_hooks, "OFFICIAL_TAG_VALUES",
                            (Tag.parse("cc-none-ssh"),))
        ctx = self._run_build_all()
        planned = [_layer_name(node) for node in ctx.plan]
        # Finals restricted to the official set; intermediates follow.
        assert [n for n in planned if not n.startswith("_")] == ["cc-none-ssh"]
        assert set(n for n in planned if n.startswith("_")) == {
            "_ubuntu", "_ubuntu-none", "_ubuntu-none-cc",
        }

    def test_build_all_finals_match_official_tags(self):
        from sanity_gravity.core.registry import OFFICIAL_TAGS

        ctx = self._run_build_all()
        finals = [
            _layer_name(node) for node in ctx.plan
            if not _layer_name(node).startswith("_")
        ]
        assert finals == list(OFFICIAL_TAGS)


# ---------------------------------------------------------------------------
# Deprecation warnings on local build / up (warn, never block).
# ---------------------------------------------------------------------------


class TestDeprecationWarnings:
    def test_build_explicit_deprecated_target_warns_but_proceeds(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.chdir(_REPO_ROOT)
        from sanity_gravity.core.reporter import Reporter
        from sanity_gravity.verbs import build as build_mod

        args = argparse.Namespace(
            no_cache=False,
            list_intermediates=False,
            variant=["cc-none-ssh"],
            dry_run=True,
            json_output=False,
            # The executor appends every planned action to
            # <base_dir>/<run_id>/actions.jsonl even in dry-run; the
            # default base is the developer's ~/.cache.
            reporter=Reporter(sinks=[], run_id="test", base_dir=tmp_path / "runs"),
        )
        with patch("sanity_gravity.core.registry.tag_tier",
                   return_value="deprecated"), \
             patch.object(build_mod, "print_warning") as warn:
            build_mod.build(args)  # must not raise / exit
        assert warn.called
        assert "deprecated" in warn.call_args[0][0]

    def _up_args(self, tmp_path, reporter):
        return argparse.Namespace(
            variant="cc-none-ssh",
            skip_check=True,
            workspace=str(tmp_path / "ws"),
            name="proj-test",
            ssh_port="2222", kasm_port="8444",
            vnc_port="5901", novnc_port="6901",
            password="pw", cpus=None, memory=None, image=None,
            reporter=reporter,
            dry_run=True,
        )

    def test_up_deprecated_tag_warns_but_proceeds(self, tmp_path, monkeypatch,
                                                  fake_proc):
        monkeypatch.chdir(tmp_path)
        from sanity_gravity.core.reporter import build_default_reporter
        from sanity_gravity.verbs import up as up_mod

        # The git-compose hook asks ProxyManager whether the proxy unit
        # is enabled, which really shelled out to the HOST's systemd --
        # so this test's outcome depended on the machine it ran on.
        fake_proc.script("systemctl", stdout="disabled")
        reporter = build_default_reporter(
            log_format="text", base=tmp_path / "runs"
        )
        try:
            with patch("sanity_gravity.core.registry.tag_tier",
                       return_value="deprecated"), \
                 patch.object(up_mod, "print_warning") as warn, \
                 patch("sanity_gravity.verbs.up.get_uid_gid_user",
                       return_value=(1000, 1000, "u")):
                up_mod.up(self._up_args(tmp_path, reporter))
        finally:
            reporter.close()
        deprecation_calls = [
            c for c in warn.call_args_list if "deprecated" in c[0][0]
        ]
        assert deprecation_calls, "up must warn about a deprecated tag"

    def test_up_community_tag_is_quiet(self, tmp_path, monkeypatch, fake_proc):
        """Community tags build/up without noise; only deprecated warns."""
        monkeypatch.chdir(tmp_path)
        from sanity_gravity.core.reporter import build_default_reporter
        from sanity_gravity.verbs import up as up_mod

        fake_proc.script("systemctl", stdout="disabled")
        reporter = build_default_reporter(
            log_format="text", base=tmp_path / "runs"
        )
        try:
            with patch("sanity_gravity.core.registry.tag_tier",
                       return_value="community"), \
                 patch.object(up_mod, "print_warning") as warn, \
                 patch("sanity_gravity.verbs.up.get_uid_gid_user",
                       return_value=(1000, 1000, "u")):
                up_mod.up(self._up_args(tmp_path, reporter))
        finally:
            reporter.close()
        assert not any(
            "deprecated" in c[0][0] for c in warn.call_args_list
        )


# ---------------------------------------------------------------------------
# Registry projection: values, not just keys.
#
# Mutation testing showed these unguarded: the list/status payload asserted
# only that "requires_gui" was PRESENT, so rewriting the capability probe to
# a constant survived; DEFAULT_TAG had no test at all, so changing what a
# bare `sanity-cli build` builds turned nothing red.
# ---------------------------------------------------------------------------


def test_default_tag_is_pinned():
    """DEFAULT_TAG decides what a bare `build` / `up` acts on and is
    printed as 'Default:' by `list`; changing it is a user-visible
    change, not an implementation detail."""
    from sanity_gravity.core.registry import DEFAULT_TAG, VALID_TAGS

    assert DEFAULT_TAG == "ag-xfce-kasm"
    assert DEFAULT_TAG in VALID_TAGS


def test_legacy_dim_dicts_projects_capabilities_not_just_keys():
    """requires_gui/has_gui are derived from the capability lists; a
    test that only checks the key exists cannot see the derivation
    collapse to a constant."""
    from sanity_gravity.core.registry import AGENTS, CONNECTORS, DESKTOPS

    agents, connectors, desktops = AGENTS, CONNECTORS, DESKTOPS

    # ag needs a display, cc does not - the flag must discriminate.
    assert agents["ag"]["requires_gui"] is True
    assert agents["cc"]["requires_gui"] is False
    # xfce provides a display, none does not.
    assert desktops["xfce"]["has_gui"] is True
    assert desktops["none"]["has_gui"] is False
    # kasm is a GUI connector, ssh is not.
    assert connectors["kasm"]["requires_gui"] is True
    assert connectors["ssh"]["requires_gui"] is False
    # name and tier are carried through verbatim.
    assert agents["ag"]["name"] and isinstance(agents["ag"]["name"], str)
    assert agents["gc"]["tier"] == "deprecated"
    assert agents["ag"]["tier"] == "official"


def test_deprecation_warning_text_and_none_for_other_tiers():
    from sanity_gravity.core.registry import deprecation_warning, resolve_tag

    assert deprecation_warning(resolve_tag("ag-xfce-kasm")) is None
    msg = deprecation_warning(resolve_tag("gc-xfce-kasm"))
    assert msg is not None
    assert "deprecated plugin" in msg
    assert "excluded from CI" in msg
    assert "no longer published to GHCR" in msg
