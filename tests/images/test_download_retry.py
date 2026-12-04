"""The retry every apt-get download in an image build goes through.

Ubuntu's archive timing out for 40 s failed the first layer of two
amd64 builds, and Google's repo and the PPA answer 5xx for minutes at a
time. apt's own Acquire::Retries does not cover that: one apt-get that
failed to connect keeps failing for the rest of its run, so the base
image stages a script that starts a new process per attempt, and every
Dockerfile calls it; the release build's pushes to ghcr.io go through
it too. No image is built here; these pin the script's behaviour and
that no download or push step bypasses it.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
import yaml

from tests.support import REPO_ROOT, dockerfile_lines

#: Where the base image puts the script; Dockerfiles spell this path.
RETRY = "/usr/local/lib/sanity-gravity/retry"
STAGED = REPO_ROOT / "sandbox" / "rootfs" / RETRY.lstrip("/")
INSTALLER = (
    REPO_ROOT / "sandbox" / "rootfs" / "usr" / "local" / "lib"
    / "sanity-gravity" / "install-browser.sh"
)

#: The apt-get verbs that download.
DOWNLOADS = frozenset({"update", "install", "upgrade", "dist-upgrade", "full-upgrade"})


@pytest.mark.parametrize(("failures", "rc", "calls"), [(0, 0, 1), (2, 0, 3), (9, 100, 5)])
def test_retry_rides_out_an_unreachable_archive(tmp_path, failures, rc, calls):
    """A download is tried up to five times, 30 s apart and doubling;
    past that the build fails with the command's own exit status."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "calls"
    (bindir / "apt-get").write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> {log}\n'
        f'[ "$(wc -l < {log})" -gt {failures} ] || exit 100\n'
    )
    waits = tmp_path / "waits"
    waits.touch()
    (bindir / "sleep").write_text(f'#!/bin/sh\necho "$1" >> {waits}\n')
    for stub in bindir.iterdir():
        stub.chmod(0o755)
    result = subprocess.run(
        ["sh", str(STAGED), "apt-get", "install", "-y", "chromium"],
        env={"PATH": f"{bindir}:/usr/bin:/bin"},
        capture_output=True, text=True,
    )
    assert result.returncode == rc
    assert log.read_text().splitlines() == ["install -y chromium"] * calls
    assert waits.read_text().split() == ["30", "60", "120", "240"][: calls - 1]


def test_the_base_stages_the_script_before_its_first_download():
    """Every layer above the base finds the script at ``RETRY``; the base
    itself needs it before ``COPY rootfs /``, so it copies it first."""
    lines = [line.strip() for line in dockerfile_lines(REPO_ROOT / "sandbox" / "Dockerfile.base")]
    copy = lines.index(f"COPY rootfs{RETRY} {RETRY}")
    first_apt = next(i for i, line in enumerate(lines) if "apt-get" in line.split())
    assert copy < first_apt
    assert STAGED.stat().st_mode & 0o111, "the staged script must be executable"


def _commands(path: Path) -> list[str]:
    """Each logical line of a Dockerfile or shell script, comments
    stripped and backslash continuations joined."""
    joined = re.sub(r"\\\n", " ", "\n".join(dockerfile_lines(path)))
    return joined.splitlines()


def _downloads(path: Path) -> list[tuple[str, list[str]]]:
    """Each apt-get call that downloads: the word before it and the
    words of its own command, up to the next ``&&``, ``;`` or ``|``."""
    found = []
    for line in _commands(path):
        words = line.split()
        for i, word in enumerate(words):
            if word != "apt-get":
                continue
            rest = []
            for w in words[i + 1:]:
                if w in {"&&", "||", ";", "|"} or w.endswith(";"):
                    break
                rest.append(w)
            verb = next((w for w in rest if not w.startswith("-")), "")
            if verb in DOWNLOADS:
                found.append((words[i - 1] if i else "", rest))
    return found


def _sources() -> list[Path]:
    return [
        REPO_ROOT / "sandbox" / "Dockerfile.base",
        *sorted((REPO_ROOT / "plugins").glob("*/*/Dockerfile")),
    ]


@pytest.mark.parametrize("path", _sources(), ids=lambda p: str(p.relative_to(REPO_ROOT)))
def test_every_download_in_a_dockerfile_goes_through_the_retry(path):
    for before, rest in _downloads(path):
        assert before == RETRY, f"apt-get {' '.join(rest)}"
        if "update" in rest:
            assert "--error-on=any" in rest, f"apt-get {' '.join(rest)}"


def test_the_browser_installer_uses_the_same_retry():
    """install-browser.sh names it ``retry``, a function calling ``RETRY``."""
    script = INSTALLER.read_text(encoding="utf-8")
    assert f'{RETRY} "$@"' in script
    downloads = _downloads(INSTALLER)
    assert downloads
    for before, rest in downloads:
        assert before == "retry", f"apt-get {' '.join(rest)}"
        if "update" in rest:
            assert "--error-on=any" in rest, f"apt-get {' '.join(rest)}"


def test_the_guard_sees_a_bare_download(tmp_path):
    """The scan finds an unwrapped call inside a chained RUN."""
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text(
        "FROM scratch\n"
        f"RUN {RETRY} apt-get update --error-on=any && \\\n"
        "    apt-get install -y --no-install-recommends jq && \\\n"
        "    apt-get clean\n"
    )
    assert [before for before, _ in _downloads(dockerfile)] == [RETRY, "&&"]


def test_the_release_build_pushes_through_the_retry():
    """ghcr.io failed one arm64 push of a release with "unknown blob";
    pushing the same image again goes through."""
    steps = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "_build.yml").read_text(encoding="utf-8")
    )["jobs"]["build-all"]["steps"]
    script = next(s["run"] for s in steps if s.get("name") == "Push final images")
    pushes = [line.split() for line in script.splitlines() if "docker push" in line]
    assert pushes
    for words in pushes:
        assert words[:3] == [f"./sandbox/rootfs{RETRY}", "docker", "push"], " ".join(words)
