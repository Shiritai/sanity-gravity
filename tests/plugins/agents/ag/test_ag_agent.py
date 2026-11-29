"""Unit tests for the ``ag`` (Antigravity IDE) agent plugin.

``ag`` is the plugin the repo is named after, and until now the only one
with no unit test: its contract lived entirely in integration tests that
need a built image. That gap is what let the install method rot
unnoticed. The apt repo ``ag`` installed from froze in April 2026, so
every image built after that shipped Antigravity 1.107.0, whose bundled
language-server certificate expired on 2026-09-04 - and the Agent
Manager stopped answering with no error a user could act on (#42).

Two halves, both cheap enough to run without Docker:

* the manifest half, in the shape of ``test_ocd_agent.py`` - identity,
  ``requires = ["display"]``, tier, capability solving;
* the install half - the tarball pin, the agy pin, and the absence of
  the apt/dpkg-divert machinery the 1.x install needed. The pins are
  read out of the manifest rather than restated here, so a bump is one
  edit; what is asserted is that each pin has a shape upstream cannot
  silently re-point, and that the docs name the same versions.
"""
from __future__ import annotations

import re

import pytest

from sanity_gravity.domain.capability import CapabilityConflictError, solve
from sanity_gravity.domain.tags import Tag
from sanity_gravity.plugins.registry import (
    PluginRegistry,
    default_registry,
    reset_default_registry,
)
from tests.support import REPO_ROOT, dockerfile_lines

_PLUGINS_DIR = REPO_ROOT / "plugins"
_AG_DIR = _PLUGINS_DIR / "agents" / "ag"
_DOCKERFILE = _AG_DIR / "Dockerfile"
_ROOTFS = _AG_DIR / "rootfs"
_GRAVITY_CLI = _ROOTFS / "usr" / "local" / "bin" / "gravity-cli"
_AG_CONF = _ROOTFS / "usr" / "local" / "etc" / "antigravity.conf"
#: Everything that sources antigravity.conf.
_CONF_CONSUMERS = (
    _GRAVITY_CLI,
    _ROOTFS / "etc" / "entrypoint.d" / "10-ag-startup.sh",
    _ROOTFS / "usr" / "local" / "bin" / "chrome-cleanup.sh",
)
_TAGS_DOC = REPO_ROOT / "docs" / "tags.md"

#: Spot-check literal, deliberately not the full ag-* list: one desktop
#: kind each, so a derivation that stopped checking anything still has
#: to get these three right.
AG_KNOWN_TAGS = [
    Tag("ag", "xfce", "kasm"),
    Tag("ag", "lxqt", "vnc"),
    Tag("ag", "openbox", "ssh"),
]

#: The immutable half of the download URL. ``<version>-<build id>`` names
#: one build for good: the objects carry ``x-goog-metageneration: 1``,
#: every build gets a fresh id, and no floating "latest" path exists. A
#: pin is only a pin while the URL it points at cannot be re-aimed.
IMMUTABLE_URL_PATH = "release2/j0qc3/antigravity/stable"

#: Where the sha256 is cross-checked against upstream rather than only
#: against ourselves: Google publishes it per platform.
UPDATER_API_HOST = "antigravity-ide-auto-updater-974169037036.us-central1.run.app"

#: agy's immutable download path and the manifest its sha512 comes from.
AGY_DOWNLOAD_BASE = "storage.googleapis.com/antigravity-public/antigravity-cli"
AGY_UPDATER_HOST = "antigravity-cli-auto-updater-974169037036.us-central1.run.app"


@pytest.fixture(scope="module")
def reg() -> PluginRegistry:
    """Cold-load the builtin registry from the on-disk plugin tree."""
    reset_default_registry()
    return default_registry(_PLUGINS_DIR)


@pytest.fixture(scope="module")
def dockerfile() -> str:
    """The ag Dockerfile with comments stripped.

    Comments are removed on purpose: a build step that survives only in
    prose does not run, and a repo-wide guard that counts a comment as
    coverage is the failure mode the whole meta layer exists to avoid.
    """
    return "\n".join(dockerfile_lines(_DOCKERFILE))


