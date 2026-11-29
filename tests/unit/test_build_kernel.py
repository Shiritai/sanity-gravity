"""The build kernel: phases, plan construction, action enqueueing, dry-run.

Every test runs the real BUILD phase loop with the builtin hooks; the
executor is stubbed so no ``docker build`` ever fires. ``_run_build``
owns the ceremony (bus, hooks, context, orchestrator); each test states
only its request and its assertion.
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from sanity_gravity.core.eventbus import EventBus
from sanity_gravity.core.orchestrator import (
    _BUILD_PHASES,
    BuildContext,
    Orchestrator,
)
from sanity_gravity.core.reporter import Reporter
from sanity_gravity.domain.layers import LayerRef
from sanity_gravity.domain.phase import Phase
from sanity_gravity.domain.tags import Tag
from sanity_gravity.effects.actions import RunSubprocess
from sanity_gravity.hooks.build import register_builtin_build_hooks


class _Capture:
    """Executor stand-in that records enqueued actions verbatim."""

    def __init__(self) -> None:
        self.actions: list = []

    def drain(self, actions, phase=None) -> None:
        self.actions.extend(actions)


def _run_build(targets=(), *, executor=None, **ctx_kw):
    """BUILD phases end to end."""
    bus = EventBus()
    register_builtin_build_hooks(bus)
    ctx_kw.setdefault("dry_run", True)
    ctx = BuildContext(
        targets=list(targets), reporter=Reporter(sinks=[], run_id="test"),
        **ctx_kw,
    )
    Orchestrator(bus, ctx.reporter, executor=executor).run(_BUILD_PHASES, ctx)
    return ctx


def _layers(ctx) -> list[LayerRef]:
    return [node.layer for node in ctx.plan]


def test_build_phase_sequence_runs_in_order():
    bus = EventBus()
    fired: list[Phase] = []
    for ph in _BUILD_PHASES:
        bus.subscribe(ph, lambda ctx, p=ph: fired.append(p))
    ctx = BuildContext(targets=["cc-none-ssh"], reporter=Reporter(sinks=[], run_id="t"))
    Orchestrator(bus, ctx.reporter).run(_BUILD_PHASES, ctx)
    assert fired == list(_BUILD_PHASES)


def test_build_plan_populates_chain_for_single_target():
    # The full chain: base -> desktop -> agent -> final. Identity, not
    # rendered strings: command shapes are pinned by the golden master.
    assert _layers(_run_build(["cc-none-ssh"])) == [
        LayerRef.of_base("ubuntu"),
        LayerRef.of_desktop("ubuntu", "none"),
        LayerRef.of_agent("ubuntu", "none", "cc"),
        LayerRef.of_tag(Tag.parse("cc-none-ssh")),
    ]


def test_build_layer_enqueues_one_docker_build_per_plan_step():
    ex = _Capture()
    _run_build(["cc-none-ssh"], executor=ex)
    assert len(ex.actions) == 4
    for a in ex.actions:
        assert isinstance(a, RunSubprocess)
        assert a.argv[:2] == ("docker", "build")
    assert "sanity-gravity:cc-none-ssh" in ex.actions[-1].argv


def test_existing_layer_images_are_still_built(fake_proc):
    """An image name says nothing about whether its Dockerfile or
    context changed, so a locally present layer must still reach
    ``docker build`` and let Docker's layer cache decide; skipping on
    existence ships a stale image after a Dockerfile change. With every image
    reported present and no dry-run, the full chain is still planned
    and the image store is never consulted."""
    fake_proc.script("docker image inspect", rc=0)
    ex = _Capture()
    ctx = _run_build(["cc-none-ssh"], executor=ex, dry_run=False)

    assert _layers(ctx) == [
        LayerRef.of_base("ubuntu"),
        LayerRef.of_desktop("ubuntu", "none"),
        LayerRef.of_agent("ubuntu", "none", "cc"),
        LayerRef.of_tag(Tag.parse("cc-none-ssh")),
    ]
    assert [a.argv[:2] for a in ex.actions] == [("docker", "build")] * 4
    fake_proc.assert_never_ran("docker image inspect")


def test_no_cache_passes_the_docker_flag():
    ex = _Capture()
    _run_build(["cc-none-ssh"], executor=ex, no_cache=True)
    for a in ex.actions:
        assert "--no-cache" in a.argv


def test_build_two_targets_share_their_ancestor_chain():
    """``build A B`` plans the closure ONCE: two finals sharing
    agent+desktop yield 5 nodes (base, desktop, agent, 2 finals), not
    the 8 a per-target expansion would produce - the multi-tag dedup
    contract; no other test would notice its regression."""
    layers = _layers(_run_build(["ag-xfce-kasm", "ag-xfce-vnc"]))
    assert len(layers) == 5, f"expected 5 deduped builds, got {len(layers)}"
    assert layers.count(LayerRef.of_base("ubuntu")) == 1
    # Depth-major order: the shared chain precedes both finals.
    assert layers[:3] == [
        LayerRef.of_base("ubuntu"),
        LayerRef.of_desktop("ubuntu", "xfce"),
        LayerRef.of_agent("ubuntu", "xfce", "ag"),
    ]
    assert set(layers[3:]) == {
        LayerRef.of_tag(Tag.parse("ag-xfce-kasm")),
        LayerRef.of_tag(Tag.parse("ag-xfce-vnc")),
    }


def test_dry_run_in_executor_does_not_execute():
    """When the Executor is dry-run, the action's runtime is never called."""
    from sanity_gravity.effects.executor import Executor

    fake_runtime = MagicMock()
    reporter = Reporter(sinks=[], run_id="test")
    executor = Executor(runtime=fake_runtime, reporter=reporter, dry_run=True)
    _run_build(["cc-none-ssh"], executor=executor)
    assert fake_runtime.run_subprocess.call_count == 0
    # But the executor recorded would-execute history for each action.
    assert len(executor.history) == 4


