"""Integration tests for the ``none`` desktop: a tag without a desktop.

``none`` installs nothing and sets ``DISPLAY`` empty, so a GUI-aware
tool in the sandbox sees no display to reach for. Runs on every target
tag with no desktop, whatever its agent.
"""
import time


def test_display_is_empty(clean_container, docker_cli, host_env, image):
    container_name = clean_container("sanity-test-headless")
    docker_cli.run_container(name=container_name, image=image, env=host_env)
    time.sleep(2)

    result = docker_cli.exec(container_name, "printenv DISPLAY", user=host_env["HOST_USER"])
    assert result.stdout.strip() == "", (
        f"DISPLAY should be empty in headless mode, got: {result.stdout.strip()}"
    )
