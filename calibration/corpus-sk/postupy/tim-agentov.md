---
title: Spustenie tímu agentov
tags: [agenti, lokalne, tim]
---
# Tím agentov

Tím tvorí Claude ako dozor a lokálne modely ako pracovníci. Spúšťa sa skriptom
`~/tim/spusti.sh`.

## Rozdelenie práce

Dozor rozdelí úlohu na menšie časti a pridelí ich pracovníkom. Kontrolór potom nezávisle overí
výsledok. Lokálny model vyberá Claude, zapína ho používateľ.
