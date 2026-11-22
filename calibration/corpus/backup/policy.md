---
title: Backup policy
tags: [backup, restic, zfs]
---
# Backup policy

The lab follows the 3-2-1 rule: three copies of the data, on two kinds of media, one of them off site.

## Local snapshots

ZFS snapshots of `tank` are taken every day at 01:00. Daily snapshots are kept for 14 days, weekly
snapshots for 8 weeks and monthly snapshots for a year. Snapshots protect against deleted files and
against mistakes, but not against the loss of the host, so they are only the first copy.

## Off-site copy

Every night at 02:30 restic uploads new data to a rented storage box in another country. The repository
is encrypted on the client before upload, so the provider sees only random bytes. Old restic snapshots
are pruned on Saturdays, keeping the last 7 daily and 4 weekly ones.

## Keys and passwords

The restic repository password exists in exactly two places: in the password manager and on a printed
sheet in the fire safe. If both are lost the off-site backup cannot be read by anyone, including the
administrator, so the sheet is checked once a year.

## What is not backed up

Downloaded installation images, caches and the transcoding folder are excluded. They can be fetched or
rebuilt. The exclusion list is kept in the repository of the backup scripts so that a change is visible.

## Monitoring

The backup job writes a heartbeat to the monitoring system when it finishes. If no heartbeat arrives
within 26 hours, an alert is sent. A silent failure is the worst failure of a backup system, so this
check is never disabled, not even during maintenance.
