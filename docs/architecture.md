# Architecture

## Overview

The stack uses Ansible to prepare and harden the host OS, install Docker Engine and Docker Compose v2 from Docker's official repositories, configure the host firewall, and run three containers on a dedicated private Docker bridge network (`vpn_net`).

None of the containers use `network_mode: host`.

## Container Topology & Static Addressing

| Service | Image | Static IPv4 (`vpn_net`) | Published Host Ports | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `wg-easy` | `ghcr.io/wg-easy/wg-easy:15` | `10.42.42.2` | `0.0.0.0:443:443/udp`, `127.0.0.1:51821:51821/tcp` | WireGuard VPN server & management UI |
| `pihole` | `pihole/pihole:2026.12.0` | `10.42.42.3` | `127.0.0.1:8080:80/tcp` | DNS ad/tracker blocker & Web UI |
| `unbound` | `klutchell/unbound:1.26.3` | `10.42.42.4` | *(none)* | Validating recursive DNS resolver (or DoT forwarder) |

## End-to-End Packet & DNS Flow

1. **VPN Tunnel Ingress**:
   - A WireGuard client sends encrypted UDP packets to `<public-ip>:<wg_port>` (default `443/udp`).
   - Host firewall (`ufw` / `firewalld`) and `DOCKER-USER` allow UDP `<wg_port>` on the external interface.
   - Docker DNATs UDP `<wg_port>` to `wg-easy` (`10.42.42.2:<wg_port>`).
   - Inside `wg-easy` v15, `INIT_PORT` sets both the client `Endpoint` port and WireGuard's `ListenPort`, so host and container UDP ports always match (`<wg_port>:<wg_port>/udp`). Because `DOCKER-USER` runs after `nat/PREROUTING`, keeping host port == container port is what allows `--dport <wg_port>` to match accurately.
