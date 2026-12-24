# Changelog

All notable changes to this project are documented in this file.

## [2.0.0] - 2026-12-24

Full architectural rewrite from bare-metal Ansible tasks to a hardened Ansible + Docker Compose v2 stack.

### Added
- Structured Ansible layout: `ansible.cfg`, `site.yml`, `collections/requirements.yml`, `inventory/hosts.ini.example`, `group_vars/all/main.yml`, `group_vars/all/vault.yml.example`, and modular roles (`system`, `docker`, `firewall`, `vpn_stack`).
- Docker Compose v2 stack on an isolated private bridge network (`10.42.42.0/24`) with static IPs (no `network_mode: host`):
  - `ghcr.io/wg-easy/wg-easy:15` with automated one-time unattended bootstrap (`docker-compose.init.yml` removed immediately after SQLite DB initialization).
  - `pihole/pihole` (v6) configured via native `FTLCONF_*` environment variables (`FTLCONF_webserver_api_password`, `FTLCONF_dns_upstreams`, `FTLCONF_dns_listeningMode`, `FTLCONF_dns_rateLimit_count`, `FTLCONF_dns_rateLimit_interval`, `FTLCONF_dns_queryLogging`, `FTLCONF_dns_dnssec`).
  - `klutchell/unbound` multi-arch distroless validating recursive DNS resolver (plus optional `unbound_mode: "dot"` DNS-over-TLS mode).
- Multi-distro, multi-arch (`amd64` + `arm64`) support: Ubuntu 24.04 & 26.04, Debian 12 & 13, AlmaLinux 9 & 10, Rocky Linux 9 & 10.
- Hardened security defaults:
  - Only WireGuard UDP (`wg_port`, default `443`) and SSH (`ssh_port`, default `22`) are exposed publicly.
  - Pi-hole port `53` is never published to the host.
  - Both admin UIs (`wg-easy` and Pi-hole) bind strictly to `127.0.0.1`.
  - `DOCKER-USER` defense-in-depth ingress filtering for both UFW and Enterprise Linux (`firewalld` + `vpn-docker-user.service`) while preserving Docker's `firewalld` `docker` zone and SELinux enforcing mode.
  - Auto-generated 32-character random secrets persisted on target (`0600`) or Ansible Vault overrides, with `no_log: true` on all secret tasks.
  - Opt-in SSH key-only hardening (`ssh_harden_config`) with `authorized_keys` safety guard.
- Non-destructive legacy backup & migration helper (`playbooks/migrate_backup.yml`) and full migration/rollback guide (`docs/migration.md`).
- Day-2 update playbook (`playbooks/update.yml`) for pulling updated images and refreshing Pi-hole gravity.
- GitHub Actions CI workflow (`.github/workflows/ci.yml`) running `yamllint`, `ansible-lint`, `ansible-playbook --syntax-check`, rendered `docker compose config` validation, and `gitleaks` secret scanning.

### Removed
- Obsolete bare-metal `ngoduykhanh/wireguard-ui` v0.6.2 install, systemd units, and Nginx reverse-proxy templates.
- Broken legacy Pi-hole v5 `install.pi-hole.net` script, `setupVars.conf`, `lighttpd`, `pihole -a -p`, `pihole.te`, and direct `gravity.db` SQL hacks (`utils/list-update.py`, `utils/update-pihole.yml`, `utils/update-wireguardui.yml`).
- Unpinned `cloudflared` binary downloads, systemd units, and broken repo templates.
- Hardcoded default `admin`/`admin` credentials, committed static `SESSION_SECRET`, and tracked real `hosts` inventory.
- Unbounded OS package upgrades on every playbook run.

### Fixed
- Eliminated quoted `when:` expressions inside YAML folded scalars that previously evaluated as always-truthy.
- Fixed variable typo (`SSL_LOCKDOWN` vs `SSH_LOCKDOWN`) by replacing with clean `ssh_allowed_cidrs`.
- Ensured reboot persistence via `restart: unless-stopped`, enabled `docker` / `containerd` services, persisted `wireguard` module & sysctl configs, and enabled `ufw` / `firewalld` / `vpn-docker-user.service`.

## [1.x] - 2023-09-26 to 2025-05-08 (Legacy Bare-Metal)

- 2025-05-08: Added Ubuntu 24.04 cloudflared testing and bumped `wireguard-ui` to `0.6.2`.
- 2024-11-22: Started testing Ubuntu 24.04.
- 2023-10-19: Added AlmaLinux, Fedora 38, CentOS Stream 9 SELinux support, DoH server config, and Firebog list utilities.
- 2023-10-03 to 2023-10-10: Added Azure and AWS NAT support and initial playbook linting.
- 2023-09-26: Initial bare-metal Ansible implementation.
