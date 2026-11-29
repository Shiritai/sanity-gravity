"""Black-box tests for the requires_image precondition policy.

The marker policy in tests/conftest.py is test infrastructure - the
tests' tests - so it cannot be trusted to eyeballs. Each case runs a
miniature pytest session (pytester) against the real conftest source
with the docker probes stubbed, and asserts on outcomes and report
text: the exact surface a developer or CI run sees.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from sanity_gravity.core.registry import OFFICIAL_TAGS, get_registry
from sanity_gravity.domain.tags import Tag
from tests import support

pytest_plugins = ["pytester"]

_CONFTEST_UNDER_TEST = (
    Path(__file__).resolve().parent.parent / "conftest.py"
).read_text()


def _fake_docker(docker_ok: bool, images: tuple[str, ...]) -> str:
    # Rebinding after the real definitions works because
    # pytest_runtest_setup resolves the probes through module globals at
    # call time - the policy logic itself stays fully under test.
    return (
        f"\n\ndef _docker_available():\n    return {docker_ok!r}\n"
        f"\n\ndef _image_exists(image):\n    return image in {tuple(images)!r}\n"
    )


def _project(pytester, body: str, docker_ok: bool = True, images: tuple[str, ...] = (),
             path: str = "test_project"):
    pytester.makeconftest(_CONFTEST_UNDER_TEST + _fake_docker(docker_ok, images))
    pytester.makepyfile(**{path: body})


@pytest.fixture(autouse=True)
def _no_outer_run_settings(monkeypatch):
    """The CI step running this file sets these for its own run; each
    case here states the settings of the inner run it describes."""
    for name in ("SANITY_REQUIRE_IMAGES", support.TAGS_ENV, support.TIERS_ENV):
        monkeypatch.delenv(name, raising=False)


def _collected(result) -> list[str]:
    return sorted(line.split("::", 1)[1] for line in result.outlines if "::" in line)


_IMAGE_TEST = """
import pytest

def test_runs(target_tag, image):
    assert image == f"sanity-gravity:{target_tag}"
"""


_OFFICIAL_TAG_TEST = """
import pytest

@pytest.mark.requires_image("ag-xfce-kasm")
def test_boots_the_image(image):
    assert image == "sanity-gravity:ag-xfce-kasm"
"""

# gc is tier=deprecated: no CI build step ever promises its images.
_DEPRECATED_TAG_TEST = """
import pytest

@pytest.mark.requires_image("gc-none-ssh")
def test_boots_the_image(image):
    assert image == "sanity-gravity:gc-none-ssh"
"""


def test_missing_image_skips_with_build_hint(pytester, monkeypatch):
    monkeypatch.delenv("SANITY_REQUIRE_IMAGES", raising=False)
    _project(pytester, _OFFICIAL_TAG_TEST, images=())
    result = pytester.runpytest("-rs")
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(
        ["*sanity-gravity:ag-xfce-kasm not built; run ./sanity-cli build ag-xfce-kasm*"]
    )


def test_strict_env_turns_the_skip_into_a_failure(pytester, monkeypatch):
    monkeypatch.setenv("SANITY_REQUIRE_IMAGES", "1")
    _project(pytester, _OFFICIAL_TAG_TEST, images=())
    result = pytester.runpytest()
    # pytest.fail during setup reports as an error, which is the point:
    # nonzero exit, no green suite over a missing official image.
    outcomes = result.parseoutcomes()
    assert outcomes.get("passed", 0) == 0 and outcomes.get("skipped", 0) == 0
    assert outcomes.get("failed", 0) + outcomes.get("errors", 0) == 1
    assert result.ret != 0


def test_strict_env_keeps_skipping_tags_outside_the_targets(pytester, monkeypatch):
    """A job promises only the tags it built, so a missing image outside
    them under SANITY_REQUIRE_IMAGES=1 is a truthful skip, not a lie."""
    monkeypatch.setenv("SANITY_REQUIRE_IMAGES", "1")
    monkeypatch.setenv(support.TAGS_ENV, " ".join(OFFICIAL_TAGS))
    _project(pytester, _DEPRECATED_TAG_TEST, images=())
    result = pytester.runpytest("-rs")
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(
        ["*sanity-gravity:gc-none-ssh not built; run ./sanity-cli build gc-none-ssh*"]
    )


def test_present_image_runs_normally(pytester, monkeypatch):
    monkeypatch.delenv("SANITY_REQUIRE_IMAGES", raising=False)
    _project(pytester, _OFFICIAL_TAG_TEST, images=("sanity-gravity:ag-xfce-kasm",))
    pytester.runpytest().assert_outcomes(passed=1)


def test_requires_image_implies_requires_docker_for_selection(pytester, monkeypatch):
    """``-m "not requires_docker"`` is the no-daemon selection, so an
    image test must drop out of it without spelling both markers."""
    monkeypatch.delenv("SANITY_REQUIRE_IMAGES", raising=False)
    _project(pytester, _OFFICIAL_TAG_TEST + "\n\ndef test_hermetic():\n    pass\n")
    result = pytester.runpytest("-m", "not requires_docker", "-v")
    result.assert_outcomes(passed=1, deselected=1)
    result.stdout.fnmatch_lines(["*::test_hermetic PASSED*"])


# ---- parametrization over the target tags ---------------------------------


def test_target_tags_come_from_the_env(pytester, monkeypatch):
    monkeypatch.setenv(support.TAGS_ENV, "cx-none-ssh cc-none-ssh")
    _project(pytester, _IMAGE_TEST)
    result = pytester.runpytest("--collect-only", "-q")
    assert _collected(result) == ["test_runs[cc-none-ssh]", "test_runs[cx-none-ssh]"]


def test_unknown_target_tag_is_a_usage_error(pytester, monkeypatch):
    monkeypatch.setenv(support.TAGS_ENV, "cx-none-shh")
    _project(pytester, _IMAGE_TEST)
    result = pytester.runpytest("--collect-only", "-q")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*SANITY_TEST_TAGS names unknown tags:*cx-none-shh*"])


def test_a_plugin_directory_takes_only_tags_with_its_plugin(pytester, monkeypatch):
    monkeypatch.setenv(support.TAGS_ENV, "cx-none-ssh cx-xfce-kasm cc-none-ssh")
    _project(pytester, _IMAGE_TEST, path="plugins/agents/cx/test_cx")
    result = pytester.runpytest("--collect-only", "-q")
    assert _collected(result) == ["test_runs[cx-none-ssh]", "test_runs[cx-xfce-kasm]"]


def test_tag_provides_keeps_tags_with_every_capability(pytester, monkeypatch):
    monkeypatch.setenv(support.TAGS_ENV, "cx-none-ssh cx-xfce-ssh cx-xfce-kasm")
    _project(pytester, """
