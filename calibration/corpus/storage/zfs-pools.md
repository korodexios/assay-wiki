---
title: ZFS pools and disk replacement
tags: [storage, zfs]
---
# ZFS pools and disk replacement

The storage host has one main pool called `tank`, built as a mirror of two 4 TB disks. A second, small
pool called `fast` on an SSD holds virtual machine disks.

## Routine care

A scrub of `tank` runs on the first Sunday of every month and takes about six hours. Scrub results are
mailed to the administrator. Snapshots are taken by the backup policy and are described on the backup
page. The pool is kept under 80 percent full because performance of a nearly full pool drops sharply.

## Replacing a failed disk

When the pool reports a degraded state, do not panic: the mirror still serves all data.

1. Identify the failed disk with `zpool status tank` and note its serial number.
2. Take the disk offline with `zpool offline tank <disk>`.
3. Power down the host only if the bays are not hot swappable. In this lab they are not, so the host is
   shut down cleanly.
4. Replace the disk with the spare that is kept in the drawer of the rack, labelled with its purchase date.
5. Start the host and run `zpool replace tank <old> <new>`.
6. Watch the resilver with `zpool status`. A resilver of a 4 TB disk takes about nine hours, during
   which the pool is slower but fully usable.
7. When the pool is healthy again, write the serial of the new disk into the inventory and order a
   new spare.

## Capacity planning

The pool grows by replacing both disks with larger ones, one after the other, and then setting
`autoexpand=on`. Adding a third disk to a mirror does not add capacity; it only adds redundancy.
