# wireguard_pihole

Repeatable, hardened Ansible + Docker Compose v2 deployment for a personal VPN server running:

- **WireGuard (`ghcr.io/wg-easy/wg-easy:15`)** — modern WireGuard VPN & Web UI (defaulting to UDP port `443` to traverse restrictive hotel/public Wi-Fi networks, configurable to `51820` or any UDP port).
- **Pi-hole v6 (`pihole/pihole:2026.12.0`)** — network-wide DNS ad/tracker blocking using native v6 `FTLCONF_*` configuration (no legacy `setupVars.conf`, `lighttpd`, or `gravity.db` hacks) with a managed default gravity set (HaGeZi PRO + TIF, AssoEchap stalkerware) applied via the v6 REST API.
- **Unbound (`klutchell/unbound:1.26.3`)** — validating, caching recursive DNS resolver with DNSSEC and QNAME minimization (with an optional DNS-over-TLS forwarding mode).

## Why This Exists

- Bypass restrictive hotel and public Wi-Fi filtering (WireGuard over `443/udp`).
- Keep DNS and internet traffic private and ad-free on untrusted networks.
- Spin up or rebuild DigitalOcean (or AWS/Azure/Hetzner) droplets cleanly, idempotently, and securely.

## Supported Platforms

Both **`amd64` (`x86_64`)** and **`arm64` (`aarch64`)** are supported:

- Ubuntu 24.04 LTS (`noble`), 26.04 LTS (`resolute`)
- Debian 12 (`bookworm`), 13 (`trixie`)
- AlmaLinux 9, 10 (with SELinux enforcing and `firewalld`)
- Rocky Linux 9, 10 (with SELinux enforcing and `firewalld`)

## Architecture & DNS Choice

All three containers run on an isolated private Docker bridge network (`vpn_net`, `10.42.42.0/24`) with static IPs (no `network_mode: host`):

```text
Internet ──UDP 443──► wg-easy (10.42.42.2) ──DNS 53──► Pi-hole v6 (10.42.42.3) ──DNS 53──► Unbound (10.42.42.4) ──► Root/Authoritative DNS
                                                                                                                    (or optional DoT :853)
Admin (SSH tunnel):
  127.0.0.1:51821 ──► wg-easy Web UI
  127.0.0.1:8080  ──► Pi-hole v6 Web UI (/admin)
```

### Why Unbound (`klutchell/unbound:1.26.3`) as the DNS Upstream?

Unbound was chosen over `cloudflared` (DoH), `dnscrypt-proxy`, and direct third-party resolvers because:

1. **No third-party DNS provider trust**: In the default `recursive` mode, Unbound resolves directly against authoritative root and domain nameservers with full DNSSEC validation and QNAME minimization—no single company sees your complete DNS query history.
2. **Lowest maintenance**: `klutchell/unbound` is a tiny distroless multi-arch (`amd64` + `arm64`) image built directly from upstream NLnet Labs Unbound with built-in root hints, RFC 5011 trust anchors, and a native `drill-hc` healthcheck. There are no proxy daemons, socket-activation conflicts, or complex TOML configs to maintain.
3. **Optional encrypted upstream (DoT)**: If you prefer hiding upstream queries from your VPS provider's transit network rather than querying authoritative servers directly, set `unbound_mode: "dot"` in `inventory/group_vars/all/main.yml` to enable DNS-over-TLS (`:853`) forwarding using Unbound's built-in TLS support—no extra containers required.

See [docs/architecture.md](docs/architecture.md) for full packet-flow, firewall, and SELinux details.

## Security Defaults

