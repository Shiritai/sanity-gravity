# Contributing to Sanity-Gravity

Thanks for your interest. Sanity-Gravity is a manifest-driven sandbox builder:
almost everything a contributor wants to add - a new agent, a new desktop, a new
connector - is **data plus a Dockerfile**, with no Python changes. The sections
below cover the development loop, the plugin path, and the (rarer, heavier) path
for adding a whole new tag dimension.

## Development setup

**Requirements**: Docker (with Compose v2), Python >= 3.11, and `git`.
Python 3.11 is a hard floor - the manifest loader uses the stdlib `tomllib`.

```bash
git clone https://github.com/shiritai/sanity-gravity.git
cd sanity-gravity
python -m venv .venv && source .venv/bin/activate
pip install -e ".[test]"   # the package + pytest, hypothesis, requests, urllib3
```

Install through the `test` extra rather than hand-picking packages: CI installs
the exact same way (`pip install -e ".[test]"`), so a dependency added to
`pyproject.toml` reaches CI without editing YAML - a contract test
(`tests/guards/test_packaging_contract.py`) enforces that there is no second,
hand-copied dependency list.

Repository layout:

| Path | What lives there |
|:-----|:-----------------|
| `plugins/<kind>/<slug>/` | Every base, agent, desktop, and connector: `manifest.toml` + `Dockerfile` (+ optional `hooks.py`, `rootfs/`); a base under `base-images/` has only a manifest that points at `sandbox/` |
| `sandbox/` | The shared base Dockerfile (`Dockerfile.base`) and `rootfs/` overlay that each base-image plugin points at |
| `sanity_gravity/` | The CLI package - `domain/` (value objects: tags, naming, plans), `plugins/` (manifest + registry), `hooks/` (per-verb phase logic), `verbs/`, `cli/` |
| `sanity-cli` | Entry point wrapper around `sanity_gravity.cli.main` |
| `config/` | Generated compose files, one per tag (gitignored - never hand-edit) |
| `tests/` | See "Running tests" |
| `docs/` | Architecture, tag system, CLI reference, CI/CD, Bring Your Own Agent |

## Running tests

```bash
python -m pytest -m "not requires_docker"   # all tests that need no daemon (CI's hermetic job)
python -m pytest tests/plugins/agents/cx    # one plugin's tests, hermetic and image
./sanity-cli test                           # the whole suite, as CI's image jobs run it
```

A test's directory says which unit it verifies:

| Directory | What it verifies |
|:----------|:-----------------|
| `tests/plugins/<kind>/<slug>/` | One plugin, parallel to `plugins/<kind>/<slug>/`: its manifest, Dockerfile, rootfs scripts and installed tools |
| `tests/plugins/` | Contracts across plugins, such as every `display` plugin shipping a session launcher |
| `tests/images/` | `sandbox/` and what every tag must do: boot, user mapping, the browser |
| `tests/guards/` | The repo's own rules, read from source, workflows and docs, and the test machinery itself |
| `tests/kernel/<layer>/` | The `sanity_gravity/` package, one directory per layer (`domain/`, `core/`, ..., `cli/`): a file sits in the layer of the module it verifies |

A test says what it needs from the host with one of three markers:

```python
requires_image("<tag>")           # a built image (implies docker); set by the conftest
@pytest.mark.requires_docker      # needs the Docker daemon only
@pytest.mark.mutates_host         # changes host state
```

`requires_image` adds `requires_docker` when tests are collected, so
`-m "not requires_docker"` leaves out every test that needs the daemon.

**Hermetic tests.** A test with none of the three markers is hermetic: it does
not run `docker` or `systemctl`, and it writes only under pytest's temp
directories (`tmp_path`, and `tempfile`, which points there during the test),
the tool caches (`.pytest_cache`, `.hypothesis`, `.import_linter_cache`,
`__pycache__`) and `/dev/null`. This is checked on every run:
`tests/hermetic.py` records each `docker` or `systemctl` call (in the test
process, and in child processes through stub commands put first on `PATH`) and
each write outside those directories, and the test fails at teardown with the
list. Fake the boundary instead: the `fake_proc` fixture for commands, a fake
`HOME` under `tmp_path` for files in the home directory. A unit test that needs
a plugin tree builds one under `tmp_path` and loads it with
`PluginRegistry.from_dir(...)` rather than reaching for the real `plugins/`
directory. Hermetic tests do not use the network either; that one is not
checked. CI's `hermetic` job also runs them with `HOME` set to an empty
directory and fails if the run leaves anything in that `HOME` or in the
checkout besides tool caches.

