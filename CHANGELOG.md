# Changelog

All notable changes to this project are documented in this file.

## [Unreleased]

### Added
- Managed default Pi-hole v6 gravity set (`pihole_adlists`): HaGeZi Multi PRO (Adblock), HaGeZi Threat Intelligence Feeds (Adblock), and AssoEchap Stalkerware Indicators, with `pihole_manage_adlists` (opt-out) and `pihole_adlists_reenable` switches in `inventory/group_vars/all/main.yml`.
- `roles/vpn_stack/files/ensure_pihole_adlists.py` and `roles/vpn_stack/tasks/pihole_adlists.yml`: additive, idempotent adlist management through the authenticated Pi-hole v6 REST API (retries while Pi-hole starts; password passed via environment, not argv). Existing user-added lists and settings are preserved, `gravity.db` is never touched directly, user-disabled managed lists stay disabled unless `pihole_adlists_reenable: true`, and `pihole -g` runs only when something changed.
- `playbooks/update.yml` now also ensures the managed adlists so day-2 updates converge.

### Fixed
- Replaced the nonexistent `wg-easy` v15 HTTP setup-status poll in `roles/vpn_stack` with read-only SQLite polling via `roles/vpn_stack/files/inspect_wg_easy_db.py` (`db_exists == true`, `general_table.setup_step == 0`, and `users_table` count > 0), retrying gracefully across transient startup states (missing DB, SQLite busy/locked, `setup_step != 0`, or 0 users) so first-run deployments complete cleanly and immediately recreate `wg-easy` without `INIT_PASSWORD` in container env.
- Hardened `roles/vpn_stack/files/inspect_wg_easy_db.py` with SQLite URI path percent-encoding and strict integer `setup_step` / user-count checks while preserving full output and exit-code compatibility.
- `roles/vpn_stack` now creates `{{ vpn_stack_dir }}/data/pihole/etc-pihole` as `pihole_uid:pihole_gid` (new role defaults in `roles/vpn_stack/defaults/main.yml`, `1000:1000`, matching the in-container `pihole` user) and recursively reconciles ownership of existing contents (e.g. root-owned `gravity.db`, `pihole.toml`, `cli_pw`) idempotently — chown only, never modifying file contents, modes, or unrelated paths — so the adlist helper no longer fails with "attempt to write a readonly database" on `gravity.db-journal`. The same reconciliation runs in `roles/vpn_stack/tasks/pihole_adlists.yml`, which `playbooks/update.yml` includes directly.
- Replaced the `ansible.builtin.script` invocation of `ensure_pihole_adlists.py` with copy-to-`{{ vpn_stack_dir }}/bin/ensure_pihole_adlists.py` (`0750`, root-owned) plus `ansible.builtin.command`: `script` runs the helper under a PTY and merges stderr into stdout, so failures only surfaced "Shared connection to ... closed." instead of the helper's real `ERROR: ...` line. stdout and stderr are now captured separately and surfaced by the fail task, and the helper defensively scrubs `PIHOLE_API_PASSWORD` from all error output.

### Changed
- CI byte-compiles `ensure_pihole_adlists.py`.
- Converted plain injected `ansible_*` fact references across roles, handlers, and playbooks to `ansible_facts['...']` to eliminate `ansible-core` 2.22+ `INJECT_FACTS_AS_VARS` deprecation warnings (while preserving connection/magic variables such as `ansible_host` and `ansible_user` and keeping compatibility with `ansible-core >= 2.16`).
- Updated `README.md` ("Adding Extended Blocklists in Pi-hole v6"), `docs/architecture.md`, `docs/migration.md`, and CI SQLite helper tests to reflect read-only SQLite/container bootstrap verification.

## [2.0.0] - 2026-12-24

Full architectural rewrite from bare-metal Ansible tasks to a hardened Ansible + Docker Compose v2 stack.

