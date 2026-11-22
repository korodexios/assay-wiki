---
title: Update schedule
tags: [maintenance, apt]
---
# Update schedule

Security updates are installed automatically every night by unattended upgrades. Other updates are
installed by hand during the maintenance window on the second Tuesday of the month in the evening.

Kernel updates need a reboot. Reboots of the servers happen on Sundays at 03:00, one host at a time, so
that the services that exist twice keep running. Before an upgrade of a virtual machine a snapshot is
taken; if the upgrade breaks something, the machine is rolled back to the snapshot and the problem is
investigated on a copy, not on the production machine.

After the window the administrator checks that all alerts are green and writes a short entry into the
change log: what was updated, how long it took and whether anything surprising happened.