@pytest.fixture(scope="module")
def gravity_cli() -> str:
    return _GRAVITY_CLI.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def ag_conf() -> str:
    return _AG_CONF.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def pins(reg) -> dict[str, str]:
    """ag's ``[build.args]``, plus the IDE version as ``VERSION``: the
    names the Dockerfile reads them by."""
    m = reg.agents["ag"]
    return {"VERSION": m.version or "", **dict(m.build_args)}


# -- discovery and manifest ---------------------------------------------


def test_ag_is_discovered(reg):
    assert "ag" in reg.agents


def test_ag_manifest_identity(reg):
    m = reg.agents["ag"]
    assert m.slug == "ag"
    assert m.name == "antigravity"
    assert m.kind == "agent"
    assert m.api_version == "1"


def test_ag_is_a_gui_agent_that_provides_the_ide_capability(reg):
    """``provides = ["ide"]`` is what routes the ``ide`` verb here, and
    requiring ``display`` is why no ag-none-* tag exists."""
    m = reg.agents["ag"]
    assert m.provides == ("ide",)
    assert m.requires == ("display", "ubuntu:noble|debian:bookworm")


def test_ag_injects_no_host_env(reg):
    """Sign-in happens inside the container, so no host secret is
    forwarded - same rule as every other agent."""
    assert reg.agents["ag"].environment == ()


def test_ag_is_official(reg):
    assert reg.agents["ag"].tier == "official"


def test_ag_declares_the_ide_maintenance_contract(reg):
    """The ``ide`` verb reads this instead of knowing about ag: the
    injected files are what makes ``ide update`` work on a container
    built before the current checkout."""
    ide = reg.agents["ag"].ide
    assert ide is not None
    assert ide.command == ("/usr/local/bin/gravity-cli", "ide")
    assert "usr/local/bin/gravity-cli" in ide.inject
    # gravity-cli sources it, so an old container needs the current one.
    assert "usr/local/etc/antigravity.conf" in ide.inject
    for rel in ide.inject:
        assert (_AG_DIR / "rootfs" / rel).is_file(), (
            f"[ide] inject names {rel}, which is not in the plugin rootfs"
        )


# -- capability solving -------------------------------------------------


@pytest.mark.parametrize("tag", AG_KNOWN_TAGS, ids=lambda t: str(t))
def test_ag_known_tags_pass(tag, reg):
    assert solve(tag, reg) == tag


@pytest.mark.parametrize("connector", ["ssh", "kasm", "vnc"])
def test_ag_headless_tags_fail(connector, reg):
    """The IDE is an Electron app: it cannot run on the ``none``
    desktop, whichever connector is asked for."""
    with pytest.raises(CapabilityConflictError) as excinfo:
        solve(Tag("ag", "none", connector), reg)
    assert excinfo.value.missing == frozenset({"display"})


# -- the tarball pin ----------------------------------------------------


def test_the_ide_is_pinned_by_version_and_build_id(pins):
    """Two values, not one. The version alone does not name a build:
    the build id is minted per build and cannot be derived from the
    version, so both have to be written down at pin time."""
    version = pins["VERSION"]
    build = pins.get("ANTIGRAVITY_IDE_BUILD", "")
    assert re.fullmatch(r"2\.\d+\.\d+", version), (
        f"[build].version={version!r}: the standalone IDE line is "
        "2.x; 1.x is the deprecated apt package this layer moved off (#42)"
    )
    assert re.fullmatch(r"\d{10,}", build), (
        f"ANTIGRAVITY_IDE_BUILD={build!r} is not a build id"
    )


def test_both_architectures_carry_their_own_sha256(pins, dockerfile):
    """One sum per architecture, and they must differ: a single sum
    shared by both branches means one of them was copied, and the
    tarballs are not the same file."""
    sums = [pins.get(f"ANTIGRAVITY_IDE_SHA256_{a}", "") for a in ("AMD64", "ARM64")]
    for s in sums:
        assert re.fullmatch(r"[0-9a-f]{64}", s), f"{s!r} is not a sha256 sum"
    assert len(set(sums)) == 2, "amd64 and arm64 share a sha256 sum"
    for arch in ("amd64", "arm64"):
        assert re.search(
            rf"\b{arch}\) sha=\"\$\{{ANTIGRAVITY_IDE_SHA256_{arch.upper()}\}}\"",
            dockerfile,
        ), f"the {arch} branch does not pick its own sha256"


