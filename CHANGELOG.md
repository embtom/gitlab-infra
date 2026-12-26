# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [1.4.0] - 2026-12-20

### Changed

- Updated GitLab CE to 19.7.0 and GitLab Runner to 19.7.0.
- Updated the Ansible installation script to use pipx-managed applications and install or upgrade required tools consistently.
- Added optional HTTPS reverse-proxy configuration to the GitLab setup wizard, with a separate direct registry endpoint.

### Fixed

- Configured private pipx directories in CI so lint dependencies do not use shared runner paths.

## [1.3.0] - 2026-12-04

### Added

- Added a GitLab storage backup script, a VS Code Ansible Vault editing helper, and direnv script path configuration.
- Documented how to troubleshoot runner deletion when encrypted tokens cannot be decrypted.

### Changed

- Updated GitLab CE and GitLab Runner to 19.6.2.
- Changed the default GitLab and runner storage directories from `/var/lib` to `/srv`; existing deployments must migrate their data or override the paths.
- Selected release-tagged runner and job images using the highest local numeric tag, and updated registered runner configurations to use the selected job image.

### Removed

- Removed the redundant shell deploy script in favor of `scripts/deploy.py`.

## [1.2.0] - 2026-11-21

### Changed

- Updated GitLab CE to 19.6.1 and GitLab Runner to 19.6.0.

## [1.1.0] - 2026-11-15

### Changed

- Updated GitLab CE to 19.5.5 and GitLab Runner to 19.5.3.
- Clarified the LDAP certificate hostname prompt with guidance for obtaining the fully qualified LDAP hostname.

## [1.0.0] - 2026-10-28

### Added

- Rootless Podman Quadlet deployment for GitLab CE, with persistent configuration, logs, and data.
- GitLab Runner support for image-pull and direct-build workflows, including registration, concurrency, and image-pull policy settings.
- User and administrator provisioning, Container Registry support, and SSH repository cloning.
- Automated PKI for the root and intermediate CAs and GitLab TLS certificate, plus operational documentation and GitHub Actions CI.

### Changed

- Extended the default GitLab TLS certificate validity to ten years.

### Security

- Enabled TLS for GitLab with a custom certificate and key.
