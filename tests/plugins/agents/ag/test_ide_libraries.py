"""The Antigravity IDE's shared libraries, in built images."""
import time


def test_the_ide_finds_its_libraries(clean_container, docker_cli, host_env, image):
    """The IDE's runtime libraries are named per distro in the ag
    Dockerfile; a wrong name fails the build, a missing one only shows
    here, as an unresolved shared object."""
    container_name = clean_container("sanity-test-ide-libs")
    docker_cli.run_container(name=container_name, image=image, env=host_env)
    time.sleep(2)

    result = docker_cli.exec(
        container_name, "ldd /usr/share/antigravity-ide/antigravity-ide-bin",
    )
    assert "libc.so.6" in result.stdout, result.stdout + result.stderr
    assert "not found" not in result.stdout
