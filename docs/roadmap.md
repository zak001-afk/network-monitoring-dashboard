# Roadmap

- [x] **Phase 1: core monitoring.** Ping and TCP checks, dashboard, incidents, email alerts, secure login with roles.
- [ ] **Phase 0: lab.** Build the virtual network to monitor (OPNsense firewall, Linux servers, two separate networks). Plan and IP addresses in [docs/lab.md](lab.md).
- [x] **Phase 2: performance.** Latency, jitter and packet-loss graphs, configurable thresholds, degraded status.
- [ ] **Phase 3: SNMP.** Interface traffic, CPU and memory from routers and servers (SNMPv3).
- [ ] **Phase 4: security features.** Subnet discovery with nmap, rogue device alerts, new open port alerts.
- [ ] **Phase 5: smart detection.** Anomaly detection (moving average and standard deviation), trend warnings.
- [ ] **Phase 6: hardened deployment.** Nginx with HTTPS, firewall rules, PostgreSQL, encrypted backups, audit log, optional two-factor login.
- [ ] **Phase 7: polish.** PDF report, test scenarios, final report and demo script.

Possible extra alert channels: ntfy (push), Discord webhook, SMS, SNMP trap, LED/buzzer.
