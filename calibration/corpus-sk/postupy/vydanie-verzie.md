---
title: Vydanie novej verzie
tags: [vydanie, verzia, github]
---
# Vydanie novej verzie

Pri oprave chyby sa zvyšuje posledná číslica verzie, napríklad z 2.4.0 na 2.4.1. Nová funkcia
zvyšuje prostrednú číslicu a zmena, ktorá rozbije staré použitie, prvú.

## Kroky

1. Prejdú všetky testy.
2. Zlúčenie vetvy do hlavnej.
3. Značka (tag) a odoslanie na GitHub.
4. Vytvorenie vydania s poznámkami.

Token na vydania je uložený v `~/.config/vydania/token`.
