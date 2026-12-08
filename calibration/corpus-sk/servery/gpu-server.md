---
title: AI server GPU server
tags: [server, gpu, inferencia]
---
# AI server GPU server

GPU server je hlavný server na inferenciu s dvoma grafickými kartami. Beží na ňom llama server a
vkladací model pre vyhľadávanie.

## Výpadok v decembri

Piateho decembra server spadol pri dlhom záťažovom teste. Príčinou bolo prehriatie napájacieho
zdroja. Odvtedy sa záťaž spúšťa len na výslovný pokyn a test trvá najviac desať minút.

## Teploty

Grafické karty nesmú dlhodobo prekročiť 83 stupňov. Teplotu ukáže príkaz `nvidia-smi`.
