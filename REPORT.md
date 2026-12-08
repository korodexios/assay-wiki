# Správa: kópia assay-wiki (vetva lab/vylepsenia)

Práca od 2026-12-08 22:00 na `~/assay-wiki-lab`. Len lokálne commity, nič neodoslané.
Všetky skúšky v dočasných vaultoch (`~/lab-scratch/…`, `/tmp`), ostrá wiki nedotknutá.

## 1. Východiskový stav

| čo | výsledok |
| --- | --- |
| testy (pytest) | 914 testov, všetky prešli (časť preskočená podľa OS), 147 s na 2 jadrách |
| pokrytie | 89 % (20 194 príkazov, 2 312 nepokrytých); najslabšie `contract/__init__` 46 %, `cli.py` 65 %, `gui` 76 % |
| ruff | čisté |
| mypy --strict | čisté (211 súborov), 7 s |
| kontrakty | 64/64 súhlasí |

Časy na dočasnom vaulte so **4 028 poznámkami** (16 MB), jadro korodexios-core 0.9.24, bez modelov:

| príkaz (CLI, nový proces) | čas |
| --- | --- |
| `kdx version` (len štart) | 0,56 s |
| `kb find` prvý raz (stavia index) | 4,6 s |
| `kb find` znova | 2,7 s |
| `kb context` | 3,0 s |
| `doctor` | 1,9 s |

V jednom procese (tak beží v démone, teda pre agentov cez MCP): `find` ≈ 0,50 s, `context` ≈ 0,85 s na otázku.

Kde ide čas (profil):
- Každé spustenie `kdx …` volá `diagnostics()` všetkých modulov (chassis ich zbiera pri štarte, nie
  len pre `doctor`). Moduly `projections` a `trust` pritom prejdú všetky poznámky: ≈ 1,4 s z každého
  CLI volania. Toto je dané jadrom (pozri „Jadro“ nižšie).
- `trust.tiers_of` prejde celú vrstvu wiki (`rglob` + `relative_to`) len kvôli úrovni dôvery
  niekoľkých výsledkov, dvakrát na jedno hľadanie: ≈ 60 % času `find` v démone.
- `_readable` prechádza celú vrstvu pri každom hľadaní (≈ 0,25 s pri 4 000 poznámkach).

Hľadanie (nový nástroj `tools/search_eval.py`, lexikálne, 2 000 šumových poznámok):

| sada | otázok | hit@1 | hit@5 | MRR | nič nenašlo |
| --- | --- | --- | --- | --- | --- |
| en (anglické otázky, anglický korpus) | 36 | 0,47 | 0,64 | 0,539 | 11 % |
| sk-native (slovenské otázky, slovenský korpus, nové) | 42 | 0,79 | 0,79 | 0,790 | 17 % |
| sk (slovenské otázky na anglický korpus) | 36 | 0,00 | 0,00 | 0,000 | 69 % |

Sada `sk` je medzijazyková: lexikálne hľadanie ju z princípu nevyrieši (na to sú vektory); slúži
len na kontrolu, že sa nič nezhorší.
