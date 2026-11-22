---
title: Incident, log partition full
tags: [incident, logging]
---
# Incident: log partition full

## Summary

On a Saturday in March the log partition of the proxy host reached 100 percent and the proxy stopped
accepting new connections for about forty minutes. The alert for 85 percent had fired two days earlier
but was in the quiet hours queue and was not read.

## Cause

Debug logging had been switched on during a certificate problem and was never switched off. The
logs grew by several gigabytes per day, and the rotation keeps seven days, which was far too much for
the small partition.

## Fix

Debug logging was disabled, old logs were compressed and moved, and the rotation was changed to keep
three days and to compress after one day. The partition was also enlarged from 8 to 16 GB.

## Lessons

- A warning that nobody reads is the same as no warning. Disk warnings now also appear in the weekly report.
- Temporary changes need an expiry. A reminder is created at the same moment as the change.
- The first suspect for a service that suddenly refuses connections is a full disk, so that check is
  now the first line of the troubleshooting page.
