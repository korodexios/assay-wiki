---
title: Vydanie novej verzie
tags: [release, verzie, git]
---
# Vydanie novej verzie

Číslo verzie sa predvolene zvyšuje len v poslednej číslici, napríklad z 0.11.0 na 0.11.1. Aj oprava,
ktorá rozbije staré použitie, je malá zmena. Prostredná číslica sa mení len pri naozaj veľkej úprave.

## Kroky

1. Prejdú všetky testy.
2. Zlúčenie vetvy do hlavnej.
3. Značka (tag) a odoslanie na GitHub.
4. Vytvorenie vydania s poznámkami.

Token na vydania je uložený v `~/.config/release/token`.
