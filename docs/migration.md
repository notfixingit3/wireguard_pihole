# Migrating From Legacy Bare-Metal Deployments

This guide explains how to safely migrate an existing droplet running the legacy bare-metal setup (`ngoduykhanh/wireguard-ui`, bare-metal Pi-hole v5/v6, `nginx`, and `cloudflared` or `dnscrypt-proxy`) to the new Docker Compose v2 stack (`wg-easy` v15 + Pi-hole v6 + Unbound).

> **Safety Rule**: Every migration step below is **backup-first and non-destructive**. Neither `playbooks/migrate_backup.yml` nor `site.yml` deletes your legacy files (`/etc/wireguard`, `/opt/wireguard-ui`, `/etc/pihole`, etc.). In addition, `site.yml` enforces a preflight safety gate that refuses to run on a host with legacy artifacts until you explicitly pass `-e vpn_allow_legacy_host=true` after stopping conflicting legacy services.

## Step 0: Take a Cloud Snapshot (Strongly Recommended)

Before touching a live droplet, take a **DigitalOcean Droplet Snapshot** (or AWS AMI / Azure Snapshot). A provider-level snapshot gives you an instant, zero-risk rollback if anything goes wrong.

## Step 1: Run the Non-Destructive Backup Playbook

Make sure your droplet is listed in `inventory/hosts.ini`, then run:

```bash
ansible-playbook playbooks/migrate_backup.yml
```

This creates a root-only (`0600`) timestamped archive, firewall status snapshot, consistent SQLite snapshot of `gravity.db` (if present and live), and manifest under `/root/vpn-legacy-backup/`:

- `/etc/wireguard/` (including `wg0.conf` with server private key and peer public/preshared keys)
- `/opt/wireguard-ui/` (including `db/server/keypair.json`, `db/server/interfaces.json`, and `db/clients/*.json`)
- `/etc/pihole/` (including `gravity.db`, `adlists.list`, `custom.list`, `pihole.toml` / `setupVars.conf`)
- `/etc/dnsmasq.d/`, `/etc/cloudflared/`, `/etc/dnscrypt-proxy/`, legacy Nginx configs, and systemd unit files
- `/etc/ufw/` or `/etc/firewalld/` plus a text snapshot of current firewall rules (`firewall-ufw-*.txt` / `firewall-firewalld-*.txt`) for clean rollback

> **Tip**: If you also want an official Pi-hole export before cutting over, export a Teleporter archive from your existing Pi-hole Web UI (**Settings -> Teleporter**). When running Step 3 with `-e legacy_stop_services=true`, `pihole-FTL` is stopped *before* archiving `/etc/pihole` so all SQLite databases are completely quiescent in the final archive.

Copy the backups to your local machine before proceeding:

```bash
scp root@<server-ip>:/root/vpn-legacy-backup/legacy-vpn-backup-*.tar.gz ./backups/
```

(`backups/` is gitignored.)

## Step 2: Choose Your Migration Strategy

### Strategy A: Clean Cutover (Recommended for Personal Droplets)

If you only have a handful of personal devices (phone, laptop, tablet):

1. Stop legacy services (Step 3).
2. Deploy the new stack (`ansible-playbook site.yml -e vpn_allow_legacy_host=true`, Step 4).
3. Open `wg-easy` over an SSH tunnel, create fresh client profiles, and import the new QR codes / `.conf` files on your devices.
4. Optionally import your custom blocklists/allowlists into Pi-hole v6 via the Pi-hole Web UI. The deploy already adds the managed default gravity set (`pihole_adlists`: HaGeZi PRO + TIF and AssoEchap stalkerware) additively, so imported or manually added lists are kept alongside it.

**Pros**: Cleanest key rotation, automatic `DNS = 10.42.42.3`, zero manual database conversion.

### Strategy B: Preserve Existing WireGuard Client Configs (Same Server & Peer Keys)

If you have devices you cannot easily re-scan right away and want existing client `.conf` files to keep working with the same server public key, endpoint port (`443/udp`), and peer keys:

