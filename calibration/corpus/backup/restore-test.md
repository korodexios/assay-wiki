---
title: Restore test
tags: [backup, restore]
---
# Restore test

A backup that was never restored is only a hope. Every quarter one person restores a random sample.

1. Pick three folders at random with the helper script; it never picks the same one twice in a row.
2. Restore them with restic into a scratch directory on the fast pool.
3. Compare checksums with the live data. Files that changed since the snapshot are expected to differ.
4. Record the date, the duration and the result on the restore log page.

A full restore of the photo archive was measured in January and took 5 hours on a gigabit connection.
The result of every test, including a failed one, is written down, because a failure is useful data.
