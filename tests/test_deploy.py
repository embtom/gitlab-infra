import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("deploy", ROOT / "scripts/deploy.py")
assert SPEC is not None
assert SPEC.loader is not None
deploy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(deploy)


class DeployTests(unittest.TestCase):
    def test_external_inventory_and_vault_are_passed_to_ansible(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inventory = root / "hosts.yml"
            config = root / "config.yml"
            vault = root / "vault.yml"
            for path in (inventory, config, vault):
                path.touch()
            with patch.dict(os.environ, {}, clear=True):
                command = deploy.build_command(
                    ["runner"],
                    "remote",
                    root / "generated.json",
                    vault,
                    config,
                    inventory,
                    vault,
                )
            self.assertEqual(command[command.index("--inventory") + 1], str(inventory))
            self.assertIn("--ask-vault-pass", command)
            self.assertEqual(
                [
                    command[i + 1]
                    for i, value in enumerate(command)
                    if value == "--extra-vars"
                ],
                [f"@{config}", f"@{vault}", f"@{root / 'generated.json'}"],
            )

    def test_password_file_suppresses_vault_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            vault = Path(directory) / "vault.yml"
            vault.touch()
            with patch.dict(
                os.environ, {"ANSIBLE_VAULT_PASSWORD_FILE": "/password"}, clear=True
            ):
                command = deploy.build_command(["service"], "localhost", vault, vault)
            self.assertNotIn("--ask-vault-pass", command)
            self.assertEqual(
                command[command.index("--inventory") + 1], "inventories/hosts.yml"
            )

    def test_external_files_must_exist(self) -> None:
        for option in ("--inventory", "--vars", "--vault-file"):
            with (
                self.subTest(option=option),
                patch.object(sys, "argv", ["deploy.py", option, "/nonexistent/file"]),
            ):
                with patch("sys.stderr"), self.assertRaises(SystemExit) as error:
                    deploy.parse_args()
                self.assertEqual(error.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
