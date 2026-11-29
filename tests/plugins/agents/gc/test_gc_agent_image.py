import time


class TestGeminiCLIAgent:
    """Integration tests for gc (Gemini CLI) agent containers."""

    def test_gc_node_installed(self, clean_container, docker_cli, host_env, image):
        container_name = clean_container("sanity-test-gc-node")
        docker_cli.run_container(name=container_name, image=image, env=host_env)
        time.sleep(2)

        result = docker_cli.exec(container_name, "node --version")
        assert result.stdout.strip().startswith("v")

    def test_gc_gemini_installed(self, clean_container, docker_cli, host_env, image):
        container_name = clean_container("sanity-test-gc-gemini")
        docker_cli.run_container(name=container_name, image=image, env=host_env)
        time.sleep(2)

        result = docker_cli.exec(container_name, "gemini --version")
        # Should output a version string like "0.37.1"
        version = result.stdout.strip()
        assert version, "gemini --version returned empty"
        assert version[0].isdigit(), f"Unexpected version output: {version}"

    def test_gc_gemini_accessible_as_user(self, clean_container, docker_cli, host_env, image):
        """gemini binary must be executable by non-root user (not just root)."""
        container_name = clean_container("sanity-test-gc-user-exec")
        docker_cli.run_container(name=container_name, image=image, env=host_env)
        time.sleep(2)

        result = docker_cli.exec(container_name, "gemini --version", user=host_env["HOST_USER"])
        version = result.stdout.strip()
        assert version, "gemini --version returned empty as non-root user"
        assert version[0].isdigit(), f"Unexpected version output: {version}"
