import pytest

from tests.utils import wait_for_log

pytestmark = pytest.mark.requires_image("ag-xfce-kasm")


class TestParams:
    def test_custom_password_kasm(self, clean_container, docker_cli, host_env, free_port, images):
        container_name = clean_container("sanity-test-kasm-pwd")
        custom_pw = "secret123"
        port = free_port()
        
        env = host_env.copy()
        env["HOST_PASSWORD"] = custom_pw
        
        docker_cli.run_container(
            name=container_name,
            image=images["ag-xfce-kasm"],
            ports={str(port): "8444"},
            env=env
        )
        
        assert wait_for_log(container_name, "success: kasmvnc")
        
        # Verify env inside
        out = docker_cli.exec(container_name, "env | grep HOST_PASSWORD").stdout
        assert f"HOST_PASSWORD={custom_pw}" in out
        
        # Ideally we could verify vncpasswd file hash, but env verification + successful boot is strong enough for now
