"""Integration tests for the ``oc`` (OpenCode CLI) agent image.

The agent slug is the 2-char ``oc``; the installed binary is
``opencode``. Spins up every target tag with oc and asserts the
OpenCode CLI is installed and runnable by the non-root sandbox user.
OpenCode's installer stages a single Bun-compiled binary under the
root-only ``/root/.opencode``; the plugin copies it onto
``/usr/local/bin``, and these tests are the regression guard for that
world-executable install (the build itself never runs the binary --
Bun executables are unreliable under qemu cross-builds).
"""
import time


class TestOpenCodeCLIAgent:
    """Integration tests for oc (OpenCode CLI) agent containers."""

    def test_oc_binary_exists(self, clean_container, docker_cli, host_env, image):
        """OpenCode ships as a standalone Bun binary (no Node.js required)."""
        container_name = clean_container("sanity-test-oc-binary")
        docker_cli.run_container(name=container_name, image=image, env=host_env)
        time.sleep(2)

        result = docker_cli.exec(container_name, "which opencode")
        assert "/opencode" in result.stdout.strip()

    def test_oc_opencode_installed(self, clean_container, docker_cli, host_env, image):
        container_name = clean_container("sanity-test-oc-version")
        docker_cli.run_container(name=container_name, image=image, env=host_env)
        time.sleep(2)

        result = docker_cli.exec(container_name, "opencode --version")
        version = result.stdout.strip()
        assert version, "opencode --version returned empty"
        # e.g. "1.17.15" -- a bare semver, no product prefix
        assert version[0].isdigit(), f"Unexpected version output: {version}"

    def test_oc_opencode_accessible_as_user(self, clean_container, docker_cli, host_env, image):
        """opencode must be executable by the non-root user, not just root.

        Regression guard: the upstream installer stages everything under
        /root/.opencode (mode 700); only the copy onto /usr/local/bin
        makes the binary reachable for the sandbox user.
        """
        container_name = clean_container("sanity-test-oc-user-exec")
        docker_cli.run_container(name=container_name, image=image, env=host_env)
        time.sleep(2)

        result = docker_cli.exec(
            container_name, "opencode --version", user=host_env["HOST_USER"]
        )
        version = result.stdout.strip()
        assert version, "opencode --version returned empty as non-root user"
        assert version[0].isdigit(), f"Unexpected version output: {version}"
