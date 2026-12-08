---
title: Obnova súboru zo zálohy
tags: [zaloha, restic, obnova]
---
# Obnova súboru zo zálohy

Zálohy robí restic na vzdialené úložisko. Zoznam snímok vypíše `restic snapshots`.

## Obnovenie jedného súboru

Príkaz `restic restore latest --target /tmp/obnova --include /cesta/k/suboru` obnoví súbor do
dočasného priečinka. Súbor sa najprv skontroluje a až potom sa presunie na pôvodné miesto.

## Heslo

Heslo k úložisku je v správcovi hesiel a vytlačené v trezore.