1. **Match the legacy VPN subnet and port**:
   - Inspect your backed-up `/etc/wireguard/wg0.conf` to note the legacy server `Address` (commonly `10.252.1.1/24` in `ngoduykhanh/wireguard-ui`) and `ListenPort` (commonly `443`).
   - Set `wg_port` and `wg_ipv4_cidr` in `inventory/group_vars/all/main.yml` to match (for example, `wg_ipv4_cidr: "10.252.1.0/24"` and `wg_port: 443`).
2. **Import legacy keys into `wg-easy` v15**:
   - `wg-easy` v15's setup wizard includes a built-in JSON importer that accepts the `wg-easy` v14 backup structure:
     ```json
     {
       "server": {
         "privateKey": "<from /etc/wireguard/wg0.conf or /opt/wireguard-ui/db/server/keypair.json>",
         "publicKey": "<from /opt/wireguard-ui/db/server/keypair.json>",
         "address": "10.252.1.1"
       },
       "clients": {
         "client-1": {
           "name": "laptop",
           "address": "10.252.1.2",
           "privateKey": "<from /opt/wireguard-ui/db/clients/*.json or empty string>",
           "publicKey": "<peer PublicKey from wg0.conf>",
           "preSharedKey": "<peer PresharedKey from wg0.conf or empty string>",
           "enabled": true
         }
       }
     }
     ```
   - To use the interactive v15 import wizard instead of unattended setup: stop `wg-easy`, move `/opt/vpn-stack/data/wg-easy/wg-easy.db` aside, start `wg-easy` without `docker-compose.init.yml`, open `http://127.0.0.1:51821` via SSH tunnel, create your admin account, and choose **Migrate / Import** using the JSON document above.
3. **Keep DNS working for existing clients**:
   - Existing legacy client configs point `DNS =` at the old host WireGuard IP (for example `10.252.1.1`), whereas the new containerized Pi-hole listens at `10.42.42.3`.
   - Either update `DNS = 10.42.42.3` on each client, **or** add temporary DNAT rules in `wg-easy`'s **Admin -> Hooks** (`PostUp` / `PostDown`) so queries sent to the legacy DNS IP are transparently redirected to Pi-hole:
     ```sh
     # PostUp (replace 10.252.1.1 with your legacy client DNS IP):
     iptables -t nat -A PREROUTING -i wg0 -d 10.252.1.1 -p udp --dport 53 -j DNAT --to-destination 10.42.42.3:53
     iptables -t nat -A PREROUTING -i wg0 -d 10.252.1.1 -p tcp --dport 53 -j DNAT --to-destination 10.42.42.3:53

     # PostDown:
     iptables -t nat -D PREROUTING -i wg0 -d 10.252.1.1 -p udp --dport 53 -j DNAT --to-destination 10.42.42.3:53
     iptables -t nat -D PREROUTING -i wg0 -d 10.252.1.1 -p tcp --dport 53 -j DNAT --to-destination 10.42.42.3:53
     ```

### Preserving Legacy Pi-hole Lists

Do **not** copy a Pi-hole v5 `/etc/pihole/setupVars.conf` directly into the v6 container. Instead:

- Export via Pi-hole's Teleporter before stopping the legacy service (or inspect the consistent `/root/vpn-legacy-backup/gravity-*.db` read-only with `sqlite3` to list your `adlist` / `domainlist` entries), and import them cleanly through the Pi-hole v6 Web UI (**Settings -> Teleporter** or **Lists**). Imported lists are preserved: Ansible only ever adds the managed `pihole_adlists` URLs and never removes other lists.

## Step 3: Stop & Disable Legacy Bare-Metal Services (and Take Clean Quiescent Archive)

Free up UDP `443` (or your WireGuard port) and stop conflicting legacy daemons (`wg-quick@wg0`, `wireguard-ui-daemon`, `wgui.path`, `wgui.service`, `pihole-FTL`, `lighttpd`, `nginx`, `cloudflared`, `dnscrypt-proxy`) **before** taking a clean quiescent archive without deleting any data:

