---
title: VLAN layout
tags: [network, vlan]
---
# VLAN layout

The lab network is split into four VLANs. Every VLAN has its own subnet and its own DHCP range.

## Overview

| VLAN | Name | Subnet | DHCP range |
| --- | --- | --- | --- |
| 10 | Management | 10.10.0.0/24 | 10.10.0.100 to 10.10.0.199 |
| 20 | Servers | 10.20.0.0/24 | static only |
| 30 | IoT | 10.30.0.0/24 | 10.30.0.100 to 10.30.0.250 |
| 40 | Guests | 10.40.0.0/24 | 10.40.0.50 to 10.40.0.250 |

Management holds the switches, the hypervisors and the administrator laptop. Nothing else may reach it.

## Servers

All servers use static addresses and are registered in DNS by hand. A new server gets the next free
address in 10.20.0.0/24 and a reservation note in the inventory page. The hypervisors sit at
10.20.0.11 and 10.20.0.12, the storage host at 10.20.0.20.

## IoT devices

Smart plugs, cameras and the thermostat live in VLAN 30. They are not trusted. The firewall lets them
talk to the update mirror at 10.30.0.5 and to the time server, and to nothing else. They have no route
to the internet. A camera that wants to upload to a cloud service will simply fail, and that is intended.
If a device needs a new permission, the request is written down in the changes page first and the rule
is added to the firewall only after review.

## Guest network

Visitors use VLAN 40. The guest network is isolated from every other VLAN, clients cannot see each
other, and the whole VLAN is rate limited to 20 Mbit per second so that a guest download cannot starve
the video calls of the household. The captive portal password changes on the first day of every
month and is printed on a card in the hallway.

## Inter-VLAN rules in short

Management may reach everything. Servers may reach the IoT update mirror. IoT and Guests may reach
nothing inside the lab. Return traffic is always allowed for connections that were started from the
permitted side.
