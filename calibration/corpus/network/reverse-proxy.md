---
title: Reverse proxy and certificates
tags: [network, caddy, tls]
---
# Reverse proxy and certificates

All web services are published through one Caddy instance on the server VLAN. Nothing else listens on
port 443. Each service has a hostname below `lab.example` and Caddy forwards the request to the right
backend over the internal network.

## Certificates

Certificates are issued by Let's Encrypt using the DNS challenge, because the proxy is not reachable
from the internet. The DNS provider token lives in an environment file that only root can read. Caddy
renews a certificate when fewer than 30 days of validity remain, and it retries every few hours if the
provider is unreachable. A weekly check script prints the expiry date of every certificate and sends a
warning to the operations room when one has less than 14 days left.

## Security headers

The proxy sets HSTS with a one year lifetime, disables framing, and forbids content type sniffing.
Services that need a looser policy, such as the photo gallery, override the headers in their own block
and the reason is noted in the file as a comment.

## Adding a new service

1. Create a DNS entry for the hostname in the internal zone.
2. Add a block to the proxy configuration with the hostname and the backend address.
3. Reload the proxy with `caddy reload`; it validates the file first and refuses a broken one.
4. Add the service to the monitoring page so that it is probed from now on.

## Troubleshooting

If a browser shows a certificate warning, check the clock of the proxy first, then the expiry date, then
the log of the renewal job. A wrong system clock is the cause more often than a real problem with the
certificate. If renewal keeps failing the DNS token has most likely expired and must be replaced.
