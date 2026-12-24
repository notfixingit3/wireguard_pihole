# Architecture

## Overview

The stack uses Ansible to prepare and harden the host OS, install Docker Engine and Docker Compose v2 from Docker's official repositories, configure the host firewall, and run three containers on a dedicated private Docker bridge network (`vpn_net`).

None of the containers use `network_mode: host`.

## Container Topology & Static Addressing

| Service | Image | Static IPv4 (`vpn_net`) | Published Host Ports | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `wg-easy` | `ghcr.io/wg-easy/wg-easy:15` | `10.42.42.2` | `0.0.0.0:443:443/udp`, `127.0.0.1:51821:51821/tcp` | WireGuard VPN server & management UI |
| `pihole` | `pihole/pihole:2026.12.0` | `10.42.42.3` | `127.0.0.1:8080:80/tcp` | DNS ad/tracker blocker & Web UI |
| `unbound` | `klutchell/unbound:latest` | `10.42.42.4` | *(none)* | Validating recursive DNS resolver (or DoT forwarder) |

## End-to-End Packet & DNS Flow

1. **VPN Tunnel Ingress**:
   - A WireGuard client sends encrypted UDP packets to `<public-ip>:443` (or your configured `wg_port`).
   - Host firewall (`ufw` / `firewalld`) and `DOCKER-USER` allow UDP `wg_port` on the external interface.
   - Docker DNATs UDP `wg_port` to `wg-easy` (`10.42.42.2:<wg_port>`).
   - Inside `wg-easy` v15, `INIT_PORT` sets both the client `Endpoint` port and WireGuard's `ListenPort`, so host and container UDP ports always match (`{{ wg_port }}:{{ wg_port }}/udp`).
2. **VPN Client DNS Resolution**:
   - `wg-easy` assigns clients `DNS = 10.42.42.3` (Pi-hole's static Docker bridge IP) via `INIT_DNS`.
   - DNS queries travel encrypted inside the WireGuard tunnel (`10.8.0.x`) into `wg-easy`, where `wg-easy` NATs (`MASQUERADE`) traffic from `wg0` onto its Docker bridge interface `eth0` (`10.42.42.2`) and routes it directly to `pihole` (`10.42.42.3:53`).
   - Pi-hole port `53` is **never** published on the host, so it is unreachable from the public internet.
   - Because `wg-easy` NATs VPN clients behind `10.42.42.2`, all VPN DNS queries arrive at Pi-hole from a single bridge IP. Setting `FTLCONF_dns_rateLimit_count=0` and `FTLCONF_dns_rateLimit_interval=0` prevents concurrent VPN clients from tripping Pi-hole's default per-IP rate limit (safe because port `53` is completely isolated from the internet).
   - `FTLCONF_dns_listeningMode=ALL` lets Pi-hole answer queries arriving on its Docker bridge interface.
3. **Upstream DNS Resolution**:
   - Pi-hole forwards permitted queries to `10.42.42.4#53` (`FTLCONF_dns_upstreams`).
   - In `unbound_mode: "recursive"` (default), Unbound resolves directly against authoritative root/TLD/domain servers with DNSSEC validation (`harden-dnssec-stripped`, `auto-trust-anchor-file`) and QNAME minimization (`qname-minimisation: yes`).
   - In `unbound_mode: "dot"`, Unbound forwards all queries over DNS-over-TLS (`:853`) with TLS certificate verification (`/etc/ssl/certs/ca-certificates.crt`) to `unbound_dot_upstreams`.
   - Unbound's `access-control` refuses queries from any IP outside `127.0.0.0/8` and `vpn_docker_subnet_v4` (plus IPv6 equivalents when enabled).

## `wg-easy` v15 Unattended Bootstrap & Secret Hygiene

`wg-easy` v15 replaced legacy v14 `PASSWORD_HASH` / `WG_HOST` variables with an interactive setup wizard backed by SQLite (`/etc/wireguard/wg-easy.db`) and a one-time `INIT_*` unattended bootstrap mechanism.

To achieve fully automated, idempotent deployments without leaving plaintext admin credentials in Docker Compose files or container metadata:

1. On a fresh host (when `/opt/vpn-stack/data/wg-easy/wg-easy.db` does not exist), Ansible writes a temporary root-only (`0600`) override file `docker-compose.init.yml` with `INIT_ENABLED=true` and all required `INIT_*` variable groups.
2. Ansible starts the stack with `-f docker-compose.yml -f docker-compose.init.yml` and waits until `wg-easy.db` is created and port `51821` accepts connections.
3. Ansible immediately deletes `docker-compose.init.yml` (guaranteed via a `block`/`always` handler) and runs `docker compose -f docker-compose.yml up -d`, recreating `wg-easy` cleanly so `INIT_PASSWORD` is absent from both disk configs and `docker inspect`.
4. Subsequent Ansible runs detect `wg-easy.db`, skip bootstrap, and remain 100% idempotent.

## Firewall, `DOCKER-USER`, and SELinux

### Debian / Ubuntu (`ufw`)
- Default policies: `incoming=deny`, `outgoing=allow`, `routed=deny`.
- Allowed inbound: SSH (`ssh_port/tcp`, optionally restricted to `ssh_allowed_cidrs`) and WireGuard (`wg_port/udp`).
- `/etc/ufw/after.rules` (and `/etc/ufw/after6.rules` when IPv6 is enabled) installs a managed `DOCKER-USER` block allowing `RELATED,ESTABLISHED`, non-external interfaces (`br-*`, `lo`), and external `wg_port/udp`, while dropping all other unsolicited external ingress destined for containers.

### AlmaLinux / Rocky 9 & 10 (`firewalld` + SELinux)
- `firewalld` manages host inbound rules on the active default zone (SSH + `wg_port/udp`) while preserving Docker's automatically managed `docker` zone so container networking works cleanly.
- If `firewalld` starts during deployment, Ansible restarts `docker` so Docker re-synchronizes its `docker` zone and bridge bindings.
- Because `firewall-cmd --direct` is deprecated on Enterprise Linux 10, `DOCKER-USER` defense-in-depth is managed by a clean systemd unit (`vpn-docker-user.service`, ordered `After=docker.service firewalld.service` and bound with `PartOf=docker.service`) that applies the rules safely whenever the `DOCKER-USER` chain exists.
- **SELinux remains enforcing**:
  - Container-private data bind mounts (`data/wg-easy`, `data/pihole/etc-pihole`) use `:Z`.
  - Unbound's read-only config mount uses `:ro,z` with `0644` file permissions so UID/GID `101:102` can read it.
  - `/lib/modules:/lib/modules:ro` is **never** relabeled (`:ro` only) so host kernel module labels remain untouched.
