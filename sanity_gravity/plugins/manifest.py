"""Plugin manifest loader.

Each plugin under ``plugins/<kind>/<slug>/`` ships a ``manifest.toml``
describing the plugin's identity, capabilities, build artifact, and any
optional ports / compose overlay / environment / announce template.

The schema is **symmetric across kinds**: agent, desktop, and connector
manifests may all declare any of the optional sections below: a plugin
of any of these kinds may need extra env vars (e.g. an agent that wants
``OPENAI_API_KEY``), extra ports, or a custom announce blurb.
Generators / hooks merge contributions from all three plugins of a tag
(agent + desktop + connector) - see
``_compose_gen.generate_compose_for_tag`` and ``up_hooks.announce`` for
the merge semantics (last-write-wins on collisions; connector first,
then agent, then desktop). A base-image manifest may declare none of
them: nothing merges a base's runtime sections, so the loader rejects
them instead of loading data no consumer reads. "Any kind" below means
agent, desktop or connector.

Schema (TOML)::

    [plugin]                                            # required
    slug = "kasm"; name = "KasmVNC"; kind = "connector"; api_version = "1"
    tier = "official"        # optional: official | community | deprecated
    default = true           # optional, bool. At most one per kind; marks
                             # the slug the tag grammar may elide (only
                             # elidable kinds, i.e. base-image, may carry
                             # it - enforced by the registry). Must be
                             # tier = "official".

    [capabilities]                                      # optional
    provides = ["http-gui"]
    requires = ["display", "ubuntu:noble|debian:bookworm"]
                             # a requirement may list alternatives with
                             # '|', met by any one; a provide may not.
                             # No whitespace, no empty or repeated
                             # alternative.

    [build]                                             # required
    dockerfile = "Dockerfile"   # required. Relative to the manifest dir; may
                                # traverse upward into a shared sibling dir
                                # (e.g. "../_shared/os-base.Dockerfile") but
                                # must stay inside the repo checkout.
    version = "1.5.2"           # the upstream version the slug names. On
                                # kind = "base-image" required: the
                                # digest-pinned image ref
                                # ("debian:12-slim@sha256:...") the root layer
                                # builds FROM, passed as BASE_IMAGE. On every
                                # other kind optional: an opaque non-empty
                                # string without whitespace, passed as
                                # --build-arg VERSION. Omit it when the plugin
                                # pins no upstream version.
    context = "."               # optional, default ".". Docker build context,
                                # relative to the manifest dir; must stay
                                # inside the repo checkout.

    [build.args]                                        # optional, any kind
    KASM_SHA256_UBUNTU_NOBLE_AMD64 = "..."
                                # every other pin (build id, checksum, a
                                # patched dependency's version), each passed
                                # as --build-arg NAME=value. Names match
                                # ^[A-Z][A-Z0-9_]*$ and are not BASE_IMAGE or
                                # VERSION; values are strings.

    # optional, any kind
    [ports.<label>]
    internal = 8444
    default  = 8444
    env_var  = "KASM_PORT"

    # optional, any kind
    [compose]
    shm_size = "512m"; restart = "unless-stopped"; stop_grace_period = "30s"

    # optional, any kind — env vars merged into the service `environment`
    [environment]
    VNC_PW = "${VNC_PW:-${HOST_PASSWORD}}"
    OPENAI_API_KEY = "${OPENAI_API_KEY:-}"

    # optional, any kind — str.format template with placeholders:
    #   {ports.<label>}, {user}, {password}, {tag}, {connector}, {container_name}
    # Each non-empty plugin's template is rendered separately and the
    # resulting AccessInfo fields concatenated into a single block.
    [announce]
    template = "..."

    # optional, agents providing the "ide" capability - the container-
    # side maintenance contract consumed by the ``ide`` verb.
    [ide]
    command = ["/usr/local/bin/gravity-cli", "ide"]
    inject  = ["usr/local/bin/gravity-cli"]

The loader is intentionally tiny: validate fields, fail fast with line-
ish diagnostics, and return frozen dataclasses. No defaults are inferred
from outside the manifest itself, so every plugin is self-describing.

If a plugin needs to express something the schema can't (a runtime
side effect, a state-machine step), drop a ``hooks.py`` next to
``manifest.toml`` — see :mod:`sanity_gravity.plugins.registry` for how
those modules are loaded into the EventBus.
"""
from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from sanity_gravity.domain.errors import SanityError
from sanity_gravity.domain.tags import RESERVED_SLUGS