```bash
ansible-playbook playbooks/migrate_backup.yml -e legacy_stop_services=true
```

Verify that no legacy process is still listening on your WireGuard UDP port:

```bash
ssh root@<server-ip> 'ss -ulnp | grep :443 || true'
```

## Step 4: Deploy the New Stack

Pass `-e vpn_allow_legacy_host=true` to acknowledge the legacy-host safety gate (you can also set `vpn_allow_legacy_host: true` in `host_vars` for that droplet until you remove legacy files):

```bash
ansible-playbook site.yml -e vpn_allow_legacy_host=true
```

## Step 5: Verify Everything Works

1. Confirm all three containers are running and healthy:
   ```bash
   ssh root@<server-ip> 'docker compose -f /opt/vpn-stack/docker-compose.yml ps'
   ```
2. Open an SSH tunnel and sign in to `wg-easy` (`http://127.0.0.1:51821`) and Pi-hole (`http://127.0.0.1:8080/admin`).
3. Connect a WireGuard client and test:
   - Public egress IP matches your droplet.
   - DNS resolution works and queries appear in Pi-hole's **Query Log** forwarded to `10.42.42.4#53`.
   - From an external machine (not connected to the VPN), verify port `53`, `80`, `8080`, and `51821` are unreachable.
4. Reboot the droplet once to verify reboot persistence (`docker`, `ufw`/`firewalld`, `wg-easy`, `pihole`, and `unbound` all come back cleanly).

## Step 6: Rollback Procedure

If anything goes wrong, you can roll back immediately without data loss—**including restoring your previous firewall configuration** so legacy services (`8443/tcp`, `80/tcp`, `443/udp`, etc.) are reachable again.

### Fast Service & Firewall Rollback (No Snapshot Needed)

1. Stop the new Docker Compose stack (preserves `/opt/vpn-stack/data`):
   ```bash
   ssh root@<server-ip> 'docker compose -f /opt/vpn-stack/docker-compose.yml down'
   ```
2. Restore the previous firewall rules from your backup archive:
   - **Debian / Ubuntu (`ufw`)**:
     ```bash
     # Inspect your pre-migration rules first:
     ssh root@<server-ip> 'cat /root/vpn-legacy-backup/firewall-ufw-*.txt'

     # Restore /etc/ufw from the backup archive (also removes the managed DOCKER-USER block) and reload:
     ssh root@<server-ip> 'tar -xzf /root/vpn-legacy-backup/legacy-vpn-backup-<TIMESTAMP>.tar.gz -C / etc/ufw && ufw reload'
     ```
   - **AlmaLinux / Rocky (`firewalld`)**:
     ```bash
     # Inspect your pre-migration zones first:
     ssh root@<server-ip> 'cat /root/vpn-legacy-backup/firewall-firewalld-*.txt'

     # Disable vpn-docker-user.service, restore /etc/firewalld from backup, and reload:
     ssh root@<server-ip> 'systemctl disable --now vpn-docker-user.service && tar -xzf /root/vpn-legacy-backup/legacy-vpn-backup-<TIMESTAMP>.tar.gz -C / etc/firewalld && firewall-cmd --reload'
     ```
3. Re-enable and start whichever legacy services you previously ran:
   ```bash
   ssh root@<server-ip> 'systemctl enable --now wg-quick@wg0 wireguard-ui-daemon wgui.path pihole-FTL nginx cloudflared'
   ```
   *(Adjust the service list to match what your droplet originally ran, e.g. `lighttpd` or `dnscrypt-proxy`.)*

### Full Snapshot Rollback

Restore the DigitalOcean snapshot you created in Step 0.

## Step 7: Optional Post-Migration Cleanup

Only after running the new stack reliably for several days and confirming your off-host backup is safe, you may manually remove old bare-metal packages (`nginx`, `cloudflared`, `dnscrypt-proxy`, bare-metal `pihole`) and legacy directories (`/opt/wireguard-ui`, `/etc/pihole`, `/etc/wireguard`). This repository intentionally never removes them automatically.