- **Minimal public attack surface**: Only WireGuard (`443/udp`, configurable) and SSH (`22/tcp`, optionally restricted via `ssh_allowed_cidrs`) are exposed publicly.
- **Zero public DNS exposure**: Pi-hole port `53` is **never** published to the host. VPN clients reach Pi-hole strictly across the encrypted WireGuard tunnel and private Docker bridge (`10.42.42.3`).
- **Loopback-only admin UIs**: Both `wg-easy` (`127.0.0.1:51821`) and Pi-hole (`127.0.0.1:8080`) bind only to loopback on the host—enforced by an Ansible assertion unless `vpn_allow_non_loopback_ui: true` is explicitly set.
- **Fail-closed `DOCKER-USER` defense-in-depth**: Host firewalls (`ufw` on Debian/Ubuntu, `firewalld` + `iptables-nft` + `vpn-docker-user.service` on AlmaLinux/Rocky) drop unsolicited external ingress to containers except the configured WireGuard UDP port.
- **Legacy-droplet safety gate**: `site.yml` refuses to deploy onto hosts where legacy bare-metal `wireguard-ui` / Pi-hole / `cloudflared` artifacts or active services are detected until you back up, stop legacy services, and pass `-e vpn_allow_legacy_host=true`.
- **No hardcoded credentials**: Strong 32-character random passwords are generated on first run into root-only (`0600`) files under `/opt/vpn-stack/secrets/` unless supplied via Ansible Vault. All secret-handling tasks use `no_log: true`.
  - `wg-easy`'s temporary `docker-compose.init.yml` is deleted immediately after `wg-easy.db` reports setup completion (`general_table.setup_step == 0` and at least one user in `users_table`), and `wg-easy` is reconciled without `INIT_PASSWORD` in disk files or container environment.
  - Pi-hole's API password is stored in `/opt/vpn-stack/.env` (`0600`, root-only) and passed into the `pihole` container environment via `FTLCONF_webserver_api_password` so Pi-hole v6 enforces it consistently across recreations (inspecting container env requires root/`docker` access).

## External Cloud Firewall

In your DigitalOcean Cloud Firewall (or AWS Security Group / Azure NSG), open **only**:

| Protocol | Port | Source | Purpose |
| :--- | :--- | :--- | :--- |
| UDP | `443` (or your `wg_port`) | Any (`0.0.0.0/0`, `::/0`) | WireGuard VPN |
| TCP | `22` (or your `ssh_port`) | Your management IP (recommended) or Any | SSH & Admin UI tunneling |

Do **not** open ports `53`, `80`, `443/tcp`, `8080`, `8443`, or `51821` publicly.

## Quick Start

### 1. Install Prerequisites (Control Machine)

Requires Ansible (`ansible-core >= 2.16`) and the collections declared in `collections/requirements.yml`:

```bash
ansible-galaxy collection install -r collections/requirements.yml
```

### 2. Configure Inventory & Variables

Copy the example inventory (the real `inventory/hosts.ini` is gitignored):

```bash
cp inventory/hosts.ini.example inventory/hosts.ini
```

Edit `inventory/hosts.ini` with your droplet's public IP/FQDN and SSH user.

Review `inventory/group_vars/all/main.yml` and adjust as needed (timezone, `wg_port`, `vpn_public_host`, `ssh_allowed_cidrs`, `unbound_mode`, etc.).

> **Lockout Warning (`ssh_allowed_cidrs`)**: If you set `ssh_allowed_cidrs` to a non-empty list, make sure your Ansible control host's current egress IP is included before running `site.yml`, or you will lock yourself out of SSH. If you later revert `ssh_allowed_cidrs` back to `[]`, unrestricted SSH is re-added without automatically deleting prior per-CIDR rules (you can prune them with `ufw status numbered` / `ufw delete <num>` on Debian/Ubuntu).

*(Optional)* To supply your own passwords via Ansible Vault instead of auto-generating them on the server:

```bash
cp inventory/group_vars/all/vault.yml.example inventory/group_vars/all/vault.yml
# Edit passwords, then encrypt:
ansible-vault encrypt inventory/group_vars/all/vault.yml
```

### 3. Deploy

```bash
ansible-playbook site.yml
```

(Add `--ask-vault-pass` if using `inventory/group_vars/all/vault.yml`, or `-K` if your SSH user requires a `sudo` password.)

### 4. Retrieve Auto-Generated Credentials

If you did not supply passwords via Vault, retrieve the generated passwords directly on the server over SSH:

```bash
ssh root@<server-ip> 'cat /opt/vpn-stack/secrets/wg_easy_admin_password'
ssh root@<server-ip> 'cat /opt/vpn-stack/secrets/pihole_api_password'
```

Save both in your password manager. You may safely delete `/opt/vpn-stack/secrets/wg_easy_admin_password` afterward—once `wg-easy` setup has completed, subsequent Ansible runs will **not** regenerate it (and changing `wg_easy_admin_password` in Vault later will not change the existing `wg-easy` database; update it in the `wg-easy` Web UI instead). Keep `/opt/vpn-stack/secrets/pihole_api_password` unless you supply `pihole_api_password` via Vault.

## Accessing the Admin Web UIs

### Option A: SSH Local Port Forwarding (Recommended)

From your workstation, open an SSH tunnel:

```bash
ssh -N \
  -L 51821:127.0.0.1:51821 \
  -L 8080:127.0.0.1:8080 \
  root@<server-ip>
```

Then open in your browser:

- **wg-easy v15 UI**: `http://127.0.0.1:51821` (default username: `vpnadmin`)
- **Pi-hole v6 Admin**: `http://127.0.0.1:8080/admin`

Create a WireGuard client in `wg-easy`, scan the QR code or download the `.conf` file, and connect. New clients automatically use Pi-hole (`10.42.42.3`) for DNS.

### Option B: Over the Encrypted WireGuard VPN

Once connected to your WireGuard VPN, you can also access both UIs directly over the encrypted tunnel without an SSH session:

- **wg-easy v15 UI**: `http://10.42.42.2:51821`
- **Pi-hole v6 Admin**: `http://10.42.42.3/admin`

> **Note**: Both UIs require authentication and are unreachable from the public internet. If you share the VPN with untrusted guests, consider restricting VPN-to-UI access via `wg-easy` firewall hooks or using SSH tunneling exclusively.

## Important `wg-easy` v15 Operational Notes

- **First-boot-only `INIT_*` settings**: `wg_port`, `vpn_public_host`, `wg_ipv4_cidr`, `wg_ipv6_cidr`, `wg_allowed_ips`, `wg_easy_admin_username`, and `wg_easy_admin_password` are applied **only** during initial `wg-easy` bootstrap. After initialization, change them inside the `wg-easy` Admin UI. If you later change `wg_port` in `inventory/group_vars/all/main.yml`, update **Admin -> Interface -> Port** in `wg-easy` first—`site.yml` checks `wg-easy.db` and fails fast if `wg_port` and WireGuard's `ListenPort` diverge.
- **Split-tunnel DNS routing**: Full-tunnel (`wg_allowed_ips: "0.0.0.0/0"`) routes DNS to Pi-hole automatically. If you configure split-tunnel `AllowedIPs`, you **must** include `vpn_docker_subnet_v4` (for example `10.8.0.0/24,10.42.42.0/24`) so clients can still reach Pi-hole at `10.42.42.3`.
- **Bootstrap recovery**: If an initial deployment was interrupted before `wg-easy` finished initializing, simply re-run `ansible-playbook site.yml`—`roles/vpn_stack/files/inspect_wg_easy_db.py` inspects `general_table.setup_step` and `users_table` inside `wg-easy.db` (not just file existence) and will re-run bootstrap cleanly. If `wg-easy.db` cannot be read (e.g., locked or WAL-mode without `-shm` while stopped), Ansible fails safely instead of treating the DB as uninitialized; start `wg-easy` (`docker compose -f /opt/vpn-stack/docker-compose.yml up -d wg-easy`) or checkpoint/inspect the DB before re-running. You can verify completion on the server by checking container status (`docker compose -f /opt/vpn-stack/docker-compose.yml ps`) and running a read-only SQLite check on `/opt/vpn-stack/data/wg-easy/wg-easy.db`: `python3 -c 'import sqlite3; c=sqlite3.connect("file:/opt/vpn-stack/data/wg-easy/wg-easy.db?mode=ro", uri=True); print("setup_step:", c.execute("SELECT setup_step FROM general_table LIMIT 1").fetchone(), "users:", c.execute("SELECT COUNT(*) FROM users_table").fetchone())'` (expecting `setup_step: (0,) users: (1,)`).