__all__ = [
    "ManifestError",
    "PortSpec",
    "ComposeOverlay",
    "AnnounceSpec",
    "IdeSpec",
    "PluginManifest",
    "KIND_DIRS",
    "TIERS",
    "load_manifest",
]


# Plugin kind -> its directory under plugins/. Manifest validation and
# registry discovery both read this one table; its insertion order is the
# registry's load and listing order.
KIND_DIRS: dict[str, str] = {
    "agent": "agents",
    "desktop": "desktops",
    "connector": "connectors",
    "base-image": "base-images",
}

# Kinds whose layer is a graph root: they have no parent image, so the
# upstream ref must come from data. Every other kind receives
# --build-arg BASE_IMAGE=<parent> from the planner.
_ROOT_KINDS = {"base-image"}

# Support tiers, ordered least to most restrictive. A tag's tier is the
# most restrictive tier among its four plugins. Only ``official``
# plugins enter the CI build/verify and release publish matrix;
# ``community`` and ``deprecated`` stay locally buildable but leave the
# matrix, and ``deprecated`` additionally warns on build/up.
TIERS: tuple[str, ...] = ("official", "community", "deprecated")

# Manifest schema versions this loader understands. Update when bumping
# the schema with a backwards-incompatible change; an unknown version is
# rejected at load time so old plugins do not silently mis-parse against
# new code.
#
# The check is **literal-string equality** — ``"1.0"`` and ``"v1"`` are
# rejected. The error message names the accepted form so authors know how
# to fix their manifest.
SUPPORTED_API_VERSIONS: frozenset[str] = frozenset({"1"})

# Slugs are embedded verbatim in strings other grammars re-parse: tags
# join dimensions with '-' and layer names prefix with '_', so either
# character inside a slug produces names that cannot be split back.
_SLUG_RE = re.compile(r"^[a-z][a-z0-9]*$")

# Pinned means a tag plus a full sha256 digest; docker validates the
# name itself.
_IMAGE_REF_RE = re.compile(r"[^\s@]+:[A-Za-z0-9_][A-Za-z0-9._-]{0,127}@sha256:[0-9a-f]{64}")

# The planner derives these build args itself, so [build.args] may not
# set them.
_PLANNER_ARGS = frozenset({"BASE_IMAGE", "VERSION"})

# The characters pip expands in ${NAME}, so one name works in a
# Dockerfile and in a requirements file alike.
_ARG_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")

# A misspelt key (say [build.arg]) would otherwise drop the pins under it
# without a word.
_BUILD_KEYS = frozenset({"dockerfile", "context", "version", "args"})

# Sections only generators and hooks consume, and those merge the
# agent, desktop and connector of a tag - never the base.
_RUNTIME_SECTIONS = frozenset({"ports", "compose", "environment", "announce", "ide"})


class ManifestError(SanityError, ValueError):
    """Raised on schema or value violations in a plugin manifest.

    Under the SanityError root so the CLI boundary renders it;
    ValueError stays in the MRO for the migration window (verbs/up.py
    still catches ValueError around the orchestrator run).
    """


@dataclass(frozen=True)
class PortSpec:
    """A single named port on a plugin (any kind may declare ports).

    ``legacy_slug`` (optional) names the key under
    ``UpContext.resolved_ports`` where the orchestrator stashes the
    runtime-resolved port. Connectors set this so the announce hook can
    look up the resolved value without a kernel-side hardcoded table.

    The four legacy slugs in use today are ``"ssh"`` / ``"kasm"`` /
    ``"vnc"`` / ``"novnc"`` (matching the CLI's static ``--*-port``
    flags). ``auto_port_alloc`` allocates every manifest-declared slug
    and ``resolve_ephemeral`` probes ``internal`` on the tag's own
    manifests, so a new connector introducing a new slug needs no
    kernel changes.

    When ``legacy_slug`` is unset the port label itself is used, so a
    manifest that picks ``label`` matching the runtime slug works
    without the field.
    """

    label: str
    internal: int
    default: int
    env_var: str
    legacy_slug: str | None = None


@dataclass(frozen=True)
class ComposeOverlay:
    """Optional compose-service overrides (any kind may declare these)."""

    shm_size: str | None = None
    restart: str | None = None
    stop_grace_period: str | None = None

    def is_empty(self) -> bool:
        return (
            self.shm_size is None
            and self.restart is None
            and self.stop_grace_period is None
        )