**`mutates_host` tests** change the machine they run on: the SSH agent proxy
round trip rewrites and restarts the `sanity-gravity-proxy` systemd user unit.
They run only with `SANITY_DISPOSABLE_HOST=1` and are skipped everywhere else.
Set it only on a machine you can throw away: CI sets it; locally, use a VM.

**Integration tests** run against locally built images and declare what they
need with one of the three markers. A test with no marker is hermetic, and
`tests/hermetic.py` fails it if it touches docker anyway.

`requires_image` marker semantics:

- **Locally (default)**: if `sanity-gravity:cx-none-ssh` is not present, the
  test is **skipped** on that tag with an actionable reason -
  `run ./sanity-cli build cx-none-ssh`. You never have to build the whole
  matrix to work on one agent.
- **In CI (`SANITY_REQUIRE_IMAGES=1`)**: a missing image is a **failure**, not
  a skip. This is deliberate: a broken build step must not silently turn the
  integration suite green by skipping everything. CI sets `SANITY_TEST_TAGS`
  to the tags it built, so no test asks for an image the job never promised.

**Which tags an image test runs on.** An image test names no tag; writing
`requires_image` in a test is a collection error. It takes the `target_tag`
fixture (a `Tag`) or the `image` fixture (its image ref), or `target_tag_pair`
for a test that needs two, and the conftest runs it once on every target tag
that fits it, each run marked `requires_image("<tag>")`:

- In `tests/plugins/<kind>/<slug>/`, a tag fits when it contains that plugin.
- `@pytest.mark.tag_provides("display")` keeps the tags whose plugins provide
  every named capability.
- The target tags are `SANITY_TEST_TAGS` (space- or comma-separated), and by
  default every official tag plus one tag per community or deprecated plugin,
  so every plugin's image tests have a tag to run on.
- A test that needs two tags runs on consecutive target tags: the 1st and 2nd,
  the 2nd and 3rd, and so on.

