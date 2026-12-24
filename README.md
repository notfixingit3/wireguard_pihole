# wireguard_pihole

Repeatable, hardened Ansible + Docker Compose v2 deployment for a personal VPN server running:

- **WireGuard (`ghcr.io/wg-easy/wg-easy:15`)** — modern WireGuard VPN & Web UI (defaulting to UDP port `443` to traverse restrictive hotel/public Wi-Fi networks, configurable to `51820` or any UDP port).
- **Pi-hole v6 (`pihole/pihole`)** — network-wide DNS ad/tracker blocking using native v6 `FTLCONF_*` configuration (no legacy `setupVars.conf`, `lighttpd`, or `gravity.db` hacks).
- **Unbound (`klutchell/unbound`)** — validating, caching recursive DNS resolver with DNSSEC and QNAME minimization (with an optional DNS-over-TLS forwarding mode).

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

### Why Unbound (`klutchell/unbound`) as the DNS Upstream?

Unbound was chosen over `cloudflared` (DoH), `dnscrypt-proxy`, and direct third-party resolvers because:

1. **No third-party DNS provider trust**: In the default `recursive` mode, Unbound resolves directly against authoritative root and domain nameservers with full DNSSEC validation and QNAME minimization—no single company sees your complete DNS query history.
2. **Lowest maintenance**: `klutchell/unbound` is a tiny distroless multi-arch (`amd64` + `arm64`) image built directly from upstream NLnet Labs Unbound with built-in root hints, RFC 5011 trust anchors, and a native `drill-hc` healthcheck. There are no proxy daemons, socket-activation conflicts, or complex TOML configs to maintain.
3. **Optional encrypted upstream (DoT)**: If you prefer hiding upstream queries from your VPS provider's transit network rather than querying authoritative servers directly, set `unbound_mode: "dot"` in `group_vars/all/main.yml` to enable DNS-over-TLS (`:853`) forwarding using Unbound's built-in TLS support—no extra containers required.

See [docs/architecture.md](docs/architecture.md) for full packet-flow, firewall, and SELinux details.

## Security Defaults

- **Minimal public attack surface**: Only WireGuard (`443/udp`, configurable) and SSH (`22/tcp`, optionally restricted via `ssh_allowed_cidrs`) are exposed publicly.
- **Zero public DNS exposure**: Pi-hole port `53` is **never** published to the host. VPN clients reach Pi-hole strictly across the encrypted WireGuard tunnel and private Docker bridge (`10.42.42.3`).
- **Loopback-only admin UIs**: Both `wg-easy` (`127.0.0.1:51821`) and Pi-hole (`127.0.0.1:8080`) bind only to loopback on the host—never plain HTTP on `0.0.0.0`.
- **Defense-in-depth `DOCKER-USER` rules**: Host firewalls (`ufw` on Debian/Ubuntu, `firewalld` + `vpn-docker-user.service` on AlmaLinux/Rocky) drop unsolicited external ingress to containers except the configured WireGuard UDP port.
- **No hardcoded credentials**: Strong 32-character random passwords are generated on first run into root-only (`0600`) files under `/opt/vpn-stack/secrets/` unless supplied via Ansible Vault. All secret tasks use `no_log: true`, and `wg-easy`'s one-time `INIT_PASSWORD` override file is deleted immediately after first-run initialization.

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

Review `group_vars/all/main.yml` and adjust as needed (timezone, `wg_port`, `vpn_public_host`, `ssh_allowed_cidrs`, `unbound_mode`, etc.).

*(Optional)* To supply your own passwords via Ansible Vault instead of auto-generating them on the server:

```bash
cp group_vars/all/vault.yml.example group_vars/all/vault.yml
# Edit passwords, then encrypt:
ansible-vault encrypt group_vars/all/vault.yml
```

### 3. Deploy

```bash
ansible-playbook site.yml
```

(Add `--ask-vault-pass` if using `group_vars/all/vault.yml`, or `-K` if your SSH user requires a `sudo` password.)

### 4. Retrieve Auto-Generated Credentials

If you did not supply passwords via Vault, retrieve the generated passwords directly on the server over SSH:

```bash
ssh root@<server-ip> 'cat /opt/vpn-stack/secrets/wg_easy_admin_password'
ssh root@<server-ip> 'cat /opt/vpn-stack/secrets/pihole_api_password'
```

