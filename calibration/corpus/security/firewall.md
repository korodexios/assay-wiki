---
title: Firewall
tags: [security, nftables]
---
# Firewall

The host firewall uses nftables with a default policy of drop for incoming traffic. Only the ports that
a host really serves are opened, and the list is written next to the service in its own page.

Repeated failed SSH logins are handled by fail2ban: five failures within ten minutes cause a ban of one
hour. The ban list is not persistent, so a restart clears it. The management VLAN is never banned.

Outgoing traffic from servers is allowed, but IoT devices may only reach the update mirror and the
time server. Changes to the rule set are made in a file under version control and loaded with a
check first; a rule set that fails the syntax check is never activated.
