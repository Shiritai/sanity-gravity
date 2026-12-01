import time


class TestClaudeCodeAgent:
    """Integration tests for cc (Claude Code) agent containers."""

    def test_cc_claude_binary_exists(self, clean_container, docker_cli, host_env, image):
        """Claude Code uses official installer (standalone binary, no Node.js required)."""
        container_name = clean_container("sanity-test-cc-binary")
        docker_cli.run_container(name=container_name, image=image, env=host_env)
        time.sleep(2)

        result = docker_cli.exec(container_name, "which claude")
        assert "/claude" in result.stdout.strip()

    def test_cc_claude_installed(self, clean_container, docker_cli, host_env, image):
        container_name = clean_container("sanity-test-cc-claude")
        docker_cli.run_container(name=container_name, image=image, env=host_env)
        time.sleep(2)

        result = docker_cli.exec(container_name, "claude --version")
        version = result.stdout.strip()
        assert version, "claude --version returned empty"
        assert "Claude Code" in version or version[0].isdigit(), f"Unexpected version output: {version}"

    def test_cc_claude_accessible_as_user(self, clean_container, docker_cli, host_env, image):
        """claude binary must be executable by non-root user (not just root)."""
        container_name = clean_container("sanity-test-cc-user-exec")
        docker_cli.run_container(name=container_name, image=image, env=host_env)
        time.sleep(2)

        result = docker_cli.exec(container_name, "claude --version", user=host_env["HOST_USER"])
        version = result.stdout.strip()
        assert version, "claude --version returned empty as non-root user"
        assert "Claude Code" in version or version[0].isdigit(), f"Unexpected version output: {version}"
