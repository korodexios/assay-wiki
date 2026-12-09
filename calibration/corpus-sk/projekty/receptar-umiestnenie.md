---
title: Kde je projekt receptár
tags: [receptar, umiestnenie, aktualizacia]
---
# Kde je projekt receptár

Ostrá inštancia receptára beží na serveri v kontajneri. Repozitár je naklonovaný v domovskom priečinku
používateľa v adresári `~/receptar`, kópia na pokusy je v `~/receptar-skusky`.

## Aktualizácia jadra

Jadro kuchar-core je pripnuté na presnú verziu v súbore `pyproject.toml`. Pri prechode na novšie
jadro treba zmeniť pin, spustiť `uv lock` a `uv sync`, potom prejsť všetky testy. Až keď testy
prejdú, reštartuje sa služba. Jadro sa sťahuje vždy z GitHubu, nikdy z vývojového kontajnera.

## Služba

Démon sa spúšťa ako používateľská služba systemd. Stav ukáže `systemctl --user status receptar`.