def test_the_download_is_verified_before_it_is_used(gravity_cli, ag_conf,
                                                     dockerfile):
    """``sha256sum -c`` is the whole point of the pin. Its absence turns
    a pinned URL back into "whatever the network handed us"."""
    assert "sha256sum -c" in gravity_cli
    assert IMMUTABLE_URL_PATH in ag_conf, (
        "the download URL no longer spells the immutable "
        f"{IMMUTABLE_URL_PATH} path"
    )
    assert "%20" in gravity_cli, (
        "the artifact is named 'Antigravity IDE.tar.gz' - the space has to "
        "be encoded or curl gets two arguments"
    )
    assert UPDATER_API_HOST in ag_conf, (
        "nothing cross-checks the pin against the sha256 Google publishes"
    )
    # The Dockerfile hands its pin to the same installer, so there is one
    # download path rather than one per entry point.
    assert "gravity-cli ide install" in dockerfile


def test_the_pinned_version_is_the_one_the_docs_name(pins):
    """A pin nobody can read is a pin nobody re-checks. The version in
    docs/tags.md is what a user compares against upstream's releases
    page, so it moves with the manifest or this goes red."""
    version = pins["VERSION"]
    assert version in _TAGS_DOC.read_text(encoding="utf-8"), (
        f"docs/tags.md does not name the pinned IDE version {version}"
    )


# -- the agy pin -------------------------------------------------------


def test_agy_is_pinned_by_version_and_build_id(pins, dockerfile):
    """From 2.6.0 the Agent Manager's backend is agy, which the IDE would
    otherwise download on first use and replace in the background. Pinned
    the same way as the IDE: a version and the build id that names it."""
    assert re.fullmatch(r"\d+\.\d+\.\d+", pins.get("AGY_VERSION", "")), (
        f"AGY_VERSION={pins.get('AGY_VERSION')!r} is not a version"
    )
    assert re.fullmatch(r"\d{10,}", pins.get("AGY_BUILD", "")), (
        f"AGY_BUILD={pins.get('AGY_BUILD')!r} is not a build id"
    )
    assert "gravity-cli agy install" in dockerfile


def test_agy_carries_one_sha512_per_architecture(pins, dockerfile):
    """The agy manifest publishes sha512, not sha256, so these are the
    sums the pin can be cross-checked against."""
    sums = [pins.get(f"AGY_SHA512_{a}", "") for a in ("AMD64", "ARM64")]
    assert all(re.fullmatch(r"[0-9a-f]{128}", s) for s in sums) and (
        len(set(sums)) == 2
    ), f"expected two distinct 128-hex sha512 sums, found {sums}"
    for arch in ("amd64", "arm64"):
        assert re.search(
            rf"\b{arch}\) .*agy_sha=\"\$\{{AGY_SHA512_{arch.upper()}\}}\"",
            dockerfile,
        ), f"the {arch} branch does not pick its own sha512"


def test_the_agy_download_is_checked_against_a_sha512(gravity_cli, ag_conf):
    assert "sha512sum -c" in gravity_cli
    assert AGY_DOWNLOAD_BASE in ag_conf
    assert AGY_UPDATER_HOST in ag_conf, (
        "nothing cross-checks the agy pin against the sha512 Google publishes"
    )


def test_the_agy_update_url_is_pointed_at_nothing(gravity_cli, ag_conf):
    """The extension's own downloader is pointed at a loopback port that
    refuses, so its update check fails at once and it keeps the binary
    it found - the pinned one. The wrapper sets it for every IDE process,
    and the install fails if the extension stops reading it."""
    assert "AGY_RELEASE_ENV=AGY_RELEASE_BASE_URL" in ag_conf
    assert "AGY_RELEASE_OFF=http://127.0.0.1:9" in ag_conf
    assert "export $AGY_RELEASE_ENV=$AGY_RELEASE_OFF" in gravity_cli
    assert '"$AGY_RELEASE_ENV" "$staged/$AGY_EXTENSION_MAIN"' in gravity_cli