def test_build_context_has_no_base_override():
    """The base OS is expressed by the tag dimension and nothing else.

    base_image_override shipped as a dead field (no setter anywhere)
    whose consumer branches would stamp an arbitrary docker ref onto a
    canonical tag name. The concept is eliminated; this guard keeps any
    flag or field from quietly reintroducing a second channel."""
    import dataclasses

    from sanity_gravity.cli.parser import build_parser

    assert "base_image_override" not in {
        f.name for f in dataclasses.fields(BuildContext)
    }
    with pytest.raises(SystemExit):
        build_parser().parse_args(["build", "--base-image", "debian", "cc-none-ssh"])


def test_missing_base_plugin_is_a_layer_error(tmp_path, monkeypatch):
    """A tree without the ref's base-image binds every other layer and
    reports the base as a LayerError, not a raw KeyError."""
    import sanity_gravity.hooks.build as build_hooks
    from sanity_gravity.domain.layers import LayerError
    from sanity_gravity.plugins.registry import PluginRegistry

    desktop = tmp_path / "desktops" / "none"
    desktop.mkdir(parents=True)
    (desktop / "manifest.toml").write_text(
        '[plugin]\nslug = "none"\nname = "x"\nkind = "desktop"\napi_version = "1"\n'
        '[build]\ndockerfile = "Dockerfile"\n'
    )
    reg = PluginRegistry.from_dir(tmp_path)
    monkeypatch.setattr(build_hooks, "get_registry", lambda: reg)

    assert build_hooks._bind(LayerRef.of_desktop("ubuntu", "none")).context == str(desktop.resolve())
    with pytest.raises(LayerError, match="No base-image plugin 'ubuntu'"):
        build_hooks._bind(LayerRef.of_base("ubuntu"))


def test_manifest_pins_reach_the_command_line(tmp_path, monkeypatch):
    """A base's version is its FROM; any other layer's travels as
    VERSION, ahead of its [build.args] sorted by name, so reordering a
    manifest leaves the command unchanged."""
    import sanity_gravity.hooks.build as build_hooks
    from sanity_gravity.domain.plan import plan
    from sanity_gravity.plugins.registry import PluginRegistry

    pin = "ubuntu:24.04@sha256:" + "0" * 64
    manifests = {
        ("base-images", "ubuntu"):
            f'kind = "base-image"\ndefault = true\n[build]\nversion = "{pin}"\n',
        ("desktops", "none"): 'kind = "desktop"\n[build]\n',
        ("agents", "x"):
            'kind = "agent"\n[build]\nversion = "1.2.3"\n'
            '[build.args]\nZ_SUM = "z"\nA_SUM = "a"\n',
    }
    for (kind_dir, slug), body in manifests.items():
        d = tmp_path / kind_dir / slug
        d.mkdir(parents=True)
        (d / "Dockerfile").write_text("ARG BASE_IMAGE\nFROM ${BASE_IMAGE}\n")
        head, build = body.split("[build]\n", 1)
        (d / "manifest.toml").write_text(
            f'[plugin]\nslug = "{slug}"\nname = "x"\napi_version = "1"\n{head}'
            f'[build]\ndockerfile = "Dockerfile"\n{build}'
        )
    reg = PluginRegistry.from_dir(tmp_path)
    monkeypatch.setattr(build_hooks, "get_registry", lambda: reg)

    ctx = BuildContext(targets=[], reporter=Reporter(sinks=[], run_id="test"))
    ctx.plan = plan((LayerRef.of_agent("ubuntu", "none", "x"),), bind=build_hooks._bind)
    build_hooks.build_layers(ctx)

    def build_args(argv):
        return [argv[i + 1] for i, a in enumerate(argv) if a == "--build-arg"]

    assert [build_args(a.argv) for a in ctx.actions] == [
        [f"BASE_IMAGE={pin}"],
        ["BASE_IMAGE=sanity-gravity:_ubuntu"],
        ["BASE_IMAGE=sanity-gravity:_ubuntu-none", "VERSION=1.2.3", "A_SUM=a", "Z_SUM=z"],
    ]
