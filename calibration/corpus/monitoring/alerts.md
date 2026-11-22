---
title: Alert thresholds
tags: [monitoring, prometheus]
---
# Alert thresholds

Prometheus evaluates the alert rules every minute and Alertmanager delivers messages to the Matrix
room named operations.

- Disk usage above 85 percent raises a warning; above 95 percent it is critical and also pages by phone.
- Memory pressure sustained for ten minutes raises a warning.
- A host that does not answer ping for three minutes raises a critical alert.
- A failed systemd unit raises a warning after five minutes, so that a restart loop does not spam the room.
- A missing backup heartbeat (no signal for 26 hours) is critical.

Alerts are grouped by host so that a dead hypervisor produces one message and not forty. Quiet hours
between 23:00 and 07:00 silence warnings but never critical alerts.
