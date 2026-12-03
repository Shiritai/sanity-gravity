import time

import pytest

from tests import support
from tests.utils import wait_for_desktop

# The desktop layers install the browser; a headless tag has none.
pytestmark = pytest.mark.tag_provides("display")

MARKER = "sanity-gravity-dom"
PAGE = f"data:text/html,<p>{MARKER}</p>"


class TestChrome:
    def test_chrome_launch(self, clean_container, docker_cli, host_env, image):
        """
        Verify that Google Chrome can launch in headless mode within the container.
        This ensures that necessary environment requirements (DBus, machine-id) are met.
        """
        container_name = clean_container("sanity-test-chrome")

        # We run the container with a specific command overlapping the default CMD.
        # However, entrypoint.sh uses `exec "$@"` so passing the chrome command
        # as arguments to `docker run` will let entrypoint.sh set up the environment
        # (machine-id, dbus) and then execute chrome.

        env = support.image_environment(image, host_env)
        env_flags = " ".join([f"-e {k}='{v}'" for k, v in env.items()])

        # The page is inline, not a website: what is tested is that Chrome
        # starts and renders, and a page from the internet made the test
        # fail whenever the runner's network did (exit 0, nothing dumped).
        cmd = (
            f"docker run --name {container_name} --rm "
            f"{env_flags} "
            f"--shm-size=512m "
            f"{image} "
            f"google-chrome --headless --dump-dom --disable-gpu '{PAGE}'"
        )

        result = docker_cli.run(cmd)

        # 1. Verify exit code is 0 (success)
        assert result.returncode == 0, f"Chrome failed to launch. Stderr: {result.stderr}"

        # 2. Verify output content
        # Chrome might print some DBus errors to stderr even on success in headless,
        # so we focus on stdout having the expected DOM.
        assert MARKER in result.stdout, "Chrome did not return expected DOM content"
        assert "</html>" in result.stdout

    @pytest.mark.tag_provides("remote-gui")
    def test_chrome_cli_startup(self, clean_container, docker_cli, host_env, target_tag, image):
        """Verify that chrome-related commands (stable/safe) can start a chrome instance normally."""
        container_name = clean_container("sanity-test-chrome-cli")
        docker_cli.run_container(name=container_name, image=image, env=host_env)
        assert wait_for_desktop(container_name, target_tag.connector)
        time.sleep(5)
        user = host_env["HOST_USER"]

        # Test wrapper version output
        res_safe = docker_cli.exec(container_name, f"su - {user} -c 'DISPLAY=:1 google-chrome-safe --version'")
        assert res_safe.returncode == 0, f"google-chrome-safe failed: {res_safe.stderr}"

        # Test symlink stable version output
        res_stable = docker_cli.exec(container_name, f"su - {user} -c 'DISPLAY=:1 google-chrome-stable --version'")
        assert res_stable.returncode == 0, f"google-chrome-stable failed: {res_stable.stderr}"

        # Ensure browser does not crash instantly without sandbox
        res_run = docker_cli.exec(container_name, f"su - {user} -c 'DISPLAY=:1 timeout 2 google-chrome-safe chrome://version; echo EXIT_$?'")
        # timeout exits with 124 if it successfully times out the running process
        assert "EXIT_124" in res_run.stdout, f"Browser crashed or exited prematurely: {res_run.stderr}"