## Adding Extended Blocklists in Pi-hole v6

The stack ships with a managed default gravity set, defined by `pihole_adlists` in `inventory/group_vars/all/main.yml`:

| List | URL |
|------|-----|
| HaGeZi Multi PRO (Adblock) | `https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@latest/adblock/pro.txt` |
| HaGeZi Threat Intelligence Feeds (Adblock) | `https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@latest/adblock/tif.txt` |
| AssoEchap Stalkerware Indicators | `https://raw.githubusercontent.com/AssoEchap/stalkerware-indicators/master/generated/hosts` |

`site.yml` and `playbooks/update.yml` apply them through the authenticated Pi-hole v6 REST API (`roles/vpn_stack/files/ensure_pihole_adlists.py`, deployed to `/opt/vpn-stack/bin/ensure_pihole_adlists.py` and run on the host against the loopback Web UI port without a PTY, so the API password never appears on a command line and the helper's stdout/stderr stay separate). Before running it, Ansible reconciles `/opt/vpn-stack/data/pihole/etc-pihole` ownership to `pihole_uid:pihole_gid` (role defaults `1000:1000`, the in-container `pihole` user), repairing root-owned contents idempotently without touching any data. `gravity.db` is never edited or replaced directly. The behavior is strictly **additive and idempotent**:

- Missing URLs are added (enabled) and `pihole -g` runs **only when something changed**; re-runs are no-ops. Fresh and existing installs behave the same, and the helper retries while Pi-hole is still starting.
- Lists you added yourself, Pi-hole's own default list, allowlists/denylists, groups, and all other settings are never removed or modified. Removing a URL from `pihole_adlists` does **not** delete it from Pi-hole (remove it in the Web UI).
- If you deliberately **disable** a managed list in the Web UI, it stays disabled and the run reports it. Set `pihole_adlists_reenable: true` to have Ansible re-enable managed lists instead.
- Set `pihole_manage_adlists: false` to opt out entirely and manage lists only in the Web UI.

To add your own lists, use Pi-hole Admin -> **Lists** (paste URLs, **Add blocklist**), or append URLs to `pihole_adlists`, then run **Tools -> Update Gravity** (or `ansible-playbook playbooks/update.yml`). Other curated sources such as [Firebog](https://firebog.net/) work the same way.

## Day-2 Updates & Pinned Tags

`pihole_image` (`pihole/pihole:2026.12.0`) and `unbound_image` (`klutchell/unbound:1.26.3`) are pinned to explicit versions for reproducibility, while `wg_easy_image` (`ghcr.io/wg-easy/wg-easy:15`) tracks v15 releases:

- Run `ansible-playbook playbooks/update.yml` to pull newer digests for your configured tags (such as `wg-easy:15` minor/patch updates), ensure the managed Pi-hole adlists exist (additive), and refresh Pi-hole gravity blocklists.
- To upgrade pinned Pi-hole or Unbound versions, bump `pihole_image` / `unbound_image` in `inventory/group_vars/all/main.yml` and run `ansible-playbook site.yml`.

## Migrating From Legacy Bare-Metal Deployments

If you are upgrading an existing droplet running the old bare-metal `ngoduykhanh/wireguard-ui` + Pi-hole v5 + `cloudflared` / `dnscrypt-proxy` setup, **do not run `site.yml` first** (`site.yml` enforces a safety gate that blocks deployment until migration prep is complete). Follow [docs/migration.md](docs/migration.md) and run the non-destructive backup playbook:

```bash
ansible-playbook playbooks/migrate_backup.yml
```

## Key Configuration Variables (`inventory/group_vars/all/main.yml`)

| Variable | Default | Description |
| :--- | :--- | :--- |
| `vpn_stack_dir` | `/opt/vpn-stack` | Host directory for Compose files, configs, secrets, and persistent data |
| `vpn_timezone` | `UTC` | Timezone passed to Pi-hole |
| `vpn_public_host` | `""` | Public FQDN/IP written into client configs on first boot (defaults to `ansible_host`) |
| `vpn_enable_ipv6` | `false` | Enable IPv6 on Docker bridge, WireGuard, and Unbound |
| `vpn_allow_legacy_host` | `false` | Safety gate acknowledging migration from a legacy bare-metal host |
| `vpn_allow_non_loopback_ui` | `false` | Safety gate allowing non-loopback `*_ui_bind_ip` overrides |
| `docker_apt_suite` | `""` | Optional Docker APT suite override on Debian/Ubuntu (defaults to distro codename) |
| `wg_port` | `443` | Public WireGuard UDP port (also sets `wg-easy` `ListenPort` on first boot) |
| `wg_ipv4_cidr` | `10.8.0.0/24` | WireGuard VPN client IPv4 subnet (first boot only) |
| `wg_easy_admin_username` | `vpnadmin` | Initial `wg-easy` v15 admin username (first boot only) |
| `wg_easy_ui_port` | `51821` | Localhost port for `wg-easy` Web UI |
| `pihole_image` | `pihole/pihole:2026.12.0` | Pinned Pi-hole v6 image tag |
| `pihole_ui_port` | `8080` | Localhost port for Pi-hole v6 Web UI |
| `pihole_uid` / `pihole_gid` | `1000` / `1000` | Owner UID/GID for `data/pihole/etc-pihole` (`vpn_stack` role defaults; match the in-container `pihole` user) |
| `pihole_query_logging` | `true` | Enable/disable Pi-hole DNS query logging |
| `pihole_manage_adlists` | `true` | Additively ensure the `pihole_adlists` gravity lists via the Pi-hole v6 API |
| `pihole_adlists` | HaGeZi PRO + TIF, AssoEchap stalkerware | Managed adlist URLs (user-added lists are never removed) |
| `pihole_adlists_reenable` | `false` | Re-enable managed lists you disabled in Pi-hole (default respects your choice) |
| `unbound_image` | `klutchell/unbound:1.26.3` | Pinned multi-arch Unbound image tag |
| `unbound_mode` | `recursive` | `recursive` (direct root DNSSEC) or `dot` (DNS-over-TLS forwarding) |
| `ssh_allowed_cidrs` | `[]` | Restrict SSH to specific management CIDRs (include your control host IP!) |
| `ssh_harden_config` | `false` | Opt-in SSH key-only hardening drop-in (`00-vpn-hardening.conf`, verifies login user `authorized_keys`) |
| `system_upgrade_packages` | `false` | Opt-in OS package upgrade (off by default to keep runs predictable) |

## Repository Structure

```text
├── ansible.cfg
├── site.yml                                   # Main entrypoint (imports playbooks/deploy.yml)
├── collections/requirements.yml               # Required Ansible Galaxy collections
├── inventory/
│   ├── hosts.ini.example                      # Example inventory
│   └── group_vars/all/
│       ├── main.yml                           # Default configuration variables (loaded by all playbooks)
│       └── vault.yml.example                  # Example Ansible Vault secret overrides
├── playbooks/
│   ├── deploy.yml                             # Full deployment playbook
│   ├── migrate_backup.yml                     # Non-destructive legacy backup & optional service stop
│   └── update.yml                             # Image digest pull & Pi-hole gravity refresh
├── scripts/
│   └── backup_sqlite.py                       # Consistent SQLite online backup helper for migrate_backup.yml
├── roles/
│   ├── system/                                # OS/arch check, legacy gate, packages, sysctl, wg module, opt-in SSH hardening
│   ├── docker/                                # Official Docker Engine + Compose v2 installation (with APT suite pre-check)
│   ├── firewall/                              # UFW / firewalld + fail-closed DOCKER-USER ingress protection
│   └── vpn_stack/                             # Secrets, Unbound config, Compose stack, wg-easy v15 unattended bootstrap
└── docs/
    ├── architecture.md                        # Network, DNS, firewall, and SELinux design
    └── migration.md                           # Safe backup-first migration & rollback guide
```

## License & Notes

See [CHANGELOG.md](CHANGELOG.md) for release history and [TODO.md](TODO.md) for planned enhancements.
