# TODO / Roadmap

- [ ] **Optional TLS reverse proxy role**: Add an opt-in Caddy role for operators who want HTTPS access to `wg-easy` and Pi-hole on a private domain (with `wg_easy_insecure: false` and `TRUSTED_PROXIES`).
- [ ] **Automated Molecule testing**: Add Molecule scenarios (Docker/Vagrant/cloud) to integration-test Ubuntu 24.04/26.04, Debian 12/13, and AlmaLinux/Rocky 9/10 end-to-end.
- [ ] **Pi-hole v6 Teleporter backup/restore playbook**: Automate exporting/importing Pi-hole v6 Teleporter archives over the authenticated v6 REST API.
- [ ] **Pi-hole v6 declarative allowlists/denylists**: Extend the additive REST-API approach used for `pihole_adlists` to managed allow/deny domains.
- [ ] **Optional Prometheus metrics**: Expose `wg-easy` v15 Prometheus metrics over loopback or VPN when enabled.
- [ ] **Automated host security updates**: Optional role to configure `unattended-upgrades` (Debian/Ubuntu) or `dnf-automatic` (AlmaLinux/Rocky) for security patches.
