---
title: Proxmox hostiteľ
tags: [proxmox, virtualizacia, lxc]
---
# Proxmox hostiteľ

Všetky kontajnery LXC a virtuálne stroje bežia na jednom hostiteľovi Proxmox. Nastavenia kontajnerov
a disky sa menia len s dovolením správcu.

## Pridanie disku

Nový disk sa najprv pridá do úložiska ZFS a až potom sa pripojí ku kontajneru cez `pct set`.
Pred zmenou sa vždy urobí snímka.

## Zálohy kontajnerov

Kontajnery sa zálohujú každú noc o tretej hodine na sieťové úložisko.
