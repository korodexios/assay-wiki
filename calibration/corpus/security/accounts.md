---
title: Accounts and keys
tags: [security, ssh]
---
# Accounts and keys

## Passwords

Passwords of service accounts are rotated every 90 days. The rotation date is stored next to each secret in
the password manager, and a monthly reminder lists those that are due. A break-glass account with a long
random password exists for emergencies; its password is kept sealed in the fire safe and every use of it
must be explained in writing.

## SSH

Only ed25519 keys are accepted. Password login is disabled and root login over SSH is disabled. Each
person has a separate key, so access can be removed for one person without touching the others. Keys
of people who left are removed on the same day.

## Two-factor authentication

The password manager, the DNS provider and the storage provider all require a second factor. Recovery
codes for them are stored on paper, not on a computer.