2. **VPN Client DNS Resolution**:
   - `wg-easy` assigns clients `DNS = 10.42.42.3` (Pi-hole's static Docker bridge IP) via `INIT_DNS`.
   - DNS queries travel encrypted inside the WireGuard tunnel (`10.8.0.x`) into `wg-easy`, where `wg-easy` NATs (`MASQUERADE`) traffic from `wg0` onto its Docker bridge interface `eth0` (`10.42.42.2`) and routes it directly to `pihole` (`10.42.42.3:53`).
   - **Split-tunnel note**: If you change `wg_allowed_ips` from full-tunnel (`0.0.0.0/0`) to a split-tunnel subnet list, you **must** include `vpn_docker_subnet_v4` (`10.42.42.0/24`) in `AllowedIPs` so VPN clients still route DNS queries to `10.42.42.3`.
   - Pi-hole port `53` is **never** published on the host, so it is unreachable from the public internet.
   - Because `wg-easy` NATs VPN clients behind `10.42.42.2`, all VPN DNS queries arrive at Pi-hole from a single bridge IP. Setting `FTLCONF_dns_rateLimit_count=0` and `FTLCONF_dns_rateLimit_interval=0` prevents concurrent VPN clients from tripping Pi-hole's default per-IP rate limit (safe because port `53` is completely isolated from the internet).
   - `FTLCONF_dns_listeningMode=ALL` lets Pi-hole answer queries arriving on its Docker bridge interface.
   - `no-new-privileges` is intentionally omitted on `pihole` because Pi-hole v6's startup script drops privileges to the `pihole` user while relying on Linux file capabilities (`setcap`) on `/usr/bin/pihole-FTL` to bind privileged ports.
3. **Upstream DNS Resolution**:
   - Pi-hole forwards permitted queries to `10.42.42.4#53` (`FTLCONF_dns_upstreams`).
   - In `unbound_mode: "recursive"` (default), Unbound resolves directly against authoritative root/TLD/domain servers with DNSSEC validation (`harden-dnssec-stripped`, `auto-trust-anchor-file`) and QNAME minimization (`qname-minimisation: yes`).
   - In `unbound_mode: "dot"`, Unbound forwards all queries over DNS-over-TLS (`:853`) with TLS certificate verification (`/etc/ssl/certs/ca-certificates.crt`) to `unbound_dot_upstreams`.
   - Unbound's `access-control` refuses queries from any IP outside `127.0.0.0/8` and `vpn_docker_subnet_v4` (plus IPv6 equivalents when enabled).

## `wg-easy` v15 Unattended Bootstrap, Secret Hygiene & Recovery

`wg-easy` v15 replaced legacy v14 `PASSWORD_HASH` / `WG_HOST` variables with an interactive setup wizard backed by SQLite (`/etc/wireguard/wg-easy.db`) and a one-time `INIT_*` unattended bootstrap mechanism.

1. **Setup-state & port-drift detection**: Before generating secrets or starting containers, Ansible runs `roles/vpn_stack/files/inspect_wg_easy_db.py` to inspect `wg-easy.db` read-only (`general_table.setup_step == 0` and `users_table` row count). Any `sqlite3.Error` (such as a locked/corrupt DB or a WAL-mode DB missing `-shm` while stopped) fails loudly rather than falling back to `initialized: false`—to recover, start `wg-easy` cleanly (`docker compose up -d wg-easy`) or checkpoint/inspect the DB before re-running. If already initialized, Ansible also verifies `interfaces_table.port == wg_port` so Docker port mappings and WireGuard `ListenPort` cannot silently drift out of sync.
2. **Ephemeral `INIT_*` bootstrap**: When setup is not yet complete, Ansible renders a temporary root-only (`0600`) override file `docker-compose.init.yml` with `INIT_ENABLED=true` and all required `INIT_*` variable groups, starts the stack, and polls `wg-easy.db` read-only via `roles/vpn_stack/files/inspect_wg_easy_db.py` until `db_exists` is `true` and `initialized` is `true` (`general_table.setup_step == 0` and at least one row in `users_table`), retrying gracefully across transient startup states (DB not yet created, SQLite busy/locked, `setup_step != 0`, or `0` users).
3. **Immediate credential cleanup**: An Ansible `always:` block deletes `docker-compose.init.yml` and steady-state `docker compose up -d` reconciles `wg-easy` so `INIT_PASSWORD` is absent from both disk configs and `docker inspect`.
4. **Post-bootstrap idempotency & recovery**: Once initialized, subsequent runs skip bootstrap and do not regenerate `/opt/vpn-stack/secrets/wg_easy_admin_password` if you deleted it. If a first-run deployment is ever interrupted before `setup_step` reaches `0`, simply re-running `ansible-playbook site.yml` detects the incomplete DB and completes bootstrap cleanly.
5. **Pi-hole API password**: Stored in `/opt/vpn-stack/.env` (`0600`, root-only) and passed into `pihole` as `FTLCONF_webserver_api_password` so Pi-hole v6 applies it deterministically on every startup (reading `.env` or `docker inspect pihole` requires root/`docker` privileges).

## Firewall, `DOCKER-USER`, and SELinux

### Debian / Ubuntu (`ufw`)
- Default policies: `incoming=deny`, `outgoing=allow`, `routed=deny`.
- Allowed inbound: SSH (`ssh_port/tcp`, optionally restricted to `ssh_allowed_cidrs`) and WireGuard (`wg_port/udp`).
- `/etc/ufw/after.rules` (and `/etc/ufw/after6.rules` when IPv6 is enabled) installs a managed `DOCKER-USER` block allowing `RELATED,ESTABLISHED`, non-external interfaces (`br-*`, `lo`), and external `wg_port/udp`, while dropping all other unsolicited external ingress destined for containers.

### AlmaLinux / Rocky 9 & 10 (`firewalld` + SELinux)
- `firewalld` manages host inbound rules on the active default zone (SSH + `wg_port/udp`) while preserving Docker's automatically managed `docker` zone so container networking works cleanly.
- If `firewalld` starts during deployment, Ansible restarts `docker` so Docker re-synchronizes its `docker` zone and bridge bindings.
- Because `firewall-cmd --direct` is deprecated on Enterprise Linux 10, `DOCKER-USER` defense-in-depth is enforced fail-closed by `iptables-nft` and `vpn-docker-user.service` (`After=docker.service firewalld.service`, `PartOf=docker.service`, `ReloadPropagatedFrom=firewalld.service`). The helper script waits up to 10s for the `DOCKER-USER` chain, fails non-zero if `iptables`/`iptables-restore` or `DOCKER-USER` is absent, replaces the `DOCKER-USER` chain atomically via `iptables-restore --noflush` (no flush/append gap), and verifies the `DROP` rule is active. Because containers only publish `wg_port/udp` on `0.0.0.0` (admin UIs bind loopback and port `53` is never published), `DOCKER-USER` serves as defense-in-depth—even during the brief early-boot window while `vpn-docker-user.service` starts after `docker.service`, no non-VPN ports are exposed externally.
- **SELinux**:
  - Host SELinux remains **enforcing** (never disabled).
  - Container-private data mounts (`data/wg-easy`, `data/pihole/etc-pihole`) carry `:Z`, and Unbound's read-only config mount carries `:ro,z` (`0644` permissions for UID/GID `101:102`).
  - Note that Docker CE defaults `selinux-enabled` to `false` in `/etc/docker/daemon.json` (which avoids AVC denials against `wg-easy`'s `SYS_MODULE` / `/lib/modules:ro` without weakening host SELinux policy); the `:Z` / `:ro,z` flags ensure bind mounts are cleanly labeled if you opt into `selinux-enabled: true` (with `domain_kernel_load_modules`) or run with Podman.
  - `/lib/modules:/lib/modules:ro` is **never** relabeled (`:ro` only) so host kernel module contexts remain untouched.

## Pi-hole v6 gravity adlists

`pihole_adlists` (HaGeZi Multi PRO, HaGeZi TIF, AssoEchap Stalkerware Indicators) is reconciled by `roles/vpn_stack/tasks/pihole_adlists.yml` after the stack is healthy, and again by `playbooks/update.yml`. The host-side helper `ensure_pihole_adlists.py` authenticates to the Pi-hole v6 REST API on the loopback Web UI port (`/api/auth`, `/api/lists?type=block`) rather than editing `/etc/pihole/gravity.db`, so Pi-hole itself validates input and owns the schema and locking. The helper is copied to `/opt/vpn-stack/bin/ensure_pihole_adlists.py` (`0750`, root-owned) and executed via `ansible.builtin.command` instead of `ansible.builtin.script`, because `script` runs under a PTY and merges stderr into stdout — without this, failures only showed the SSH "Shared connection ... closed." line instead of the helper's real `ERROR:` output. Both `site.yml` and `playbooks/update.yml` also reconcile `data/pihole/etc-pihole` ownership to `pihole_uid:pihole_gid` (`1000:1000`, `vpn_stack` role defaults) recursively and idempotently before running the helper: Pi-hole v6 runs as the unprivileged `pihole` user (UID/GID 1000), and root-owned contents (e.g. after manual `docker compose` runs as root) would otherwise make API writes fail with "attempt to write a readonly database" on `gravity.db-journal`. Only ownership is repaired — file contents and modes are never modified. The change is additive: absent URLs are added, existing entries (including ones you disabled) are left alone unless `pihole_adlists_reenable: true`, and nothing is ever deleted. `pihole -g` runs only if the helper reports a change (`update.yml` refreshes gravity unconditionally anyway).
