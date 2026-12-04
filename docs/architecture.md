# Architecture (phase 2)

## Components

| Component | File | Role |
|-----------|------|------|
| Collector | `nmd/collector.py` | Loops forever: checks all enabled devices in parallel, records results, detects state changes, sends alerts, deletes old data |
| Checks | `nmd/checks.py` | ICMP ping in bursts of 4 (via system `ping`), measuring latency, loss and jitter; TCP connect |
| Alerts | `nmd/alerts.py` | Builds and sends alert emails (SMTP with TLS) |
| API | `nmd/api.py` | REST API and static file server |
| Security | `nmd/security.py` | scrypt hashing, signed tokens, login lockout |
| Storage | `nmd/db.py` | SQLite schema and queries |
| Dashboard | `dashboard/` | Browser UI, refreshes every 5 seconds; `charts.js` draws the SVG graphs |

## State machine for one device

```
            first success                 N failures in a row
 unknown ----------------> up  ------------------------------> down
    |                       ^                                    |
    |   N failures in a row |            first success           |
    +-----------------------|------------------------------------+
                            +--------------- (recovery alert, incident closed)
```

`N` is `NMD_FAIL_THRESHOLD` (default 3). Alerts are sent only on the transitions
to `down` and back to `up`, never on every failed check.

## Degraded state (performance)

While a device is `up`, a second, independent flag tracks its performance:

```
 normal --- M bad checks in a row ---> degraded --- first good check ---> normal
 (alert: DEGRADED)                                  (alert: NORMAL)
```

A check is *bad* when it succeeded but average latency is above the latency limit or packet
loss is above the loss limit. `M` is `NMD_DEGRADED_THRESHOLD` (default 3). Limits can be set
per device. Going down clears the degraded flag. The API shows an up device with the flag set
as status `degraded`.

**Jitter** is the mean absolute difference between consecutive ping latencies in a burst.

## Database upgrades

`init_db` adds any missing columns with `ALTER TABLE` every time the program starts, so a
database created by an earlier version is upgraded in place without losing data.

## Data model

- `users`: username, password hash, role (`admin` or `viewer`)
- `devices`: name, host, check type (`ping` or `tcp`), port, current status, counters, degraded flag, optional per-device limits, last loss and jitter
- `checks`: one row per check (time, ok, latency, loss, jitter, error), pruned after `NMD_RETENTION_DAYS`
- `incidents`: start and end time of each outage

## API

| Method and path | Role | Purpose |
|-----------------|------|---------|
| `POST /api/login` | public | returns a token |
| `GET /api/me` | any | current user |
| `GET /api/summary` | any | counts of up / degraded / down / pending |
| `GET /api/devices` | any | devices with status and 24 h uptime |
| `POST /api/devices` | admin | add a device |
| `DELETE /api/devices/{id}` | admin | delete a device and its history |
| `GET /api/devices/{id}/history` | any | recent checks |
| `GET /api/devices/{id}/metrics?range=1h\|24h\|7d` | any | averages per time bucket (1, 5 or 30 minutes) for the graphs |
| `PUT /api/devices/{id}/thresholds` | admin | set or clear per-device warning limits |
| `GET /api/incidents` | any | recent outages |

## Threat notes (for the report)

| Risk | Protection |
|------|-----------|
| Stolen database | passwords are salted scrypt hashes |
| Password guessing | lockout after 5 failures, no user enumeration (same message, same timing) |
| Command injection through a host name | strict validation, command run without a shell |
| SQL injection | parameterised queries only |
| Script injection in device names | validated input, `textContent` in the browser, CSP |
| Stolen or stale token | short expiry, user re-checked on each request |
| Eavesdropping | **not yet protected**: HTTPS is planned for phase 6 |

Add your lab network diagram and IP plan to this folder.
