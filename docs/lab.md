# Lab network

A small virtual network built in VirtualBox. The monitoring dashboard runs on the Windows
host and watches four Ubuntu Server virtual machines, so every demo (device down, service
down, degraded link) happens on real machines instead of on a single PC.

This is the **simplified** version of the lab: one flat host-only network, no firewall VM.
The original two-network OPNsense plan is described at the end as an optional extension.

## Topology

```
              Windows host
        dashboard + collector
          192.168.56.1/24
                 |
        host-only network 192.168.56.0/24
        (VirtualBox Host-Only Ethernet Adapter)
          /       |       |       \
     monitor     srv1    srv2   client1
      .101       .102    .103    .104
```

- All five machines (Windows + four VMs) are on the same VirtualBox **Host-Only** network.
- Windows reaches the VMs directly; the dashboard monitors them over this network.
- Addresses are handed out by VirtualBox's built-in DHCP server on the host-only adapter
  (range `192.168.56.101` to `192.168.56.254`).
- Each VM also has a second VirtualBox *Internal Network* adapter (`lab-net`), left over
  from the original firewall plan. It is not configured and not used in this version.

## Machines

| VM | Role | OS | RAM | Network adapter(s) | Address |
|----|------|----|-----|--------------------|---------|
| Windows host | dashboard + collector | Windows | - | host-only `192.168.56.1` | `192.168.56.1` |
| monitor | monitored Ubuntu server | Ubuntu Server 26.04.1 LTS | 2 GB | 1: `lab-net` (unused), 2: host-only | `192.168.56.101` |
| srv1 | SSH server (nginx later) | Ubuntu Server 26.04.1 LTS | 1 GB | 1: `lab-net` (unused), 2: host-only | `192.168.56.102` |
| srv2 | SSH server | Ubuntu Server 26.04.1 LTS | 1 GB | 1: `lab-net` (unused), 2: host-only | `192.168.56.103` |
| client1 | user PC | Ubuntu Server 26.04.1 LTS | 1 GB | 1: `lab-net` (unused), 2: host-only | `192.168.56.104` |

- The host-only interface inside the VMs is `enp0s8`; the unused internal interface is `enp0s3`.
- The addresses are DHCP leases, not fixed. They normally stay the same while the host is
  running; check with `ip -br a` after a reboot.
- No gateway or DNS is needed: the dashboard only talks to the VMs on the local network.

## Dashboard

Runs on the Windows host from the project folder:

```powershell
# terminal 1
.venv\Scripts\python.exe -m nmd.collector

# terminal 2
.venv\Scripts\python.exe -m uvicorn nmd.api:create_app --factory --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000>.

Devices configured in the dashboard:

| Device | Check | Target |
|--------|-------|--------|
| monitor | ping | `192.168.56.101` |
| srv1 | ping | `192.168.56.102` |
| srv2 | ping | `192.168.56.103` |
| client1 | ping | `192.168.56.104` |
| srv1 SSH | TCP 22 | `192.168.56.102` |
| srv2 SSH | TCP 22 | `192.168.56.103` |

The collector checks every 15 seconds and marks a device DOWN after 3 failed checks
(`NMD_CHECK_INTERVAL` and `NMD_FAIL_THRESHOLD` in `.env`).

## Build checklist

- [x] Install `ubuntu-base` (Ubuntu Server 26.04.1 LTS, OpenSSH server), then shut it down
- [x] Clone it four times: `monitor`, `srv1`, `srv2`, `client1` (full clones, new MAC addresses)
- [x] Add a host-only adapter to each VM and connect it to the VirtualBox host-only network
- [x] Start the VMs and confirm each one gets a `192.168.56.x` address
- [x] Ping all four VMs from Windows
- [x] Start the collector and the API on Windows
- [x] Add the four ping checks and the two SSH checks
- [x] Test a device going down and coming back
- [ ] Install nginx on srv1 and add a TCP 80 check (optional)
- [ ] Take screenshots and draw the final diagram for the report
- [ ] (Optional, later) rebuild the OPNsense firewall version

## Tests performed

| Test | Result |
|------|--------|
| Windows pings `192.168.56.101` to `.104` | all reply |
| Dashboard shows the four VMs | all UP |
| `srv1 SSH` and `srv2 SSH` TCP 22 checks | both UP |
| `sudo ip link set enp0s8 down` on srv2 | srv2 and srv2 SSH turn DOWN after 3 checks (~45 s) |
| `sudo ip link set enp0s8 up` on srv2 | both return to UP and the incident is recorded |

## Demo scenarios

1. **Device down.** On a VM: `sudo ip link set enp0s8 down`. After about 45 seconds the
   device turns red. Bring it back with `sudo ip link set enp0s8 up`; it turns green again
   and the incident history shows the outage.
2. **Service down.** On srv1: `sudo systemctl stop ssh`. The `srv1 SSH` TCP check fails
   while `srv1` ping stays green. Start it again with `sudo systemctl start ssh`.
3. **Degraded link.** On a VM:
   `sudo tc qdisc add dev enp0s8 root netem delay 200ms loss 30%`.
   The device turns yellow (DEGRADED) and the graphs show latency and packet loss rising.
   Remove it with `sudo tc qdisc del dev enp0s8 root`.
4. **Firewall rules.** Not part of this simplified version. See the optional plan below.

## Optional: the original firewall plan

The first plan used an OPNsense VM as a router/firewall between two internal networks
(`srv-net 192.168.10.0/24` and `usr-net 192.168.20.0/24`), with the dashboard on the
`monitor` VM. It was dropped to keep the lab small and reliable, but it can be rebuilt
later: OPNsense 26.7 DVD, four adapters (NAT WAN, `srv-net`, `usr-net`, host-only
management), and firewall rules between the two networks. The OPNsense ISO is still in
`C:\Users\zakar\Downloads` if you want to try it.
