#!/usr/bin/env python3
"""Interactively configure local GitLab settings and secrets."""

import getpass
import ipaddress
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPOSITORY_DIR = Path(
    subprocess.run(
        ["git", "-C", Path(__file__).resolve().parent, "rev-parse", "--show-toplevel"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
)
INVENTORY_VARIABLES_DIR = REPOSITORY_DIR / "ansible/inventories/group_vars/all"
CONFIG_FILE = INVENTORY_VARIABLES_DIR / "config.yml"
VAULT_FILE = INVENTORY_VARIABLES_DIR / "vault.yml"


def confirm(prompt: str) -> bool:
    return input(f"{prompt} [y/N] ").lower() in {"y", "yes"}


def read_secret(label: str) -> str:
    password = getpass.getpass(f"{label}: ")
    confirmation = getpass.getpass(f"Confirm {label.lower()}: ")
    if not password:
        raise ValueError("Password must not be empty.")
    if password != confirmation:
        raise ValueError("Passwords do not match.")
    return password


def read_setting(label: str) -> str:
    value = input(f"{label}: ").strip()
    if not value:
        raise ValueError(f"{label} must not be empty.")
    return value


def read_proxy_hostname() -> str:
    hostname = read_setting("Public GitLab hostname (without scheme or port)")
    labels = hostname.split(".")
    if len(hostname) > 253 or any(
        not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
        for label in labels
    ):
        raise ValueError("Public GitLab hostname must be a valid DNS hostname.")
    return hostname


def write_file_atomically(path: Path, content: str, mode: int) -> None:
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as temporary_file:
        temporary_path = Path(temporary_file.name)
        temporary_file.write(content)
    try:
        temporary_path.chmod(mode)
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def encrypt_vault(secrets: dict[str, str]) -> None:
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=INVENTORY_VARIABLES_DIR, delete=False
    ) as temporary_file:
        temporary_path = Path(temporary_file.name)
        temporary_file.write(json.dumps(secrets, indent=2))
        temporary_file.write("\n")
    encrypted_path = temporary_path.with_name(f"{temporary_path.name}.vault")

    try:
        temporary_path.chmod(0o600)
        subprocess.run(
            [
                "ansible-vault",
                "encrypt",
                "--output",
                str(encrypted_path),
                str(temporary_path),
            ],
            check=True,
        )
        encrypted_path.chmod(0o600)
        encrypted_path.replace(VAULT_FILE)
    finally:
        temporary_path.unlink(missing_ok=True)
        encrypted_path.unlink(missing_ok=True)


def main() -> int:
    if shutil.which("ansible-vault") is None:
        print("ERROR: ansible-vault is not installed or not in PATH.", file=sys.stderr)
        return 1
    if (CONFIG_FILE.exists() or VAULT_FILE.exists()) and not confirm(
        "Replace existing local GitLab configuration and secrets vault?"
    ):
        print("Aborted.")
        return 0

    ldap_enabled = confirm("Enable GitLab LDAP authentication?")
    try:
        secrets = {}
        configuration: dict[str, object] = {"gitlab_service_ldap_enabled": ldap_enabled}
        if ldap_enabled:
            configuration["gitlab_service_ldap_host"] = read_setting(
                "LDAP certificate hostname (run 'hostname -f' on the LDAP host)"
            )
            if confirm("Is OpenLDAP running on the same host as GitLab?"):
                configuration["gitlab_service_ldap_host_address"] = "host-gateway"
            secrets["gitlab_service_ldap_bind_password"] = read_secret(
                "GitLab LDAP bind password"
            )
        if confirm("Access GitLab through an existing HTTPS reverse proxy?"):
            configuration["gitlab_service_external_host"] = read_proxy_hostname()
            configuration["gitlab_service_external_web_port"] = 443
            configuration["gitlab_service_registry_external_host"] = (
                "{{ gitlab_external_host }}"
            )
            configuration["gitlab_runner_gitlab_url"] = (
                "https://{{ gitlab_service_external_host }}"
                "{% if gitlab_service_external_web_port | int != 443 %}"
                ":{{ gitlab_service_external_web_port }}{% endif %}"
            )
        workers = input("Puma worker count (blank for automatic sizing): ").strip()
        if workers:
            if not re.fullmatch(r"\d+", workers):
                raise ValueError("Puma worker count must be a non-negative integer.")
            configuration["gitlab_service_puma_workers"] = int(workers)
        configuration["gitlab_service_prometheus_publish"] = confirm(
            "Publish Prometheus on host loopback for trusted local monitoring?"
        )
        dns_input = input(
            "Job DNS server IPs, comma-separated (blank to inherit runner DNS): "
        ).strip()
        if dns_input:
            dns_servers = [server.strip() for server in dns_input.split(",")]
            for server in dns_servers:
                try:
                    ipaddress.ip_address(server)
                except ValueError as error:
                    raise ValueError(f"Invalid job DNS server IP address: {server!r}") from error
            configuration["gitlab_runner_job_dns_servers"] = dns_servers
    except ValueError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1

    INVENTORY_VARIABLES_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_file_atomically(
        CONFIG_FILE, f"---\n{json.dumps(configuration, indent=2)}\n", 0o600
    )
    encrypt_vault(secrets)

    print(f"Created local GitLab configuration: {CONFIG_FILE}")
    print(f"Created encrypted GitLab secrets vault: {VAULT_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