import pytest

@pytest.mark.tag_provides("display", "remote-gui")
def test_runs(image):
    pass
""")
    result = pytester.runpytest("--collect-only", "-q")
    assert _collected(result) == ["test_runs[cx-xfce-kasm]"]


def test_an_unknown_capability_is_a_usage_error(pytester, monkeypatch):
    monkeypatch.setenv(support.TAGS_ENV, "cx-xfce-kasm")
    _project(pytester, """
import pytest

@pytest.mark.tag_provides("remote_gui")
def test_runs(image):
    pass
""")
    result = pytester.runpytest()
    assert result.ret != 0
    result.stdout.fnmatch_lines(["*tag_provides names unknown capabilities*remote_gui*"])


def test_a_pair_test_puts_every_tag_in_a_pair(pytester, monkeypatch):
    monkeypatch.setenv(support.TAGS_ENV, "cx-none-ssh cc-none-ssh oc-none-ssh")
    _project(pytester, """
def test_runs(target_tag_pair):
    assert len(set(target_tag_pair)) == 2
""")
    result = pytester.runpytest("--collect-only", "-q")
    assert _collected(result) == [
        "test_runs[cc-none-ssh+oc-none-ssh]", "test_runs[cx-none-ssh+cc-none-ssh]",
    ]


def test_no_matching_target_tag_skips(pytester, monkeypatch):
    monkeypatch.setenv(support.TAGS_ENV, "cx-none-ssh")
    _project(pytester, _IMAGE_TEST, path="plugins/agents/dsh/test_dsh")
    result = pytester.runpytest("-rs")
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(["*no target tag with agent dsh in cx-none-ssh*"])


def test_strict_env_fails_a_missing_target_tag(pytester, monkeypatch):
    monkeypatch.setenv("SANITY_REQUIRE_IMAGES", "1")
    monkeypatch.setenv(support.TAGS_ENV, "cx-none-ssh cc-none-ssh")
    _project(pytester, _IMAGE_TEST, images=("sanity-gravity:cx-none-ssh",))
    result = pytester.runpytest()
    outcomes = result.parseoutcomes()
    assert outcomes.get("passed") == 1
    assert outcomes.get("failed", 0) + outcomes.get("errors", 0) == 1


def test_a_tier_outside_the_run_skips_with_its_tier(pytester, monkeypatch):
    """An image test takes its tag's tier, another plugin-directory test
    its plugin's, and a test with neither always runs."""
    monkeypatch.setenv(support.TAGS_ENV, "cx-none-ssh gc-none-ssh")
    monkeypatch.setenv(support.TIERS_ENV, "official")
    _project(pytester, _IMAGE_TEST, images=("sanity-gravity:cx-none-ssh",))
    pytester.makepyfile(**{
        "plugins/agents/dsh/test_dsh": "def test_dsh():\n    pass\n",
        "test_kernel": "def test_kernel():\n    pass\n",
    })
    result = pytester.runpytest("-v", "-rs")
    result.assert_outcomes(passed=2, skipped=2)
    result.stdout.fnmatch_lines([
        "*test_dsh.py::test_dsh SKIPPED*",
        "*test_kernel.py::test_kernel PASSED*",
        "*test_project.py::test_runs?cx-none-ssh? PASSED*",
        "*test_project.py::test_runs?gc-none-ssh? SKIPPED*",
        "*tier community is not in SANITY_TEST_TIERS=official",
        "*tier deprecated is not in SANITY_TEST_TIERS=official",
    ])


def test_default_targets_cover_every_plugin():
    """With neither variable set, every plugin is in some target tag, so
    no plugin's image tests are left without a tag to run on."""
    targets = [Tag.parse(t) for t in support.default_target_tags()]
    covered = {plugin for tag in targets for plugin in support.tag_plugins(tag)}
    every = {(m.kind, m.slug) for m in get_registry().all_manifests()}
    assert every - covered == set()
    assert set(OFFICIAL_TAGS) <= set(support.default_target_tags())
