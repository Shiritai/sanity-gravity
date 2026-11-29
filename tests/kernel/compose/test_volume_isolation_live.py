"""Live counterpart of the unit-level volume-isolation tests: two tags
in one project write to their own homes and must never see each other's
data. The compose-level declarations are pinned in
``tests/unit/test_volume_isolation.py``; this boots the real thing.
"""
import getpass
import os
import subprocess
import time

from sanity_gravity.domain.naming import Naming


def test_volume_isolation_runtime(tmpdir, target_tag_pair):
    """Run two agents in the SAME project and verify they do not
    overwrite each other's home volume files."""
    username = getpass.getuser()
    project_name = "test-iso-runtime"
    workspace = os.path.join(str(tmpdir), "workspace")
    os.makedirs(workspace, exist_ok=True)

    def run_cli(args):
        return subprocess.run(
            f"./sanity-cli {args}", shell=True,
            capture_output=True, text=True, check=True,
        )

    def docker(cmd, capture=False):
        return subprocess.run(
            cmd, shell=True, capture_output=capture, text=True, check=True,
        )

    try:
        # Two tags, one project: distinct sg-<project>-<tag> volumes.
        for tag in target_tag_pair:
            run_cli(f"up -v {tag} -n {project_name} -w {workspace} --skip-check")

        containers = [Naming(tag, project_name).container() for tag in target_tag_pair]
        data = ["FIRST_DATA", "SECOND_DATA"]

        # Wait for containers to be ready.
        time.sleep(3)

        for container, value in zip(containers, data):
            docker(
                f"docker exec {container} sh -c "
                f"'echo {value} > /home/{username}/isolation.txt'"
            )

        for container, value in zip(containers, data):
            read = docker(
                f"docker exec {container} cat /home/{username}/isolation.txt",
                capture=True,
            ).stdout.strip()
            assert read == value, (
                f"Isolation failed! Expected {value} in {container} but got {read}"
            )
    finally:
        run_cli(f"down -n {project_name}")
