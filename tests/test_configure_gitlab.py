import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "configure_gitlab", ROOT / "scripts/configure-gitlab.py"
)
assert SPEC is not None and SPEC.loader is not None
configure = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(configure)


class ConfigureGitlabTests(unittest.TestCase):
    def run_wizard(
        self, answers: list[str], secrets: dict[str, str] | None = None
    ) -> tuple[int, dict[str, object] | None]:
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "config.yml"
            vault = Path(directory) / "vault.yml"
            with (
                patch.object(configure, "INVENTORY_VARIABLES_DIR", Path(directory)),
                patch.object(configure, "CONFIG_FILE", config),
                patch.object(configure, "VAULT_FILE", vault),
                patch.object(configure.shutil, "which", return_value="/usr/bin/ansible-vault"),
                patch.object(configure, "encrypt_vault") as encrypt,
                patch.object(configure, "read_secret", return_value="test-password"),
                patch("builtins.input", side_effect=answers),
            ):
                result = configure.main()
                configuration = (
                    json.loads(config.read_text(encoding="utf-8").removeprefix("---\n"))
                    if config.exists()
                    else None
                )
                if result == 0:
                    encrypt.assert_called_once_with(secrets or {})
                else:
                    encrypt.assert_not_called()
                return result, configuration

    def render(self, configuration: dict[str, object]) -> tuple[str, str]:
        if shutil.which("ansible-playbook") is None:
            self.skipTest("ansible-playbook is required to render the templates")
        with tempfile.TemporaryDirectory() as directory:
            inventory = Path(directory) / "inventory"
            variables = inventory / "group_vars/all"
            variables.mkdir(parents=True)
            (inventory / "hosts").write_text(
                "[all]\nlocalhost ansible_connection=local\n", encoding="utf-8"
            )
            (variables / "config.yml").write_text(
                json.dumps(configuration), encoding="utf-8"
            )
            result = subprocess.run(
                [
                    "ansible-playbook",
                    "-i",
                    str(inventory / "hosts"),
                    str(ROOT / "tests/reverse_proxy.yml"),
                    "--tags",
                    "render",
                    "--extra-vars",
                    json.dumps({"output_dir": directory}),
                ],
                cwd=ROOT,
                env={
                    **os.environ,
                    "ANSIBLE_ROLES_PATH": str(ROOT / "ansible/roles"),
                },
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            output = Path(directory)
            return (
                (output / "gitlab.rb").read_text(encoding="utf-8"),
                (output / "runner-url").read_text(encoding="utf-8"),
            )

    def test_direct_mode_keeps_existing_urls_and_listener(self) -> None:
        result, configuration = self.run_wizard(["n", "n", "", "n", ""])
        self.assertEqual(result, 0)
        self.assertEqual(
            configuration,
            {
                "gitlab_service_ldap_enabled": False,
                "gitlab_service_prometheus_publish": False,
            },
        )
        assert configuration is not None
        gitlab, runner = self.render(configuration)
        self.assertIn("external_url 'https://backend.example.internal:8081/'", gitlab)
        self.assertNotIn("puma['worker_processes']", gitlab)
        self.assertNotIn("gitlab_rails['nginx']['listen_port']", gitlab)
        self.assertIn(
            "registry_external_url 'https://backend.example.internal:5050'", gitlab
        )
        self.assertEqual(runner, "https://backend.example.internal:8081")

    def test_puma_worker_count_can_be_configured(self) -> None:
        for workers in (0, 2, 4):
            with self.subTest(workers=workers):
                result, configuration = self.run_wizard(["n", "n", str(workers), "y", ""])
                self.assertEqual(result, 0)
                assert configuration is not None
                self.assertEqual(configuration["gitlab_service_puma_workers"], workers)
                self.assertIs(configuration["gitlab_service_prometheus_publish"], True)
                gitlab, _ = self.render(configuration)
                self.assertIn(f"puma['worker_processes'] = {workers}", gitlab)
                self.assertIn("prometheus['listen_address'] = '0.0.0.0:9090'", gitlab)

    def test_invalid_puma_worker_count_does_not_write_configuration(self) -> None:
        for workers in ("-1", "1.5", "invalid"):
            with self.subTest(workers=workers):
                result, configuration = self.run_wizard(["n", "n", workers])
                self.assertEqual(result, 1)
                self.assertIsNone(configuration)

    def test_proxy_mode_uses_public_url_and_direct_registry(self) -> None:
        result, configuration = self.run_wizard(
            ["n", "y", "gitlab.example.internal", "", "n", ""]
        )
        self.assertEqual(result, 0)
        assert configuration is not None
        self.assertEqual(
            configuration["gitlab_service_external_host"],
            "gitlab.example.internal",
        )
        self.assertEqual(configuration["gitlab_service_external_web_port"], 443)
        self.assertEqual(
            configuration["gitlab_service_registry_external_host"],
            "{{ gitlab_external_host }}",
        )
        for port, suffix in ((443, ""), (8443, ":8443")):
            with self.subTest(port=port):
                gitlab, runner = self.render(
                    {**configuration, "gitlab_service_external_web_port": port}
                )
                self.assertIn(
                    f"external_url 'https://gitlab.example.internal{suffix}/'", gitlab
                )
                self.assertIn("gitlab_rails['nginx']['listen_port'] = 8081", gitlab)
                self.assertIn("gitlab_rails['nginx']['listen_https'] = true", gitlab)
                self.assertIn(
                    "registry_external_url 'https://backend.example.internal:5050'",
                    gitlab,
                )
                self.assertEqual(runner, f"https://gitlab.example.internal{suffix}")

    def test_proxy_settings_coexist_with_ldap(self) -> None:
        result, configuration = self.run_wizard(
            ["y", "ldap.example.internal", "y", "y", "gitlab.example.internal", "", "n", ""],
            {"gitlab_service_ldap_bind_password": "test-password"},
        )
        self.assertEqual(result, 0)
        assert configuration is not None
        self.assertTrue(configuration["gitlab_service_ldap_enabled"])
        self.assertEqual(configuration["gitlab_service_ldap_host"], "ldap.example.internal")
        self.assertEqual(configuration["gitlab_service_ldap_host_address"], "host-gateway")
        self.assertEqual(configuration["gitlab_service_external_host"], "gitlab.example.internal")

    def test_job_dns_servers_can_be_configured(self) -> None:
        result, configuration = self.run_wizard(
            ["n", "n", "", "n", " 192.0.2.1, 2001:db8::1 "]
        )
        self.assertEqual(result, 0)
        assert configuration is not None
        self.assertEqual(
            configuration["gitlab_runner_job_dns_servers"],
            ["192.0.2.1", "2001:db8::1"],
        )
        self.assertNotIn("gitlab_runner_dns_servers", configuration)

    def test_invalid_job_dns_servers_do_not_write_configuration(self) -> None:
        for servers in ("dns.example.com", "192.0.2.1,", "192.0.2.999"):
            with self.subTest(servers=servers):
                result, configuration = self.run_wizard(["n", "n", "", "n", servers])
                self.assertEqual(result, 1)
                self.assertIsNone(configuration)

    def test_invalid_proxy_hostname_does_not_write_configuration(self) -> None:
        for hostname in (
            "https://gitlab.example.internal",
            "gitlab.example.internal/path",
        ):
            with self.subTest(hostname=hostname):
                result, configuration = self.run_wizard(["n", "y", hostname])
                self.assertEqual(result, 1)
                self.assertIsNone(configuration)

    def test_existing_files_are_preserved_on_abort_or_invalid_input(self) -> None:
        for answers, expected_result in (
            (["n"], 0),
            (["y", "n", "y", "invalid/hostname"], 1),
            (["y", "n", "n", "-1"], 1),
            (["y", "n", "n", "", "n", "invalid"], 1),
        ):
            with self.subTest(answers=answers), tempfile.TemporaryDirectory() as directory:
                variables = Path(directory)
                config = variables / "config.yml"
                vault = variables / "vault.yml"
                config.write_text("existing configuration", encoding="utf-8")
                vault.write_text("existing vault", encoding="utf-8")
                with (
                    patch.object(configure, "INVENTORY_VARIABLES_DIR", variables),
                    patch.object(configure, "CONFIG_FILE", config),
                    patch.object(configure, "VAULT_FILE", vault),
                    patch.object(configure.shutil, "which", return_value="/usr/bin/ansible-vault"),
                    patch.object(configure, "encrypt_vault") as encrypt,
                    patch("builtins.input", side_effect=answers),
                ):
                    self.assertEqual(configure.main(), expected_result)
                    encrypt.assert_not_called()
                self.assertEqual(config.read_text(encoding="utf-8"), "existing configuration")
                self.assertEqual(vault.read_text(encoding="utf-8"), "existing vault")

    def test_secret_requires_matching_nonempty_passwords(self) -> None:
        for passwords, error in (
            (["", ""], "Password must not be empty"),
            (["first", "second"], "Passwords do not match"),
        ):
            with self.subTest(passwords=passwords):
                with patch.object(configure.getpass, "getpass", side_effect=passwords):
                    with self.assertRaisesRegex(ValueError, error):
                        configure.read_secret("Password")
        with patch.object(configure.getpass, "getpass", side_effect=["secret", "secret"]):
            self.assertEqual(configure.read_secret("Password"), "secret")

    def test_vault_encryption_replaces_only_after_success_and_cleans_up(self) -> None:
        secrets = {"gitlab_service_ldap_bind_password": "test-password"}
        for succeeds in (True, False):
            with self.subTest(succeeds=succeeds), tempfile.TemporaryDirectory() as directory:
                variables = Path(directory)
                vault = variables / "vault.yml"
                vault.write_text("existing vault", encoding="utf-8")

                def encrypt(command: list[str], *, check: bool) -> None:
                    self.assertEqual(command[:3], ["ansible-vault", "encrypt", "--output"])
                    self.assertTrue(check)
                    source = Path(command[4])
                    self.assertEqual(json.loads(source.read_text(encoding="utf-8")), secrets)
                    self.assertEqual(source.stat().st_mode & 0o777, 0o600)
                    Path(command[3]).write_text("encrypted", encoding="utf-8")
                    if not succeeds:
                        raise subprocess.CalledProcessError(1, command)

                with (
                    patch.object(configure, "INVENTORY_VARIABLES_DIR", variables),
                    patch.object(configure, "VAULT_FILE", vault),
                    patch.object(configure.subprocess, "run", side_effect=encrypt),
                ):
                    if succeeds:
                        configure.encrypt_vault(secrets)
                    else:
                        with self.assertRaises(subprocess.CalledProcessError):
                            configure.encrypt_vault(secrets)

                self.assertEqual(
                    vault.read_text(encoding="utf-8"),
                    "encrypted" if succeeds else "existing vault",
                )
                if succeeds:
                    self.assertEqual(vault.stat().st_mode & 0o777, 0o600)
                self.assertEqual(list(variables.iterdir()), [vault])


if __name__ == "__main__":
    unittest.main()