`SANITY_TEST_TIERS=official` (CI's setting) keeps only that tier: an image test
takes its tag's tier, any other test in a plugin's directory that plugin's, and
the rest always run. Unset, every tier runs.

Build what you need first:

```bash
./sanity-cli build ag-xfce-kasm      # one tag
./sanity-cli build all               # the whole official matrix (slow);
                                     # also the default when no tag is given
```

> **Note.** The `image` fixture is the single way a test gets an image. Do not
> hand-roll `docker image inspect` guards or module-level `pytest.mark.skipif`
> for this - `tests/guards/test_matrix_guards.py` reads the collected markers
> to check that every official tag has an image test.

## Adding an agent, desktop, or connector

This is the common case and it needs **no Python**: a directory, a
`manifest.toml`, and a `Dockerfile`. The full walkthrough - manifest fields,
capabilities, ports, tiers, announce templates - is in
[Bring Your Own Agent](docs/bring-your-own-agent.md); the authoritative schema
reference is the module docstring of `sanity_gravity/plugins/manifest.py`.

Checklist for the common case:

1. `mkdir -p plugins/<kind>/<slug>/` (`<kind>` is `agents`, `desktops`, `connectors`, or `base-images`; `<slug>` must match `^[a-z][a-z0-9]*$` - `-` and `_` are taken by the tag and layer-name grammars, and `base` is reserved for naming hygiene only: it names a tag dimension, so a member called `base` would read as the dimension).
2. Write `manifest.toml` (`[plugin]`, `[capabilities]`, `[build]`, plus any of
   the optional `[ports.*]` / `[compose]` / `[environment]` / `[announce]` /
   `[ide]` sections).
3. Write `Dockerfile`. It receives `--build-arg BASE_IMAGE=<parent layer>` from the planner; a root kind (a base) gets its `BASE_IMAGE` from its own manifest's `[build].version` instead. Pin any upstream package by digest or version, and write every pin in the manifest only: the upstream version the slug names as `[build].version` (passed as `VERSION`), any other version, build id or checksum in `[build.args]` (passed under its own name). The Dockerfile declares each with an `ARG` that has no default and reads it. `tests/plugins/test_pins.py` fails on a pin-shaped literal (40+ hex digits, an `x.y.z` version, a 12+ digit number) anywhere in the Dockerfile or the build context, comments aside, and on an `ARG` the manifest does not pass.
4. Start at `tier = "community"` (see "Support tiers").
5. Verify: `./sanity-cli build <your tag>` then `./sanity-cli up -v <your tag>`.
6. Add image tests under `tests/plugins/<kind>/<slug>/` that take the `image` fixture; they run on every tag with your plugin.
7. Update `docs/tags.md` (the dimension tables) and the README tag table. An agent or connector row's Version cell is the manifest's `[build].version`, or `unpinned` without one; `tests/guards/test_tags_doc.py` holds the cells equal to the manifests, so name no version in the row's prose.

## Adding a dimension

Adding a whole new **dimension** to the tag grammar (as opposed to a new member
of an existing one) is a rare, deliberate change: it multiplies the matrix and
touches the naming grammar. Work through every item - each one exists because
skipping it has produced a real defect before.

1. **Value object first.** Add the dimension as a field on `Tag`
   (`sanity_gravity/domain/tags.py`). A tag is one identity; a string is one of
   its renderings. Never let the new dimension travel through the codebase as a
   bare string, and never add a `split("-")` to recover it - if you need the
   agent, you write `tag.agent`.
2. **Naming, not f-strings.** Every derived name - image, compose service,
   container, env var, volume, compose file, GHCR ref, layer - comes from the
   `Naming` object (`sanity_gravity/domain/naming.py`). If the new dimension
   changes how a name is rendered, change the one method that renders it. A
   hand-written f-string that embeds a tag fails
   `tests/guards/test_naming_guard.py`, and `layer`/`parse_layer` must stay
   mutually inverse (a Hypothesis round-trip property asserts exactly that).
3. **Compatibility is data.** Express any cross-dimension constraint as `provides` / `requires` capability strings in the manifests. The solver is a pure set operation over the union of a tag's plugins (`sanity_gravity/domain/capability.py`) - it never learns member names. A requirement may list alternatives, `"ubuntu:noble|debian:bookworm"`, met when any one of them is provided (Debian's `Depends: a | b`). If you find yourself adding an `if` to the kernel to express "X only works on Y", you are writing a capability by hand: name it, declare it, delete the `if`.
4. **Member differences go in the manifest.** Two plugins of the same kind that differ only by a pinned upstream ref must share one Dockerfile and differ by one manifest field (`[build].version`, digest-pinned, root kinds only - every non-root layer gets its parent from the build plan). Two near-identical Dockerfiles is the symptom of a missing manifest field - add the field instead. `plugins/base-images/` is the live example: `ubuntu` and `debian` share `sandbox/Dockerfile.base` and differ only by `[build].version`.
5. **State the default twice, and pin the two together.** If the dimension is elidable from the tag string, its default is stated twice on purpose: as manifest data (`[plugin].default = true` on that member, official tier only) and as a grammar constant (`DEFAULT_BASE` in `sanity_gravity/domain/tags.py`), because `Tag.parse` and `str(tag)` must stay inverse without a registry lookup. The registry refuses to load a tree where the two differ: the flag on any other member, on no member, or on a kind that is never elided.
6. **Smoke test the new axis.** At least one image test per new dimension
   member, in its `tests/plugins/<kind>/<slug>/`. Official-tier tags no image
   test reaches fail `tests/guards/test_matrix_guards.py`.
7. **Document it.** `docs/tags.md` (grammar + dimension table),
   `docs/cli-reference.md` (any new flag), `docs/architecture.md` (if the build
   graph changed), and the README tag table.

## Support tiers

