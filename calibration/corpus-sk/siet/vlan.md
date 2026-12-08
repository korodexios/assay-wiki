---
title: Siete VLAN doma
tags: [siet, vlan, firewall]
---
# Siete VLAN

Domáca sieť je rozdelená na štyri VLAN: správa, servery, hostia a zariadenia IoT.

## Rozsahy adries

Správa používa 10.1.1.0/24, servery 10.1.2.0/24, laboratórium 10.1.7.0/24. Hostia dostávajú
adresy z DHCP v rozsahu 192.168.50.100 až 200.

## Pravidlá

Zariadenia IoT nemajú prístup na internet okrem aktualizácií výrobcu.
