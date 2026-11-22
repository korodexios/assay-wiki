---
title: Moving a container to another host
tags: [virtualization, proxmox]
---
# Moving a container to another host

A container is moved between hypervisors with a backup and a restore, because the two hosts do not share
storage.

1. Stop the container so that its files are consistent.
2. Create a backup archive with vzdump in stop mode onto the shared network folder.
3. On the target host restore the archive with the same identifier, or a new one if the old one is used.
4. Start the container and check that its network address was kept, then check the service inside.
5. Only when everything works remove the old container, and update the inventory page.

The downtime is about three minutes for a small container and grows with its disk size. For a service
that must not stop, a second instance is created first and the proxy is switched over afterwards.
