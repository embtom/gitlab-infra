# GitLab Infrastructure

Ansible deployment of GitLab CE and GitLab Runner using rootless Podman,
systemd Quadlet, persistent host storage, and a private PKI.

[![CI](https://github.com/embtom/gitlab-infra/actions/workflows/ci.yml/badge.svg)](https://github.com/embtom/gitlab-infra/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/embtom/gitlab-infra)](https://github.com/embtom/gitlab-infra/releases)

## Features

- **GitLab CE** with persistent configuration, logs, data, package registry,
  container registry, HTTPS, and SSH repository access
- **Rootless GitLab Runner** with configurable concurrency, job networking,
  image pull policy, and custom CA trust
- **systemd Quadlet** for container lifecycle management
- **Private PKI** with a root CA, intermediate CA, and GitLab TLS certificate
- **Ansible automation** for provisioning, configuration, deployment, and
  validation
- **GHCR images** for reproducible runner deployments
- **Local builds** for offline environments and custom runner images
- **LDAP integration** with group-based GitLab access
- **Persistent host storage** separated from the containers
- **User provisioning** and administrator promotion
- **Backup and restore** documentation
- **Versioned releases** with semantic container image tags

The platform includes HTTPS and SSH access, package and container registries,
optional LDAP authentication, user provisioning, and prebuilt or locally built
runner images. For centralized LDAP, see
[`embtom/openldap-infra`](https://github.com/embtom/openldap-infra).

```mermaid
flowchart TB
    LDAP["openldap-infra<br/>OpenLDAP<br/>Private PKI / TLS<br/>LDAP Account Manager<br/>Samba schema support"]
    GITLAB["gitlab-infra<br/>GitLab CE<br/>Container Registry<br/>GitLab Runner<br/>Rootless Podman<br/>systemd Quadlet"]

    LDAP -->|LDAPS| GITLAB
```

## Architecture

```mermaid
flowchart TD
  ansible[Ansible] --> pki[PKI]
  ansible --> configuration[Configuration]
  pki --> gitlab_quadlet[GitLab Quadlet]
  pki --> runner_quadlet[GitLab Runner Quadlet]
  configuration --> gitlab_quadlet
  configuration --> runner_quadlet
  gitlab_quadlet --> systemd[systemd user services]
  runner_quadlet --> systemd
  systemd --> podman[rootless Podman]
  podman --> gitlab[GitLab CE]
  podman --> runner[GitLab Runner]
  gitlab --> storage[Persistent GitLab storage]
  runner --> storage
  openldap[OpenLDAP] -. optional LDAPS .-> gitlab
  classDef ldap fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
  class openldap ldap
```

Ansible connects from the control machine to configure the Linux host and
create the required users, directories, certificates, and Quadlet units.
systemd starts and supervises GitLab and GitLab Runner as rootless Podman
services under the `gitlab` and `gitlab-runner` service users. The runner
registers with GitLab and launches CI jobs from the configured job image through
its rootless Podman socket. GitLab and Runner data is stored in host directories,
separate from their containers. The private root and intermediate CA keys remain
on the control machine; only the GitLab server key, certificate, and runner trust
certificate are deployed to the host.

## Prerequisites

- Linux target with Podman, rootless Podman support, and systemd user services.
- Python 3 and `pipx` on the Ansible control machine.
- For remote targets, working OpenSSH access and privilege escalation.
- A GitLab Runner registration token for the first runner deployment.

## Quick start

Install dependencies, then create the local configuration and encrypted vault:

```bash
./scripts/install-requirements
./scripts/install-ansible
./scripts/configure-gitlab.py
```

Deploy GitLab locally or replace `localhost` with a remote SSH host:

```bash
./scripts/deploy.py --host localhost
```

Deploy the runner separately; the first deployment prompts for its token:

```bash
./scripts/deploy.py --host localhost --tags runner
```

Without a reverse proxy, GitLab is available on HTTPS port `8081`; the
container registry uses port `5050` and Git SSH uses port `2223` by default.
GitLab and the runner run as rootless services; Ansible uses privilege
escalation for host configuration.

## Configuration

The configurator optionally enables LDAP and stores the bind password in the
vault. Enter the LDAP certificate hostname; for OpenLDAP on the GitLab host,
the configurator uses Podman's `host-gateway` mapping. Remote LDAP uses DNS.
LDAP access can be restricted by group membership; see the
[OpenLDAP documentation](https://github.com/embtom/openldap-infra).

For an existing HTTPS reverse proxy, enter the public GitLab hostname. The
configurator uses public port `443`; change
`gitlab_service_external_web_port` in
`ansible/inventories/group_vars/all/config.yml` for a different port.
Without a proxy, direct access uses port `8081`.

The configurator replaces the local configuration and vault: re-enter LDAP
settings and credentials when changing an installation. After changing the
public URL, redeploy both service and runner. Existing clone URLs and
integrations may need updating. A `--vars` file can override saved settings;
remove obsolete overrides when switching modes.

Set other values in `ansible/inventories/hosts.yml` or a file passed with
`--vars`. See the defaults for
[GitLab](ansible/roles/gitlab_service/defaults/main.yml),
[runner](ansible/roles/gitlab_runner/defaults/main.yml), and
[PKI](ansible/roles/pki/defaults/main.yml).

The configurator can set `gitlab_service_puma_workers` to limit Puma memory
use; leave it blank for automatic sizing. Reducing the worker count can lower
memory use but also reduces concurrent web throughput. It can also enable
`gitlab_service_prometheus_publish` for trusted local monitoring. Prometheus
is unauthenticated and reachable by host-local users and GitLab container
network peers; enable it only on a trusted host and network. These settings
can also be set in inventory or a `--vars` file. The configurator replaces
`group_vars/all/config.yml`, so reapply other manual settings in that file
after running it. Deploying the service restarts GitLab.

For job-container DNS, the configurator accepts comma-separated resolver IP
addresses for `gitlab_runner_job_dns_servers`. Leave it blank to inherit
`gitlab_runner_dns_servers`, which defaults to an empty list and Podman's DNS
configuration. For example, `127.0.0.1` works only if a DNS server is reachable
on loopback from the job's network namespace. The runner service's separate
`gitlab_runner_dns_servers` setting can be set in inventory or a `--vars` file.
Test DNS from a CI job after deploying the runner.

### Reverse proxy

Configure the proxy separately. GitLab keeps an HTTPS backend on
`gitlab_service_web_port` (default `8081`) with a certificate for the managed
host FQDN (`gitlab_external_host`). The registry remains accessible directly at
that hostname on port `5050`. For example:

```caddyfile
gitlab.example.internal {
    tls /path/to/proxy-fullchain.crt /path/to/proxy.key
    reverse_proxy https://gitlab-backend.example.internal:8081 {
        transport http {
            tls_server_name gitlab-backend.example.internal
            tls_trusted_ca_certs /path/to/gitlab-root-ca.crt
        }
    }
}
```

Replace hostnames and paths. Clients and runners must resolve the public
hostname and trust its certificate; the runner uses this repository's PKI root
CA. The proxy must verify the backend certificate against that CA and use the
backend hostname for TLS. Keep the backend registry hostname and port reachable.
Caddy does not forward SSH: the public hostname must also reach the GitLab
host on its SSH port. Restrict backend web access to the proxy where appropriate;
the backend port remains published.

### Runner images

The runner pulls both prebuilt GHCR images by default. The deployment script
passes the highest local numeric release tag as `gitlab_infra_image_tag`,
overriding inventory; without one, the inventory value or `latest` applies.
Individual image variables can be overridden. To build both images on the
control machine and transfer them to the target instead:

```yaml
gitlab_runner_container_method: direct-build
```

## Storage and PKI

GitLab configuration, logs, and data persist under `/srv/gitlab` by default;
override `gitlab_service_config_dir`, `gitlab_service_logs_dir`, and
`gitlab_service_data_dir` to change their locations. Container replacement
does not recreate these directories. **`--recreate true` is destructive** and
should be used only when intentionally starting with fresh data:

```bash
./scripts/deploy.py --host localhost --recreate true
```

The default deployment creates the root CA, intermediate CA, and server
certificate on the control machine under `~/.local/share/embtom/pki/`; private
CA keys remain there. The GitLab server key and full chain are deployed to
`/srv/gitlab/config/ssl/`, and the runner receives the root CA at
`/srv/gitlab-runner/config/certs/root-ca.crt`. Override paths with the relevant
role variables. Generate or renew only PKI material with:

```bash
./scripts/deploy.py --host localhost --tags pki
```

Before destructive operations, ensure backups and persistent directories are
available. See [backup and restore](doku/gitlab-backup.md),
[data copy](doku/gitlab-data-copy.md), and
[helper commands](doku/gitlab-helper-commands.md). For registry upgrades, see
the [registry database migration guide](doku/gitlab-container-registry-database-migration.md).

## User provisioning

Create a user, adding `--provision-admin` to create an administrator:

```bash
./scripts/deploy.py --host localhost \
  --provision-user alice \
  --provision-email alice@example.com \
  --provision-password 'choose-a-strong-password'
```

Provisioning does not modify existing users. Promote an existing user,
including an LDAP user who has logged in once, without changing its password:

```bash
./scripts/deploy.py --host localhost --make-admin alice
```

Avoid putting production passwords in shared shell history. VS Code
provisioning tasks use a masked password prompt.

## Validation and releases

```bash
./scripts/ansible-lint
```

VS Code tasks are available through **Command Palette -> Tasks: Run Task** for
installation, linting, configuration, deployment, and user provisioning.

Pull requests build the runner images; pushes to `main` publish `latest` to
GHCR. The manually run **Release** workflow promotes both images using the
newest semantic version in [CHANGELOG.md](CHANGELOG.md) and creates a GitHub
release. Update the changelog first; prefer a release tag over `latest` for
reproducible deployments.
