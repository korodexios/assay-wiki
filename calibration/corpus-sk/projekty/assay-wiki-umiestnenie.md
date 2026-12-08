---
title: Kde je projekt assay-wiki a ako ho aktualizovať
tags: [assay-wiki, korodexios, aktualizacia]
---
# Kde je projekt assay-wiki

Ostrá inštancia beží na serveri v kontajneri. Repozitár je naklonovaný v domovskom priečinku
používateľa v adresári `~/assay-wiki`, kópia na pokusy je v `~/assay-wiki-lab`.

## Aktualizácia jadra

Jadro korodexios-core je pripnuté na presnú verziu v súbore `pyproject.toml`. Pri prechode na novšie
jadro treba zmeniť pin, spustiť `uv lock` a `uv sync`, potom prejsť všetky testy. Až keď testy
prejdú, reštartuje sa služba. Jadro sa sťahuje vždy z GitHubu, nikdy z vývojového kontajnera.

## Služba

Démon sa spúšťa ako používateľská služba systemd. Stav ukáže `systemctl --user status assay-wiki`.