### Added
- Structured Ansible layout: `ansible.cfg`, `site.yml`, `collections/requirements.yml`, `inventory/hosts.ini.example`, `inventory/group_vars/all/main.yml`, `inventory/group_vars/all/vault.yml.example`, and modular roles (`system`, `docker`, `firewall`, `vpn_stack`).
- Placing `group_vars` under `inventory/group_vars/all/` ensures standalone playbooks (`playbooks/deploy.yml`, `playbooks/migrate_backup.yml`, `playbooks/update.yml`) and repo-root `site.yml` all load defaults consistently.
- Docker Compose v2 stack on an isolated private bridge network (`10.42.42.0/24`) with static IPs (no `network_mode: host`):
  - `ghcr.io/wg-easy/wg-easy:15` with SQLite setup-state detection (`general_table.setup_step == 0`, `users_table` count), `ListenPort` drift assertion against `wg_port`, and one-time unattended bootstrap (`docker-compose.init.yml` removed immediately after `wg-easy.db` reports setup completion).
  - `pihole/pihole:2026.12.0` (v6) configured via native `FTLCONF_*` environment variables (`FTLCONF_webserver_api_password`, `FTLCONF_dns_upstreams`, `FTLCONF_dns_listeningMode`, `FTLCONF_dns_rateLimit_count`, `FTLCONF_dns_rateLimit_interval`, `FTLCONF_dns_queryLogging`, `FTLCONF_dns_dnssec`).
  - `klutchell/unbound:1.26.3` pinned multi-arch distroless validating recursive DNS resolver (plus optional `unbound_mode: "dot"` DNS-over-TLS mode).
- Multi-distro, multi-arch (`amd64` + `arm64`) support: Ubuntu 24.04 & 26.04, Debian 12 & 13, AlmaLinux 9 & 10, Rocky Linux 9 & 10, with overridable `docker_apt_suite` and upstream Release HEAD pre-check on Debian/Ubuntu.
- Hardened security defaults:
  - Only WireGuard UDP (`wg_port`, default `443`) and SSH (`ssh_port`, default `22`) are exposed publicly.
  - Pi-hole port `53` is never published to the host.
  - Both admin UIs (`wg-easy` and Pi-hole) are asserted loopback-only (`127.0.0.1` / `::1`) unless `vpn_allow_non_loopback_ui: true` is explicitly set.
  - Fail-closed `DOCKER-USER` defense-in-depth ingress filtering for both UFW and Enterprise Linux (`firewalld` + `iptables-nft` + `vpn-docker-user.service` with retry, `DROP`-rule verification, and `firewalld` reload propagation) while preserving Docker's `firewalld` `docker` zone and host SELinux enforcing mode.
  - Legacy bare-metal host safety gate (`vpn_allow_legacy_host: false`) blocking accidental deployment over unmigrated droplets.
  - Auto-generated 32-character random secrets persisted on target (`0600`) or Ansible Vault overrides, with `no_log: true` on secret tasks, proper `.env` single-quoting and `to_json` YAML escaping, and no post-bootstrap regeneration of deleted `wg_easy_admin_password` files.
  - Opt-in SSH key-only hardening (`00-vpn-hardening.conf` taking precedence over `50-cloud-init.conf`) verifying the actual SSH login user's `authorized_keys` via `getent` and validating `sshd -t` with automatic rollback on error.
- Non-destructive legacy backup & migration helper (`playbooks/migrate_backup.yml`) with firewall config/status snapshots, consistent SQLite `gravity.db` snapshots, `.path` + `.service` unit handling, and full migration/rollback guide (`docs/migration.md`).
- Day-2 update playbook (`playbooks/update.yml`) for pulling updated image digests and refreshing Pi-hole gravity.
- GitHub Actions CI workflow (`.github/workflows/ci.yml`) with pinned tool versions running `yamllint`, `ansible-inventory` var-loading verification, `ansible-lint`, `ansible-playbook --syntax-check`, `py_compile` + SQLite tests on standalone Python helper scripts, rendered `docker compose config` (IPv4/IPv6 binds & `.env` password-escaping tests), `unbound-checkconf` inside `klutchell/unbound:1.26.3`, `docker manifest inspect` multi-arch checks, `shellcheck`, and pinned `gitleaks` (working tree + git history via `.gitleaksignore` for the deleted 2023 legacy secret commit).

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