def test_the_pinned_agy_version_is_the_one_the_docs_name(pins):
    version = pins["AGY_VERSION"]
    assert f"agy {version}" in _TAGS_DOC.read_text(encoding="utf-8"), (
        f"docs/tags.md does not name the pinned agy version {version}"
    )


# -- what the 1.x install left behind ----------------------------------


@pytest.mark.parametrize(
    "token, why",
    [
        ("apt.pkg.dev", "the 1.x apt repo, frozen since 2026-04-16"),
        ("antigravity-debian", "the frozen apt suite"),
        ("sources.list.d/antigravity", "the apt source file"),
        ("apt/keyrings", "the repo signing key"),
        ("--only-upgrade", "apt-driven IDE upgrades"),
        ("dpkg-divert", "protection against an apt upgrade that cannot happen"),
        ("/usr/share/doc", "the doc/man purge"),
        ("--disable-zygote", "a switch Chromium never defined"),
    ],
)
def test_the_plugin_carries_no_trace_of_the_apt_install(token, why, dockerfile, gravity_cli):
    """Each token belongs to the install this change replaced.

    ``dpkg-divert`` had one job: keep ``apt upgrade`` from overwriting
    the wrapper. A tarball is not a package, so nothing can overwrite it
    and the protection guards a threat that no longer exists. The doc
    purge is compliance debt (it deletes the licence files the shipped
    software's own terms require), and ``--disable-zygote`` was a typo
    for ``--no-zygote`` that Chromium silently ignored for as long as it
    was there.
    """
    for name, text in (("Dockerfile", dockerfile), ("gravity-cli", gravity_cli)):
        assert token not in text, f"{name} still carries {token} ({why})"


def test_the_wrapper_keeps_the_flags_the_container_needs(gravity_cli):
    """The three that are load-bearing under Xvnc, plus the corrected
    zygote switch. ``--no-sandbox`` because the container grants no user
    namespaces, ``--disable-dev-shm-usage`` because /dev/shm is small,
    ``--disable-namespace-sandbox`` for the same reason as the first."""
    for flag in (
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--no-zygote",
        "--disable-namespace-sandbox",
    ):
        assert flag in gravity_cli, f"the wrapper no longer passes {flag}"


def test_the_updater_is_cut_off_at_the_root(gravity_cli, ag_conf):
    """Upstream's own releases page says these builds auto-update by
    default, and the update that fires is the one that moves users onto
    the separate 2.0 app. VS Code's update service reports
    MissingConfiguration and stays off when product.json names no URL -
    a switch the sandbox user cannot flip back."""
    assert 'AG_UPDATE_KEYS="updateUrl backupUpdateUrl"' in ag_conf
    assert '"$AG_UPDATE_KEYS" \'delpaths(' in gravity_cli, (
        "product.json keeps its update URL: the IDE can replace itself "
        "inside the sandbox"
    )


# -- sign-in: the deep link ---------------------------------------------


def test_the_url_scheme_handler_is_registered(gravity_cli, ag_conf):
    """2.x sign-in does not come back on a localhost port any more.
    antigravity.google/auth-success hands the browser an
    ``antigravity-ide://oauth-success`` link, so without a handler the
    last step of the login lands nowhere - and the symptom is a login
    that simply never completes."""
    assert "AG_URL_SCHEME=antigravity-ide" in ag_conf
    assert 'URL_SCHEME="x-scheme-handler/$AG_URL_SCHEME"' in gravity_cli
    assert "--open-url" in gravity_cli, (
        "the handler entry must exec the IDE with --open-url %U"
    )
    assert "NoDisplay=true" in gravity_cli, (
        "the handler is a handler, not a second menu entry"
    )
    assert "mimeapps.list" in gravity_cli, (
        "nothing makes our handler the default for the scheme, so xdg-open "
        "can still resolve it to nothing"
    )


