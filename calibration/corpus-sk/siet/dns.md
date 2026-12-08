---
title: Preklad mien DNS
tags: [dns, siet]
---
# DNS

Vnútorný DNS server odpovedá pre doménu example.org a ostatné otázky posiela ďalej šifrovane.

## Kontrola

Či preklad funguje, overí `dig chat.example.org @10.1.1.1`. Ak odpoveď neprichádza, treba
reštartovať službu resolvera.
