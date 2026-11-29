"""The debian base, in built images.

Every other image test also runs on the debian tags; this one says the
base under them is the distro it claims to be, so a base-image plugin
that silently built on the default base would not pass as debian.
"""
from __future__ import annotations

import time


def test_the_os_is_debian_bookworm(clean_container, docker_cli, host_env, image):
    container_name = clean_container("sanity-test-debian-os")
    docker_cli.run_container(name=container_name, image=image, env=host_env)
    time.sleep(2)

    os_id = docker_cli.exec(
        container_name, "sh -c '. /etc/os-release && echo $ID:$VERSION_CODENAME'"
    ).stdout.strip()
    assert os_id == "debian:bookworm"
