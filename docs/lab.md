# Lab network

A virtual network built in VirtualBox. The monitoring dashboard runs on its own VM and
watches the other machines, so every demo (device down, link degraded) happens on a
realistic network instead of on a single PC.

## Topology

```
                     Internet (through the host PC)
                                |
                          [ firewall ]            OPNsense
                          WAN: NAT (DHCP)
                         /              \
          LAN1 192.168.10.1/24      LAN2 192.168.20.1/24
          network "srv-net"         network "usr-net"
            |      |      |                |
        monitor   srv1   srv2           client1
          .10      .11    .12             .21
```

The two networks are VirtualBox *Internal Networks*. They separate the traffic the same way
VLANs would, and all traffic between them has to pass through the firewall. (Real 802.1Q
VLAN tagging would need a managed switch and is not part of this lab.)

## Machines

| VM | Role | OS | RAM | Network adapter(s) | IP address |
|----|------|----|-----|--------------------|-----------|
| firewall | router and firewall | OPNsense | 1 GB | 1: NAT (WAN), 2: `srv-net`, 3: `usr-net` | WAN: DHCP, 192.168.10.1, 192.168.20.1 |
| monitor | runs this dashboard | Ubuntu Server 24.04 | 2 GB | `srv-net` | 192.168.10.10 |
| srv1 | web server (nginx) | Ubuntu Server 24.04 | 1 GB | `srv-net` | 192.168.10.11 |
| srv2 | SSH and DNS server | Ubuntu Server 24.04 | 1 GB | `srv-net` | 192.168.10.12 |
| client1 | user PC | Ubuntu Server 24.04 | 1 GB | `usr-net` | 192.168.20.21 |

- Gateway for `srv-net` machines: 192.168.10.1. Gateway for `usr-net`: 192.168.20.1.
- DNS server for all machines: the firewall (192.168.10.1 / 192.168.20.1) at first.
- Machines get fixed addresses (netplan), not DHCP, so the monitor always finds them.
- The firewall gives the lab machines internet access through its WAN NAT.

## Firewall rules (target)

| From | To | Allowed |
|------|----|---------|
| `usr-net` | srv1 | HTTP (80), HTTPS (443) |
| `usr-net` | srv2 | DNS (53) |
| `usr-net` | monitor | HTTPS only (the dashboard) |
| `usr-net` | anything else on `srv-net` | blocked |
| `srv-net` | `usr-net` | blocked (except replies to allowed traffic) |
| monitor | all lab machines | ICMP, SNMP (161), TCP checks |
| everything | internet | allowed through NAT |

## Build checklist

- [ ] `ubuntu-base` VM installed (1 GB RAM, 1 CPU, 12 GB disk, OpenSSH server), then shut down
- [ ] Clone `ubuntu-base` four times: `monitor`, `srv1`, `srv2`, `client1` (full clones, new MAC addresses)
- [ ] Create the `firewall` VM from the OPNsense image with three adapters
- [ ] Assign interfaces and addresses on the firewall
- [ ] Set fixed IPs on each Ubuntu VM
- [ ] Check connectivity (see below)
- [ ] Install nginx on srv1, SSH and a DNS service on srv2
- [ ] Move the dashboard to the `monitor` VM
- [ ] Add every lab machine to the dashboard
- [ ] Write the firewall rules above and test them
- [ ] Screenshots and network diagram for the report

## Connectivity tests

| Test | Expected |
|------|----------|
| monitor pings 192.168.10.1, .11, .12 | replies |
| monitor pings 192.168.20.1 | replies (the firewall) |
| client1 pings 192.168.20.1 | replies |
| client1 pings 192.168.10.11 | replies once routing is on, then follows the rules above |
| any VM pings 8.8.8.8 | replies (through the firewall) |
| any VM resolves `example.com` | works |

## Demo scenarios this lab allows

1. **Device down:** shut srv1 down, the dashboard turns red and an alert arrives.
2. **Degraded link:** on srv1, `sudo tc qdisc add dev <interface> root netem delay 200ms loss 30%`.
   The device turns yellow and the graphs show latency and loss rising. Remove it with
   `sudo tc qdisc del dev <interface> root`.
3. **Service down:** stop nginx on srv1, a TCP port 80 check fails while ping still works.
4. **Firewall rule:** block a service on the firewall and show that the check fails.

(Add your own screenshots, the final network diagram and the real addresses you used.)