@dataclass(frozen=True)
class AnnounceSpec:
    """Optional announce template (str.format) — any kind may declare it."""

    template: str


@dataclass(frozen=True)
class IdeSpec:
    """Optional container-side IDE maintenance contract.

    Declared by agents that provide the ``ide`` capability. ``command``
    is the in-container argv prefix the ``ide`` verb invokes (the ide
    subcommand is appended to it). ``inject`` lists rootfs-relative
    files the verb refreshes (``docker cp``) into the running container
    beforehand, so stale sandboxes get the current host checkout's
    tooling; each entry maps to ``/<path>`` in-container because
    ``rootfs/`` mirrors the container filesystem root.
    """

    command: tuple[str, ...]
    inject: tuple[str, ...] = ()


@dataclass(frozen=True)
class PluginManifest:
    """Parsed manifest backed by a single ``manifest.toml`` file."""

    slug: str
    name: str
    kind: str
    api_version: str
    provides: tuple[str, ...]
    requires: tuple[str, ...]
    dockerfile: str
    version: str | None = None       # [build].version
    build_args: tuple[tuple[str, str], ...] = ()  # [build.args], manifest order
    context: str = "."               # [build].context
    is_default: bool = False         # [plugin].default
    tier: str = "official"
    ports: tuple[PortSpec, ...] = ()
    compose: ComposeOverlay = field(default_factory=ComposeOverlay)
    environment: tuple[tuple[str, str], ...] = ()
    announce: AnnounceSpec | None = None
    ide: IdeSpec | None = None
    source_path: Path | None = None

    @property
    def display_version(self) -> str | None:
        """The version a listing shows, None when nothing is pinned.

        A root kind's version is a digest-pinned image ref; the part
        before ``@`` (``ubuntu:24.04``) is what a reader recognises, the
        digest is not.
        """
        if self.version is not None and self.kind in _ROOT_KINDS:
            return self.version.split("@", 1)[0]
        return self.version

    @property
    def dir(self) -> Path:
        """Directory containing this manifest (Docker build context).

        Raises :class:`ManifestError` if ``source_path`` was not set
        (typically only happens for manifests synthesized in tests; a
        manifest produced by :func:`load_manifest` always carries the
        path of the file it came from).
        """
        if self.source_path is None:
            raise ManifestError(
                f"Manifest {self.slug!r} has no source_path; "
                f"path-derived attributes (dir, dockerfile_path) are unavailable"
            )
        return self.source_path.parent

    @property
    def context_path(self) -> Path:
        """Absolute docker build context.

        Same ``source_path`` precondition as :attr:`dir`; containment is
        enforced at load time, not here.
        """
        return (self.dir / self.context).resolve()

    @property
    def dockerfile_path(self) -> Path:
        """Absolute path to the plugin's Dockerfile.

        Same precondition as :attr:`dir` — raises :class:`ManifestError`
        if ``source_path`` is unset rather than yielding a misleading
        relative path. Resolved because ``dockerfile`` may hop upward
        into a shared sibling dir; containment is enforced at load time,
        not here.
        """
        if self.source_path is None:
            raise ManifestError(
                f"Manifest {self.slug!r} has no source_path; "
                f"dockerfile_path is unavailable"
            )
        return (self.dir / self.dockerfile).resolve()

    def ports_by_label(self) -> dict[str, PortSpec]:
        return {p.label: p for p in self.ports}


def _require(d: dict[str, Any], key: str, where: str) -> Any:
    if key not in d:
        raise ManifestError(f"{where}: missing required key '{key}'")
    return d[key]


def _str(value: Any, where: str) -> str:
    if not isinstance(value, str):
        raise ManifestError(f"{where}: expected string, got {type(value).__name__}")
    return value


