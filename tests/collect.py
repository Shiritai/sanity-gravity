"""What test files ask of an image job, read from their collected markers.

    python -m tests.collect [PATH ...]

collects the given test files (all of tests/ when none) in this process
and prints, for each file, the JSON object

    {"<path>": {"tags": [<tag>, ...], "verify": <bool>}}

``tags`` are the target tags its image tests run on (the conftest picks
them from ``SANITY_TEST_TAGS``, as in a real run); ``verify`` says it has
a test only an image job runs that needs no image: one needing just the
daemon, or one that changes the host. A path given that does not exist,
as a file a change deletes, needs nothing.

The markers are read from collection, not from source, because the
conftest decides the tags: a test names none. Run it as its own process,
never inside another pytest session, so the conftest's per-session state
and the hermetic hooks are this run's alone.
"""
from __future__ import annotations

import contextlib
import json
import sys
from pathlib import Path

import pytest

_IMAGE_FIXTURES = ("target_tag", "target_tag_pair")


class _Recorder:
    def __init__(self) -> None:
        self.needs: dict[str, dict] = {}

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        for item in session.items:
            path = Path(item.path).relative_to(Path.cwd()).as_posix()
            needs = self.needs.setdefault(path, {"tags": set(), "verify": False})
            if any(name in getattr(item, "fixturenames", ()) for name in _IMAGE_FIXTURES):
                for mark in item.iter_markers("requires_image"):
                    needs["tags"].update(mark.args)
            elif any(item.get_closest_marker(m) for m in ("requires_docker", "mutates_host")):
                needs["verify"] = True


def collect(paths: list[str]) -> dict[str, dict]:
    """``{path: {"tags": [...], "verify": bool}}`` for ``paths``, or for
    every file collected under tests/ when ``paths`` is empty."""
    existing = [p for p in paths if Path(p).exists()]
    recorder = _Recorder()
    if existing or not paths:
        args = ["--collect-only", "-q", "-p", "no:cacheprovider", *(existing or ["tests"])]
        # pytest's report goes to stderr, so stdout carries the JSON only.
        with contextlib.redirect_stdout(sys.stderr):
            code = pytest.main(args, plugins=[recorder])
        if code not in (pytest.ExitCode.OK, pytest.ExitCode.NO_TESTS_COLLECTED):
            raise SystemExit(f"collection failed (pytest exit {int(code)})")
    for path in paths:
        recorder.needs.setdefault(path, {"tags": set(), "verify": False})
    return {
        path: {"tags": sorted(needs["tags"]), "verify": needs["verify"]}
        for path, needs in sorted(recorder.needs.items())
    }


if __name__ == "__main__":
    print(json.dumps(collect(sys.argv[1:])))
