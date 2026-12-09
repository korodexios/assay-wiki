---
title: GPU server
tags: [gpu, server, teploty]
---
# GPU server

GPU server je hlavný stroj na renderovanie videa s dvoma grafickými kartami. Beží na ňom aj model na
prepis reči do textu.

## Výpadok v marci

Dvanásteho marca server spadol pri dlhom záťažovom teste renderovania. Príčinou bol upchatý prachový filter, ktorý
zastavil chladenie. Odvtedy sa dlhá záťaž spúšťa len so zapnutým sledovaním teplôt a test trvá
najviac pätnásť minút.

## Teploty

Grafické karty nesmú dlhodobo prekročiť 83 stupňov. Teplotu ukáže príkaz `nvidia-smi`.