def _str_list(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ManifestError(f"{where}: expected list, got {type(value).__name__}")
    out: list[str] = []
    for i, item in enumerate(value):
        if not isinstance(item, str):
            raise ManifestError(
                f"{where}[{i}]: expected string, got {type(item).__name__}"
            )
        out.append(item)
    return tuple(out)


def _capabilities(value: Any, where: str, *, alternatives: bool) -> tuple[str, ...]:
    """Capability names are an open vocabulary, so no charset is
    imposed. Refused: what can never match, with nothing at solve time
    to say why - whitespace, and '|' in a provide (a provide is a fact,
    not a choice) - and what can only be a typo: an empty name or an
    empty or repeated alternative."""
    items = _str_list(value, where)
    for i, item in enumerate(items):
        at = f"{where}[{i}] {item!r}"
        alts = item.split("|")
        if any(c.isspace() for c in item):
            raise ManifestError(f"{at}: capability names contain no whitespace")
        if len(alts) > 1 and not alternatives:
            raise ManifestError(f"{at}: '|' alternatives belong in requires")
        if "" in alts:
            raise ManifestError(f"{at}: empty capability name")
        if len(set(alts)) != len(alts):
            raise ManifestError(f"{at}: repeated alternative")
    return items


def _int(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ManifestError(f"{where}: expected int, got {type(value).__name__}")
    return value


def _parse_ports(table: dict[str, Any] | None, where: str) -> tuple[PortSpec, ...]:
    if not table:
        return ()
    if not isinstance(table, dict):
        raise ManifestError(f"{where}: expected table")
    out: list[PortSpec] = []
    for label, sub in table.items():
        sub_where = f"{where}.{label}"
        if not isinstance(sub, dict):
            raise ManifestError(f"{sub_where}: expected table")
        legacy_slug = None
        if "legacy_slug" in sub:
            legacy_slug = _str(sub["legacy_slug"], f"{sub_where}.legacy_slug")
        out.append(
            PortSpec(
                label=label,
                internal=_int(_require(sub, "internal", sub_where), f"{sub_where}.internal"),
                default=_int(_require(sub, "default", sub_where), f"{sub_where}.default"),
                env_var=_str(_require(sub, "env_var", sub_where), f"{sub_where}.env_var"),
                legacy_slug=legacy_slug,
            )
        )
    return tuple(out)


def _parse_compose(table: dict[str, Any] | None, where: str) -> ComposeOverlay:
    if not table:
        return ComposeOverlay()
    return ComposeOverlay(
        shm_size=_str(table["shm_size"], f"{where}.shm_size") if "shm_size" in table else None,
        restart=_str(table["restart"], f"{where}.restart") if "restart" in table else None,
        stop_grace_period=(
            _str(table["stop_grace_period"], f"{where}.stop_grace_period")
            if "stop_grace_period" in table
            else None
        ),
    )


def _parse_environment(
    table: dict[str, Any] | None, where: str
) -> tuple[tuple[str, str], ...]:
    if not table:
        return ()
    out: list[tuple[str, str]] = []
    for k, v in table.items():
        out.append((str(k), _str(v, f"{where}.{k}")))
    return tuple(out)


def _parse_announce(table: dict[str, Any] | None, where: str) -> AnnounceSpec | None:
    if not table:
        return None
    template = _str(_require(table, "template", where), f"{where}.template")
    return AnnounceSpec(template=template)


def _parse_ide(table: dict[str, Any] | None, where: str) -> IdeSpec | None:
    if not table:
        return None
    command = _str_list(_require(table, "command", where), f"{where}.command")
    if not command:
        raise ManifestError(f"{where}.command: must not be empty")
    inject = _str_list(table.get("inject", []), f"{where}.inject")
    for i, rel in enumerate(inject):
        # Absolute or traversing entries would resolve outside the
        # plugin's rootfs/ tree; fail closed at load time.
        if rel.startswith("/") or ".." in rel.split("/"):
            raise ManifestError(
                f"{where}.inject[{i}]: '{rel}' must be a rootfs-relative path"
            )
    return IdeSpec(command=command, inject=inject)


def _rel_inside(value: Any, where: str, anchor: Path, root: Path) -> str:
    """Validate a manifest-relative path that must not escape ``root``.

    Mirrors the containment discipline already applied to [ide].inject
    (:func:`_parse_ide`), but resolves against the real tree so that a
    legitimate upward hop into a shared artifact dir stays expressible.
    """
    s = _str(value, where)
    if not s:
        raise ManifestError(f"{where}: must not be empty")
    if s.startswith("/"):
        raise ManifestError(f"{where}: '{s}' must be relative, not absolute")
    resolved = (anchor / s).resolve()
    if root not in resolved.parents and resolved != root:
        raise ManifestError(
            f"{where}: '{s}' resolves to {resolved}, outside the allowed root {root}"
        )
    return s


def _parse_version(value: Any, where: str, kind: str) -> str:
    """A root kind's version is the image it builds FROM; any other
    kind's is opaque to the loader, which only refuses what cannot be a
    version at all."""
    version = _str(value, where)
    if kind in _ROOT_KINDS:
        if not _IMAGE_REF_RE.fullmatch(version):
            # A floating tag makes the matrix irreproducible across a rebuild.
            raise ManifestError(
                f"{where}: '{version}' must be digest-pinned "
                f"(name:tag@sha256:<64 hex digits>)"
            )
    elif not version or any(c.isspace() for c in version):
        raise ManifestError(
            f"{where}: '{version}' must be non-empty and contain no whitespace"
        )
    return version


def _parse_build_args(table: Any, where: str) -> tuple[tuple[str, str], ...]:
    if not isinstance(table, dict):
        raise ManifestError(f"{where}: expected table")
    out: list[tuple[str, str]] = []
    for name, value in table.items():
        if not _ARG_NAME_RE.fullmatch(name):
            raise ManifestError(
                f"{where}: '{name}' must match {_ARG_NAME_RE.pattern}"
            )
        if name in _PLANNER_ARGS:
            raise ManifestError(
                f"{where}: '{name}' is set by the planner (BASE_IMAGE from the "
                f"parent layer, VERSION from [build].version)"
            )
        out.append((name, _str(value, f"{where}.{name}")))
    return tuple(out)


def _parse_build(
    table: Any, where: str, kind: str, anchor: Path, root: Path
) -> tuple[str, str | None, tuple[tuple[str, str], ...], str]:
    """Parse [build]: dockerfile (required), version (required on root
    kinds), args, context."""
    if not isinstance(table, dict):
        raise ManifestError(f"{where} must be a table")
    if "from" in table:
        raise ManifestError(
            f"{where}.from: not a [build] key; a base-image states its "
            f"digest-pinned upstream image in [build].version"
        )
    unknown = sorted(table.keys() - _BUILD_KEYS)
    if unknown:
        raise ManifestError(
            f"{where}: unknown keys {unknown}; expected some of {sorted(_BUILD_KEYS)}"
        )

    dockerfile = _rel_inside(
        _require(table, "dockerfile", where), f"{where}.dockerfile", anchor, root
    )
    if PurePosixPath(dockerfile).name in ("", ".."):
        raise ManifestError(
            f"{where}.dockerfile: '{dockerfile}' names a directory, not a file"
        )
    context = "."
    if "context" in table:
        context = _rel_inside(table["context"], f"{where}.context", anchor, root)

    version = None
    if "version" in table:
        version = _parse_version(table["version"], f"{where}.version", kind)
    elif kind in _ROOT_KINDS:
        raise ManifestError(
            f"{where}: [build].version is required for kind '{kind}' - the upstream "
            f"image is this plugin's defining difference and belongs in data, "
            f"not in an ARG default inside the Dockerfile"
        )
    build_args = _parse_build_args(table.get("args", {}), f"{where}.args")
    return dockerfile, version, build_args, context


def load_manifest(
    path: str | Path, *, repo_root: str | Path | None = None
) -> PluginManifest:
    """Load + validate a single ``manifest.toml`` file.

    ``repo_root`` is the containment boundary for [build] paths
    (``dockerfile`` / ``context``): they may hop upward into shared
    sibling dirs but never resolve outside it. The registry supplies it
    (the parent of the plugin tree it scans); a direct call that omits
    it gets the manifest's own directory, so upward hops fail closed
    rather than being judged against a guessed ancestor. The boundary
    is never derived by counting ``.parent`` steps: ``.parent``
    saturates at the filesystem root, so a depth-based rule silently
    degrades to "no boundary" for a shallow manifest.

    Raises :class:`ManifestError` on schema violations.
    """
    p = Path(path)
    if not p.is_file():
        raise ManifestError(f"manifest not found: {p}")
    try:
        with p.open("rb") as fp:
            data = tomllib.load(fp)
    except tomllib.TOMLDecodeError as exc:  # type: ignore[attr-defined]
        raise ManifestError(f"{p}: TOML parse error: {exc}") from exc

    plugin = _require(data, "plugin", str(p))
    if not isinstance(plugin, dict):
        raise ManifestError(f"{p}: [plugin] must be a table")

    slug = _str(_require(plugin, "slug", f"{p}:[plugin]"), f"{p}:[plugin].slug")
    name = _str(_require(plugin, "name", f"{p}:[plugin]"), f"{p}:[plugin].name")
    kind = _str(_require(plugin, "kind", f"{p}:[plugin]"), f"{p}:[plugin].kind")
    api_version = _str(
        _require(plugin, "api_version", f"{p}:[plugin]"),
        f"{p}:[plugin].api_version",
    )

    if kind not in KIND_DIRS:
        raise ManifestError(
            f"{p}: [plugin].kind must be one of {sorted(KIND_DIRS)}, got '{kind}'"
        )

    if not _SLUG_RE.fullmatch(slug):
        raise ManifestError(
            f"{p}: [plugin].slug must match {_SLUG_RE.pattern} "
            f"(lowercase letter then lowercase alphanumerics; '-' and '_' "
            f"are reserved by tag and layer-name grammars), got '{slug}'"
        )
    if slug in RESERVED_SLUGS:
        raise ManifestError(
            f"{p}: [plugin].slug '{slug}' is reserved: it names a tag "
            f"dimension, so a member by that name reads as the dimension"
        )

    tier = "official"
    if "tier" in plugin:
        tier = _str(plugin["tier"], f"{p}:[plugin].tier")
        if tier not in TIERS:
            raise ManifestError(
                f"{p}: [plugin].tier must be one of {list(TIERS)}, got '{tier}'"
            )

    is_default = False
    if "default" in plugin:
        if not isinstance(plugin["default"], bool):
            raise ManifestError(
                f"{p}:[plugin].default: expected bool, got "
                f"{type(plugin['default']).__name__}"
            )
        is_default = plugin["default"]
        if is_default and tier != "official":
            # tag_tier() counts the base: a community default would make
            # every tag that elides it community and empty the official
            # matrix.
            raise ManifestError(
                f"{p}:[plugin].default: the default plugin of a dimension must be "
                f'tier = "official", got "{tier}"'
            )

    if api_version not in SUPPORTED_API_VERSIONS:
        accepted = sorted(SUPPORTED_API_VERSIONS)
        hint = ""
        # ``1.0`` / ``v1`` look like "the same thing" to humans but are
        # not equal strings. Surface a targeted hint so the author can
        # fix the manifest in one edit.
        normalized = api_version.lstrip("vV").rstrip()
        if normalized.endswith(".0"):
            normalized = normalized[:-2]
        if normalized in SUPPORTED_API_VERSIONS:
            hint = (
                f" (the comparison is exact-string; try "
                f'api_version = "{normalized}" instead of "{api_version}")'
            )
        raise ManifestError(
            f"{p}: [plugin].api_version '{api_version}' is not supported; "
            f"this loader accepts exactly one of {accepted}.{hint}"
        )

    capabilities = data.get("capabilities") or {}
    provides = _capabilities(
        capabilities.get("provides", []), f"{p}:[capabilities].provides",
        alternatives=False,
    )
    requires = _capabilities(
        capabilities.get("requires", []), f"{p}:[capabilities].requires",
        alternatives=True,
    )

    # One boundary for both [build] paths: a context may reach a sibling
    # top-level dir, and either way a build must not read outside it.
    anchor = p.resolve().parent
    root = Path(repo_root).resolve() if repo_root is not None else anchor
    dockerfile, version, build_args, context = _parse_build(
        _require(data, "build", str(p)), f"{p}:[build]", kind, anchor, root
    )

    if kind == "base-image":
        stray = sorted(_RUNTIME_SECTIONS & data.keys())
        if stray:
            raise ManifestError(
                f"{p}: a base-image manifest cannot declare {stray}; "
                f"nothing merges a base's runtime sections"
            )

    # Optional sections — the schema is symmetric: any kind (agent /
    # desktop / connector) may declare ports, compose overlay,
    # environment, or an announce template. Generators merge
    # contributions across all three plugins of a tag.
    ports = _parse_ports(data.get("ports"), f"{p}:[ports]")
    compose = _parse_compose(data.get("compose"), f"{p}:[compose]")
    environment = _parse_environment(data.get("environment"), f"{p}:[environment]")
    announce = _parse_announce(data.get("announce"), f"{p}:[announce]")
    ide = _parse_ide(data.get("ide"), f"{p}:[ide]")

    return PluginManifest(
        slug=slug,
        name=name,
        kind=kind,
        api_version=api_version,
        tier=tier,
        provides=provides,
        requires=requires,
        dockerfile=dockerfile,
        version=version,
        build_args=build_args,
        context=context,
        is_default=is_default,
        ports=ports,
        compose=compose,
        environment=environment,
        announce=announce,
        ide=ide,
        source_path=p,
    )
