---
title: DNS resolver
tags: [network, dns]
---
# DNS resolver

Name resolution is handled by Unbound on 10.20.0.2. Clients in every VLAN are told to use that address.

Unbound forwards all queries that it cannot answer itself to Quad9 over TLS on port 853, so queries
leaving the house are encrypted. The internal zone is `lab.example`; names in it are answered locally and
never leave the network (split horizon).

A blocklist of advertising and tracking domains is refreshed every Sunday at 04:00 by a small timer
unit. If the refresh fails the old list stays in use and an alert is raised after two failed attempts.

To test the resolver run `dig @10.20.0.2 nas.lab.example`; an answer with status NOERROR means that the
service works. The cache holds up to 256 MB and is flushed by restarting the service.