Save them in your password manager. You may delete `/opt/vpn-stack/secrets/wg_easy_admin_password` afterward (Pi-hole continues reading its password via `/opt/vpn-stack/.env` unless you rotate it).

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

## Adding Extended Blocklists in Pi-hole v6

Pi-hole v6 replaces legacy direct `gravity.db` SQL hacks with native Web UI, Teleporter, and REST API list management. To add curated lists (such as [Firebog](https://firebog.net/) or [HaGeZi](https://github.com/hagezi/dns-blocklists)):

1. Open Pi-hole Admin -> **Lists**.
2. Paste list URLs and click **Add blocklist**.
3. Run **Tools -> Update Gravity** (or run `ansible-playbook playbooks/update.yml`).

## Day-2 Updates

Pull updated container images and refresh Pi-hole gravity blocklists safely:

```bash
ansible-playbook playbooks/update.yml
```

## Migrating From Legacy Bare-Metal Deployments

If you are upgrading an existing droplet running the old bare-metal `ngoduykhanh/wireguard-ui` + Pi-hole v5 + `cloudflared` / `dnscrypt-proxy` setup, **do not run `site.yml` first**. Follow [docs/migration.md](docs/migration.md) and run the non-destructive backup playbook:

```bash
ansible-playbook playbooks/migrate_backup.yml
```

## Key Configuration Variables (`group_vars/all/main.yml`)

| Variable | Default | Description |
| :--- | :--- | :--- |
| `vpn_stack_dir` | `/opt/vpn-stack` | Host directory for Compose files, configs, secrets, and persistent data |
| `vpn_timezone` | `UTC` | Timezone passed to Pi-hole |
| `vpn_public_host` | `""` | Public FQDN/IP written into client configs (defaults to `ansible_host`) |
| `vpn_enable_ipv6` | `false` | Enable IPv6 on Docker bridge, WireGuard, and Unbound |
| `wg_port` | `443` | Public WireGuard UDP port (also sets `wg-easy` `ListenPort`) |
| `wg_ipv4_cidr` | `10.8.0.0/24` | WireGuard VPN client IPv4 subnet |
| `wg_easy_admin_username` | `vpnadmin` | Initial `wg-easy` v15 admin username |
| `wg_easy_ui_port` | `51821` | Localhost port for `wg-easy` Web UI |
| `pihole_ui_port` | `8080` | Localhost port for Pi-hole v6 Web UI |
| `pihole_query_logging` | `true` | Enable/disable Pi-hole DNS query logging |
| `unbound_mode` | `recursive` | `recursive` (direct root DNSSEC) or `dot` (DNS-over-TLS forwarding) |
| `ssh_allowed_cidrs` | `[]` | Restrict SSH to specific management CIDRs (empty = allow any) |
| `ssh_harden_config` | `false` | Opt-in SSH key-only hardening drop-in (verifies `authorized_keys` first) |
| `system_upgrade_packages` | `false` | Opt-in OS package upgrade (off by default to keep runs predictable) |

## Repository Structure

```text
├── ansible.cfg
├── site.yml                      # Main entrypoint (imports playbooks/deploy.yml)
├── collections/requirements.yml  # Required Ansible Galaxy collections
├── group_vars/all/
│   ├── main.yml                  # Default configuration variables
│   └── vault.yml.example         # Example Ansible Vault secret overrides
├── inventory/
│   └── hosts.ini.example         # Example inventory
├── playbooks/
│   ├── deploy.yml                # Full deployment playbook
│   ├── migrate_backup.yml        # Non-destructive legacy backup & optional service stop
│   └── update.yml                # Image update & Pi-hole gravity refresh
├── roles/
│   ├── system/                   # OS/arch check, baseline packages, sysctl, wg module, opt-in SSH hardening
│   ├── docker/                   # Official Docker Engine + Compose v2 installation
│   ├── firewall/                 # UFW / firewalld + DOCKER-USER ingress protection
│   └── vpn_stack/                # Secrets, Unbound config, Compose stack, wg-easy v15 unattended bootstrap
└── docs/
    ├── architecture.md           # Network, DNS, firewall, and SELinux design
    └── migration.md              # Safe backup-first migration & rollback guide
```

## License & Notes

See [CHANGELOG.md](CHANGELOG.md) for release history and [TODO.md](TODO.md) for planned enhancements.