Every manifest may carry a `tier` in `[plugin]` (default: `official`). A tag's
tier is the **most restrictive** tier among its plugins - one community
component makes the whole tag community, because a final image embeds all of
its layers.

| Tier | Local `build` / `up` | CI build + verify | Published to GHCR | `pull` |
|:-----|:---------------------|:------------------|:------------------|:-------|
| `official` | Yes | Yes | Yes | Yes |
| `community` | Yes | No | No | No - build locally |
| `deprecated` | Yes, with a warning | No | No | No |

**New plugins start at `community`.** Promotion to `official` is a separate,
reviewable change that must come with: an integration smoke test and a passing
local `build` + `up`.

Two guards in `tests/guards/test_matrix_guards.py` keep official-tier coverage honest: every official tag must have at least one image test that collection reaches and a lint that forbids prefix- or suffix-matching tag lists (`t.startswith("ag-")` goes silently blind the moment another dimension prefixes the tag, `t.endswith("-ssh")` the moment a tag spells out its base - filter via `resolve_tag(t).<dim>` instead).

## Code style

- **Python**: PEP 8, 4-space indent, `from __future__ import annotations`,
  type hints on public functions. Modules carry a docstring explaining *why*
  the module exists, not a restatement of its name. `ruff check .` must pass
  (the config lives in `pyproject.toml`; CI's `hermetic` job runs it on every
  PR and every push to `main`).
- **Errors**: raise; do not `sys.exit` outside `sanity_gravity/cli/`. Library
  code that fails must raise an exception carrying an actionable hint; the CLI
  entry point is the only place that renders an error and picks an exit code.
  An empty return value means "this domain object does not exist", never
  "something went wrong".
- **Shell**: `#!/bin/bash` or `#!/bin/sh`, POSIX-compatible where practical,
  `set -euo pipefail` in non-trivial scripts.
- **Dockerfiles**: pin upstream images by digest and packages by version.
  Prefer a pinned tarball or distro package over `curl | sh` installers, and
  never execute the agent binary at build time (images cross-build under
  qemu) - see [Bring Your Own Agent](docs/bring-your-own-agent.md) for the
  full conventions.
- **Secrets**: plugins never declare `[environment]` entries that forward host
  API keys into the sandbox. Authentication happens in-container.

## Submitting a pull request

**Issue first.** For anything beyond a trivial fix (a typo, an obvious
one-line bug), open an issue before writing code and agree on the direction
there. A PR that arrives unannounced can be well-built and still roadmap-wrong;
the issue is where that mismatch is cheap to resolve.

**One PR, one base: `main`.** Every PR is based on `main` and must be able to
merge on its own. Do not stack a PR on another unmerged PR's branch: a stacked
PR cannot be reviewed in isolation, needs retargeting every time its base
moves, and blocks on everything below it. When a change is too large for one
PR, split it into consecutive PRs that each target `main` - land the first,
rebase, open the next. Maintainer-run refactor series follow the same rule:
they are published one PR at a time against `main`, each independently green,
never as an open chain.

1. Branch from `main`.
2. Keep the change focused: one concern per PR. Mechanical refactors and
   behavior changes go in separate commits (ideally separate PRs).
3. Run `python -m pytest -m "not requires_docker"` locally; run the image tests
   for the tags you touched.
4. Write a commit message that states the *why*. The subject line follows
   `type(scope): imperative summary` (e.g. `fix(manifest): reject plugin slugs
   outside ^[a-z][a-z0-9]*$`).
5. In the PR description: what changed, why, how you verified it, and - if you
   touched the matrix, the tag grammar, or CI - what the budget impact is.
6. Include screenshots for changes to the desktop or IDE experience.

Every PR must pass three checks: `hermetic`, `verify-x64 / build-and-verify`
and `verify-arm64 / build-and-verify`. A PR that only touches `README*.md`,
`CONTRIBUTING.md`, `LICENSE`, `SECURITY.md`, `assets/` or `docs/` builds no
images; both verify checks then report as skipped, which counts as passing.

By contributing you agree that your contributions are licensed under the
repository's Apache-2.0 license.
