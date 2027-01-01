#!/usr/bin/env python3

import argparse
import json
import os
import re
import signal
import site
import subprocess
import tempfile
from pathlib import Path

INTERRUPTED_EXIT_CODE = 128 + signal.SIGINT


def boolean(value: str) -> bool:
    match value:
        case "true":
            return True
        case "false":
            return False
        case _:
            raise argparse.ArgumentTypeError("must be true or false")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Deploy and configure the GitLab service."
    )

    parser.add_argument(
        "--host",
        default="localhost",
        help="Target host or IP address (default: localhost)",
    )
    parser.add_argument(
        "--vars",
        type=Path,
        help="YAML or JSON file with Ansible variable overrides",
    )
    parser.add_argument(
        "--inventory", type=Path,
        help="Ansible inventory file (default: this repository's inventory)",
    )
    parser.add_argument(
        "--vault-file", type=Path,
        help="Encrypted Ansible variables file to load in addition to --vars",
    )
    parser.add_argument(
        "-r",
        "--recreate",
        type=boolean,
        help="Recreate volumes (true|false)",
    )
    parser.add_argument(
        "-t",
        "--tags",
        default=None,
        help=(
            "Comma-separated Ansible task tags (default: service, or "
            "provision_user when --provision-user is set without --tags)"
        ),
    )
    parser.add_argument(
        "-u",
        "--provision-user",
        metavar="NAME",
        help="Create this GitLab user if absent",
    )
    parser.add_argument(
        "-e",
        "--provision-email",
        metavar="EMAIL",
        help="Email address for --provision-user",
    )
    parser.add_argument(
        "-p",
        "--provision-password",
        metavar="PASSWORD",
        help="Password for --provision-user",
    )
    parser.add_argument(
        "-a",
        "--provision-admin",
        action="store_true",
        help="Grant admin rights to --provision-user",
    )
    parser.add_argument(
        "--make-admin",
        metavar="USERNAME",
        help="Grant admin rights to an existing GitLab user",
    )

    args = parser.parse_args()

    for name in ("vars", "inventory", "vault_file"):
        path = getattr(args, name)
        if path is not None:
            path = path.expanduser().resolve()
            if not path.is_file() or not os.access(path, os.R_OK):
                parser.error(f"--{name.replace('_', '-')} must be a readable regular file")
            setattr(args, name, path)

    if args.provision_user and (
        not args.provision_email or not args.provision_password
    ):
        parser.error(
            "--provision-user requires --provision-email and --provision-password"
        )

    if not args.provision_user and (
        args.provision_email or args.provision_password or args.provision_admin
    ):
        parser.error(
            "--provision-email, --provision-password and --provision-admin "
            "require --provision-user"
        )

    if args.make_admin and args.provision_user:
        parser.error("--make-admin cannot be combined with --provision-user")

    return args


def build_extra_vars(args: argparse.Namespace) -> dict[str, object]:
    extra_vars: dict[str, object] = {}

    is_local = args.host in {"localhost", "127.0.0.1", "::1"}

    become_password = os.environ.get("GITLAB_INFRA_BECOME_PASSWORD")
    if become_password:
        extra_vars["ansible_become_password"] = become_password

    if not is_local:
        extra_vars["ansible_host"] = args.host

    if args.recreate is not None:
        extra_vars["gitlab_service_volume_recreate"] = args.recreate

    if args.provision_user:
        extra_vars.update(
            {
                "gitlab_service_provision_user_name": args.provision_user,
                "gitlab_service_provision_user_email": args.provision_email,
                "gitlab_service_provision_user_password": args.provision_password,
                "gitlab_service_provision_user_admin": args.provision_admin,
            }
        )

    if args.make_admin:
        extra_vars["gitlab_service_promote_admin_username"] = args.make_admin

    return extra_vars


def resolve_tags(args: argparse.Namespace) -> list[str]:
    if args.tags:
        tags = [tag.strip() for tag in args.tags.split(",") if tag.strip()]
    else:
        if args.provision_user:
            tags = ["provision_user"]
        elif args.make_admin:
            tags = ["promote_admin"]
        else:
            tags = ["service"]

    if args.provision_user and "provision_user" not in tags:
        tags.append("provision_user")
    if args.make_admin and "promote_admin" not in tags:
        tags.append("promote_admin")

    return tags


def build_command(
    tags: list[str], limit: str, vars_file: Path, vault_file: Path,
    overrides: Path | None = None,
    inventory: Path | None = None,
    external_vault: Path | None = None,
) -> list[str]:
    requires_become = set(tags) != {"pki"}

    command = [
        "ansible-playbook",
        "--inventory",
        str(inventory) if inventory else "inventories/hosts.yml",
        "playbooks/gitlab_setup.yml",
        *(
            []
            if not requires_become or os.environ.get("GITLAB_INFRA_BECOME_PASSWORD")
            else ["--ask-become-pass"]
        ),
        *(
            ["--ask-vault-pass"]
            if vault_file.is_file() and not os.environ.get("ANSIBLE_VAULT_PASSWORD_FILE")
            else []
        ),
        "--limit",
        limit,
        "--tags",
        ",".join(tags),
        *(["--extra-vars", f"@{overrides}"] if overrides else []),
        *(["--extra-vars", f"@{external_vault}"] if external_vault else []),
        "--extra-vars",
        f"@{vars_file}",
    ]

    return command


def main() -> int:
    args = parse_args()

    is_local = args.host in {"localhost", "127.0.0.1", "::1"}
    limit = "localhost" if is_local else "remote"

    tags = resolve_tags(args)

    extra_vars = build_extra_vars(args)

    script_dir = Path(__file__).resolve().parent
    ansible_dir = script_dir.parent / "ansible"
    inventory = args.inventory or ansible_dir / "inventories/hosts.yml"
    vault_file = args.vault_file or inventory.parent / "group_vars/all/vault.yml"

    result = subprocess.run(
        ["git", "-C", str(script_dir), "tag", "--list"],
        stdout=subprocess.PIPE,
        text=True,
        check=True,
    )
    release_tags = [
        tag for tag in result.stdout.splitlines()
        if re.fullmatch(r"\d+\.\d+\.\d+", tag, flags=re.ASCII)
    ]
    image_tag = max(
        release_tags, key=lambda tag: tuple(map(int, tag.split("."))), default=None
    )
    if image_tag:
        extra_vars["gitlab_infra_image_tag"] = image_tag
        print(f"Deploying container image tag: {image_tag}")
    else:
        print("No release tag found; using the configured image tag (default: latest).")

    environment = os.environ.copy()
    user_bin = Path(site.getuserbase()) / "bin"
    environment["PATH"] = f"{environment['PATH']}:{user_bin}"

    print(f"Host: {args.host}")
    print(f"Recreate: {args.recreate}")
    print(f"Tags: {','.join(tags)}")
    print(f"Vault password required: {'yes' if vault_file.is_file() else 'no'}")

    with tempfile.NamedTemporaryFile(
        mode="w",
        prefix="gitlab-deploy-vars.",
        suffix=".json",
        delete=False,
    ) as vars_file:
        vars_path = Path(vars_file.name)
        os.chmod(vars_path, 0o600)
        json.dump(extra_vars, vars_file)

    try:
        command = build_command(
            tags, limit, vars_path, vault_file, args.vars, args.inventory, args.vault_file
        )

        try:
            return subprocess.run(
                command,
                cwd=ansible_dir,
                env=environment,
                check=False,
            ).returncode
        except KeyboardInterrupt:
            return INTERRUPTED_EXIT_CODE
    finally:
        vars_path.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
