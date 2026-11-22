---
title: Power outage procedure
tags: [power, ups]
---
# Power outage procedure

A 1500 VA UPS carries the rack. With the normal load of about 190 W it gives roughly 18 minutes of
runtime.

## Automatic shutdown

The Network UPS Tools service watches the UPS. When the battery falls below 40 percent the storage host
and the hypervisors are shut down in order: virtual machines first, then the hypervisors, then the
storage host last, because the others mount storage from it. The switches stay on until the UPS is empty.

## After the power returns

Do not start everything at once. Start the storage host first, wait until the pool is online, then
the hypervisors, then check that the virtual machines come up. The router is on a separate small UPS
and usually stays alive through short outages.

## Testing

Once a year the mains cable is pulled on purpose to confirm that the shutdown order works. The test
is announced to the household in advance, and the runtime measured is compared with the previous year
to see whether the battery is wearing out. A runtime below ten minutes means the battery needs to be replaced.