def test_the_menu_entry_declares_the_window_class(gravity_cli):
    """The tarball ships no .desktop, so ours is the only one. The WM
    class is what the openbox/shutdown side identifies the window by."""
    assert "StartupWMClass=antigravity-ide" in gravity_cli


def test_the_desktop_entries_exec_the_wrapper_not_the_path_command(gravity_cli):
    """Where the sandbox flags come from. ``/usr/bin/antigravity-ide`` is
    upstream's CLI shim: it re-spawns the app itself, from the vendor
    binary, so a menu entry pointing at it would start the IDE with none
    of the flags the container needs. The 1.x deb's own entries named the
    app directory for the same reason, which is why that install worked
    while the sed meant to patch ``Exec=/usr/bin/...`` matched nothing."""
    for line in ("Exec=$AG_WRAPPER %F", "Exec=$AG_WRAPPER --open-url %U"):
        assert line in gravity_cli, f"a .desktop entry no longer has {line}"


# -- antigravity.conf ---------------------------------------------------

_CONF_HEADING = re.compile(r"^## IDE (1\.x|(\d+)\.(\d+)\.(\d+)\+)(?: \(.*\))?$")
_CONF_ASSIGNMENT = re.compile(r"^([A-Z][A-Za-z0-9_]*)=(\S.*)$")


def _conf_sections(text: str) -> list[tuple[str, list[tuple[str, str]]]]:
    """``[(heading, [(name, value), ...]), ...]``; fails on anything
    that is not a heading, a comment, a blank line or an assignment."""
    sections: list[tuple[str, list[tuple[str, str]]]] = []
    for n, line in enumerate(text.splitlines(), 1):
        if line.startswith("## "):
            sections.append((line, []))
        elif not line or line.startswith("#"):
            continue
        elif (m := _CONF_ASSIGNMENT.match(line)):
            assert sections, f"antigravity.conf:{n} sits under no heading"
            sections[-1][1].append((m[1], m[2].strip('"')))
        else:
            raise AssertionError(f"antigravity.conf:{n} is not a value: {line}")
    return sections


def test_the_conf_holds_values_only_under_version_headings(ag_conf):
    """Each heading names the oldest IDE version its entries hold for,
    and the headings run oldest first, so the file reads as the order in
    which upstream introduced what the plugin depends on."""
    keys = []
    for heading, entries in _conf_sections(ag_conf):
        m = _CONF_HEADING.match(heading)
        assert m, f"not an IDE version heading: {heading!r}"
        assert entries, f"{heading!r} has no entries"
        keys.append((0, 0, 0) if m[1] == "1.x" else tuple(int(g) for g in m.groups()[1:]))
    assert keys == sorted(keys), "antigravity.conf sections are not oldest first"
    assert len(set(keys)) == len(keys), "two sections share a version"


def test_every_conf_entry_is_used_and_no_consumer_spells_one(ag_conf):
    """A value nobody reads is a value nobody keeps true, and a URL or
    home path spelled again in a script is a second copy that a bump
    leaves behind. Per-architecture entries are read as <name>_$arch."""
    consumers = [p.read_text(encoding="utf-8") for p in _CONF_CONSUMERS]
    code = [
        "\n".join(
            line for line in text.splitlines()
            if not line.lstrip().startswith("#")
        )
        for text in consumers
    ]
    for text in consumers:
        assert ". /usr/local/etc/antigravity.conf" in text or (
            '. "$AG_CONF"' in text and "AG_CONF=/usr/local/etc/antigravity.conf" in text
        )
    for _heading, entries in _conf_sections(ag_conf):
        for name, value in entries:
            stem = re.sub(r"_(amd64|arm64)$", "_", name)
            pattern = (
                re.escape(stem) + r"\$arch" if stem != name
                else r"\$\{?" + re.escape(name) + r"\b"
            )
            assert any(re.search(pattern, c) for c in code), (
                f"antigravity.conf sets {name}, which nothing reads"
            )
            if "://" in value or value.startswith("."):
                for path, c in zip(_CONF_CONSUMERS, code):
                    assert value not in c, (
                        f"{path.name} spells {value} instead of ${name}"
                    )

