# Správa: kópia assay-wiki (1. kolo: lab/vylepsenia a lab/hladanie, 2. kolo: lab/kolo2)

Práca 2026-12-08 22:00–23:20 na `~/assay-wiki-lab`. Len lokálne commity, nič neodoslané.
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

## Čo je hotové (vetva `lab/vylepsenia`, len lokálne commity)

Po každom kroku prešli všetky testy (914 → 921, žiadny test nebol oslabený), ruff a mypy --strict
sú čisté, kontrakty 64/64 bez zmeny. Žiadny kontrakt som nemenil, takže otvorené review prípady
ostávajú platné.

| commit | čo | ako overené |
| --- | --- | --- |
| `991549d` | nástroj `tools/search_eval.py` + slovenský korpus a otázky (`calibration/corpus-sk`, `golden/sk-native.json`) | východiskové čísla vyššie |
| `ddb7179` | **bezpečnosť – oprava**: agent si vedel cez úpravu poznámky nastaviť dôveru | test zlyhal (`'silver' == 'bronze'`), po oprave prechádza |
| `29b59b9`, `63014f2` | rýchlejšie `trust.tiers_of` (priame vyhľadanie namiesto prechodu celej vrstvy) | test ekvivalencie so symlinkmi a skrytými priečinkami |
| `9967aac` | sada otázok, na ktoré wiki odpoveď nemá (meria šum) | – |
| `4e5869a` | `projections`: odtlačok stavu sa počíta raz na volanie (predtým 5×) | test „status číta vault raz“ zlyhal predtým (5 volaní), teraz 1 |
| `0d4c3dc` | `trust.note_entries` cez `os.walk` | test proti pôvodnej rglob verzii vrátane poradia |
| `2883a4a` | `retrieval._readable` s reťazcami namiesto Path | test proti pôvodnej verzii vrátane poradia |
| `2701e27` | lint berie „prázdna poznámka“ z cache, nečíta poznámky druhýkrát | test s BOM a medzerami, aj zmena späť |
| `e1d6d1a` | README: počet testov (bol 912, v skutočnosti 914) | `make stats` |

### Bezpečnostný nález (opravený)

`carry_block` pri prepise poznámky zachová existujúci trust blok, ale keď poznámka blok ešte nemala,
zapísal text tak, ako prišiel. Agent mohol poslať návrh (`propose --payload`) s `revise_note` na
poznámku, ktorú napísal človek, a do tela dať vlastný blok `assay: tier: silver, origin: human`
s platným `bound_hash`. Keď človek schválil obsah, poznámka sa tvárila ako `silver` bez toho, aby
ju trust vrstva udelila. Teraz sa blok od pisateľa vždy odstráni; blok zapisuje len trust vrstva.
`create_note` bol chránený len náhodou (pred telo bez nadpisu sa pridá `# titulok`).

### Čo som v bezpečnosti preveril a je v poriadku

- Role: vypísal som všetky príkazy dostupné pre `viewer`/`contributor` (podľa logiky jadra
  „najsilnejšia rola v reťazci“). Agent má len `kb` čítanie, `kb note/submit/retire/promote`,
  `assign issue/current/show/list`, `propose`, `proposals show/list/proposer`. Žiadne
  `decide`, `apply`, `trust`, `proposals robot`, `kb embed/models`.
- HTTP: GET cesty sú `viewer`, POST `contributor`; `agent` sa pri pomenovanom tokene viaže na
  používateľa (iné meno → odmietnuté).
- `propose PATH` cez rpc/MCP: agent nesmie dať démonu čítať súbor z disku (len `--payload`).
- Cesty: `kb read/related` hľadajú len v zozname čitateľných poznámok; `retire/promote` kontrolujú
  vlastný zápisník, hĺbku a symlinky; id prípadov idú cez `id_path`; bundle `safe_member`
  odmieta `..`, absolútne cesty, skryté časti a dvojbodky; fetch beží bez shellu.

### Čísla pred a po (vault so 4 028 poznámkami, 2 jadrá)

| meranie | pred | po |
| --- | --- | --- |
| `kb find` v démone (MCP) | 0,50–0,67 s | 0,12–0,16 s |
| `kb context` v démone | 0,82–0,86 s | 0,20–0,23 s |
| CLI `kb find` (medián z 5) | 2,48 s (prvé meranie 2,7 s) | 1,67 s |
| CLI `kb context` | 2,65 s (3,0 s) | 1,72 s |
| `doctor` | 1,83 s (1,9 s) | 1,07 s |
| `search_eval` ms na otázku (2 000 šumových poznámok) | 244 ms | 69 ms |
| testy | 914 | 921 |

Zvyšok času CLI: štart Pythonu a jadra (~0,55 s) a načítanie uloženého indexu v novom procese
(~1 s). V démone to odpadá.

## Hľadanie – na samostatnej vetve `lab/hladanie` (rozhoduješ ty)

Jeden commit nad `lab/vylepsenia` (930 testov prechádza). Čo mení:
- slová otázky („ako“, „kde“, „how“, „what“ … pevný zoznam sk+en) sa nezapočítajú, ak otázka má aj iné slová,
- slovo, ktoré vo wiki nie je, váži pri prahu pokrytia len polovicu (predtým vážilo najviac a
  zablokovalo celú otázku – to bola hlavná príčina „nič nenašlo“),
- otázka bez jediného známeho obsahového slova nevráti nič,
- kmeň má 5 písmen pre slová dlhšie ako 5 (skloňovanie: „balíkov“ ↔ „balíky“, „verziu“ ↔ „verzie“),
- spec 0037 a README to popisujú; test `test_index_cache` som upravil len v obsahu poznámky
  (nové znenie nesmie obsahovať hľadané slovo, inak by test overoval niečo iné), sila testu ostala.

Výsledky (`tools/search_eval.py`, 2 000 šumových poznámok):

| sada | hit@1 | hit@5 | MRR | prázdne |
| --- | --- | --- | --- | --- |
| en | 0,47 → 0,61 | 0,64 → 0,78 | 0,539 → 0,675 | 11 % → 3 % |
| sk-native | 0,79 → 0,90 | 0,79 → 1,00 | 0,790 → 0,944 | 17 % → 0 % |
| none (otázky bez odpovede, chceme prázdne) | | | | 92 % → 100 % |
| sk (medzijazykové) | 0 → 0 | 0 → 0,03 | 0 → 0,009 | |

Na vaulte bez umelého šumu (len 28 skutočných poznámok): en MRR 0,847 → 0,965, sk-native 0,905 → 1,000.
Vyskúšané aj s iným seedom a 500/4 000 poznámkami: žiadna sada sa nezhoršila. Čas hľadania +5 ms.

**Prečo nie je na hlavnej vetve:** zadanie hovorí „bez zhoršenia iných otázok“. Pri šumových
poznámkach (náhodná zmes slov z korpusu, kde aj „scrub“ je v desiatkach poznámok) niekoľko
jednotlivých otázok kleslo, napr. „When does the monthly scrub run?“ 4 → mimo top 10,
„How fast may guests download?“ 5 → mimo, „Smiem meniť nastavenia kontajnera…“ 1 → 3. Na vaulte
bez šumu kleslá jediná (1 → 3) a na úplne malom žiadna. Pri šumovom vaulte s 0 a 200 poznámkami
vráti 1–2 z 12 otázok bez odpovede niečo, čo predtým nevrátilo. Ja by som ju zlúčil:
`git merge lab/hladanie` (alebo `git cherry-pick ee81b14`).

Vyskúšal som a zahodil: pokrytie len zo známych slov bez váhy neznámych (veľa šumu: 100 % otázok
bez odpovede niečo vrátilo), pravidlo „aspoň 60 % slov známych“ (odfiltrovalo práve slovenské
skloňované otázky).

## Použiteľnosť (zistenia, nič nezmenené – boli by to zmeny kontraktu alebo nové funkcie)

1. **„Nič som nenašiel“ prichádza agentovi ako chyba.** `kb find/context` bez výsledku končí pásmom
   10, `kb health` pásmom 30; MCP v jadre označí každý nenulový kód ako `isError`. Sám `kb health`
   píše „this is the dominant outcome, not an error“ a agent dostane chybu. Text pri prázdnom
   hľadaní („verdict no_work … zero memory calls“) je žargón a nemá radu „čo ďalej“. Návrh: v
   jadre mapovať pásma na `isError` podľa projektu, alebo dať `RETR_NO_MATCH` radu
   („skús menej alebo iné slová, kb map“) – to je zmena `reason_codes.json` (nový pin, zneplatní
   otvorené review prípady).
2. **`kb map` nad 150 poznámok nezobrazí nič**, ani keď sa zúži na jeden priečinok (zápisník
   `claude-pxx` má 225 poznámok) a nemá stránkovanie. Agent si vlastný zápisník neprezrie.
   Návrh: `--after`/stránkovanie alebo vypísať aspoň tituly po dávkach.
3. **Zápisník je denník, nie znalosť.** V ostrej wiki (len čítané cez MCP) je 250 poznámok
   v zápisníkoch, 225 od `claude-pxx`. Veľa sú postupné stavy toho istého (viac verzií
   „… vX vydané“, novšia poznámka „opravuje staršiu“, starší a novší pokyn k vydávaniu), a hľadanie
   vracia staré aj nové rovnako. Návrh: `kb note --supersedes PATH` (staršiu automaticky
   `retire`), a v `kb health` počet poznámok s rovnakou témou/titulom. Pre agentov pravidlo:
   pred `kb note` hľadať a staré `retire`-ovať.
4. **Neplatná dokumentácia:** počet testov v README (opravené). `kdx.yml` stále hovorí, že modul
   `gui` sa má zmazať „keď sa shell bude chvíľu používať“ – rozhodnutie pre teba.
5. 19 súborov nie je naformátovaných podľa `ruff format` (pôvodný stav, `make check` to nekontroluje).

## Jadro korodexios-core (nemenené, len spísané)

- Diagnostiky sa zbierajú pri **každom** štarte (`initialize_all → collect_declarations`), aj pre
  `kb find`, hoci ich používa len `doctor`/status. Návrh: lenivé diagnostiky (zavolať až pri
  `doctor`) – ušetrilo by to každému CLI volaniu čas všetkých projektových kontrol.
- MCP: každý nenulový exit kód → `isError` (pozri bod 1 vyššie).
- Neoverené: démon má diagnostiky z času štartu; `status` cez démona by mohol ukazovať starý stav.

## Otvorené / na rozhodnutie

1. Zlúčiť `lab/hladanie`? (odporúčam áno, čísla vyššie)
2. Návrh 1 (pásma a MCP chyby) – v jadre alebo v projekte?
3. Kópia (`bundle` typu copy) prenáša aj záznamy atestácií (gold); importuje ju operátor, ale
   cudzí bundle tak vie priniesť gold. Je to zámer (obnova zálohy), alebo má import atestácie
   ponúknuť na review?
4. Commity sú pod lokálnou identitou `Claude (lab) <noreply@anthropic.com>` (nastavená len v tejto
   kópii, `git config user.*`), lebo repozitár žiadnu nemal.

Pomocné skripty a dočasné vaulty sú v `~/lab-scratch` (mimo repozitára, dajú sa zmazať).

---

# 2. kolo (vetva `lab/kolo2`)

Práca 2026-12-08 večer – 2026-12-09 00:20 na `~/assay-wiki-lab`. Vetva `lab/kolo2` začína
z `lab/hladanie` (tá obsahuje celé 1. kolo okrem tejto správy). 19 lokálnych commitov, nič
neodoslané (žiadny push, tag ani release). Všetko v dočasných vaultoch, ostrá wiki nedotknutá.

Stav na konci: **979 testov prešlo**, ruff čistý, mypy čistý (227 súborov), kontrakty 64/64
(žiadny kontrakt som nemenil).

## Súhrnné skóre hľadania

Jedno číslo: priemer cez otázky (1/poradie správnej poznámky; pri otázke, na ktorú vo wiki
odpoveď nie je, 1 za prázdny výsledok). 189 otázok, 2 000 šumových poznámok, seed 7.
Medzijazyková sada `sk` sa do skóre nepočíta (lexikálne hľadanie ju nevyrieši).

| vetva | skóre |
| --- | --- |
| `lab/vylepsenia` (1. kolo) | 0,885 |
| `lab/hladanie` (1. kolo, hľadanie) | 0,904 |
| **`lab/kolo2`** | **0,940** |

## Čo je hotové a ako som to overil

### 1. Realistické meranie hľadania
- `tools/search_eval.py`: šum sú teraz vety zo šablón (nie náhodné slová). Nástroj počíta jedno
  skóre a porovná dva behy otázku po otázke (`--compare A B`).
- Otázky: 189 (en 36, sk-native 42, nové agentské agent-en 24 a agent-sk 24, otázky bez odpovede
  none 27, k tomu sk 36 mimo skóre). Ku každej otázke je zapísaná aj veta s odpoveďou.
- Zistenie: `lab/hladanie` síce lepšie nachádza, ale na otázky bez odpovede vracala niečo
  častejšie (prázdny výsledok 85 % → 59 %). Opravené (commit a979840): keď poznámka zodpovedá len
  **jednému** slovu otázky, neznáme slová otázky vážia viac, takže jedno zhodné slovo nestačí.
  Jednopísmenové slová sa nerátajú.

MRR podľa sád (v zátvorke „nič nenašlo“ pri none):

| sada | vylepsenia | hladanie | kolo2 |
| --- | --- | --- | --- |
| agent-en | 0,806 | 0,938 | 0,896 |
| agent-sk | 0,917 | 0,958 | 0,958 |
| en | 0,917 | 0,979 | 0,979 |
| sk-native | 0,905 | 0,988 | 1,000 |
| none (prázdne) | 85 % | 59 % | 81 % |

Overené: nový test, že 4 otázky bez odpovede vrátia prázdno (sk aj en korpus); všetky testy
z 1. kola prešli (testy som neoslabil). Bez šumu je none 89 %, pri 200 šumových 85 %.

### 2. kb context pri 1 500 tokenoch
- Predtým sa z poznámky brala sekcia okolo prvej zhody (často úvod alebo nadpis). Teraz sa
  vyberú sekcie, v ktorých sú slová otázky (vzácne slová vážia viac), najlepšia vždy, ďalšie
  pokiaľ sa zmestia, v poradí ako v poznámke (commit 5102abd).
- Výsledok so skóre pod 0,3 najlepšieho sa už nepribalí, keď balík niečo obsahuje (ca75ddc).

| | vylepsenia | hladanie | kolo2 |
| --- | --- | --- | --- |
| odpoveď je v balíku | 86 % | 94 % | **98 %** |
| tokenov na otázku | 258 | 304 | **223** |
| z toho zbytočných | 128 | 178 | **105** |

Overené testami (sekcia s odpoveďou namiesto úvodu, slabé výsledky z denníka sa nepribalia).
Hranicu 0,5 som skúsil a zamietol: strácala odpovede.

### 3. Výkon
- `tools/perf_guard.py` meria `kb find` a `kb context` na 4 028 poznámkach ako **pomer** k
  referenčnej operácii (nezávisí od rýchlosti stroja). Uložená základňa je v
  `tools/perf_baseline.json`, tolerancia je 1,3×. Overené: umelé spomalenie 50 ms chytí
  (pomer 0,87 a 1,66, exit 1). Na konci: find 0,568, context 1,065 (základňa 0,572 a 1,106).
- Zrýchlenie CLI (medián zo 7 behov, 4 000 poznámok):

| príkaz | pred | po | zmena |
| --- | --- | --- | --- |
| `kb find` | 1 601 ms | 1 415 ms | −11,6 % |
| `kb context` | 1 706 ms | 1 508 ms | −11,6 % |
| `doctor` | 1 067 ms | 922 ms | −13,6 % |

  Ako: index z cache sa už neprepisuje slovo po slove (0,36 → 0,19 s) a diagnostiky projekcií
  prejdú vrstvu raz namiesto trikrát (0,59 → 0,26 s). Zvyšok času je jadro (diagnostiky všetkých
  modulov pri každom štarte, asi 0,4 s len `trust`) a načítanie indexu z JSON (asi 0,2 s).

### 4. Náhodné vstupy (vlastný generátor so seedom, bez novej knižnice)
`tests/test_random_inputs.py`: desaťtisíce ciest a textov pre `kb read`, `retire`, `promote`,
`bundle` (safe_member), `split_block`, `parse_block`, `carry_block` a `submission_parts`. Trvá asi
1 s. Kontroluje: žiadna neočakávaná výnimka, nič mimo vaultu, žiadne zvýšenie dôvery.
Našiel **3 chyby** (štvrtú som opravil neskôr, pozri bod 3 nižšie), každú som najprv dokázal zlyhávajúcim testom, potom opravil:

1. **Bezpečnosť (9db4ad0):** oprava z 1. kola odstránila z revízie agenta len **prvý** blok
   `assay:`. Keď agent poslal dva bloky, druhý zostal a čítal sa ako blok poznámky. Po schválení
   textu človekom mala poznámka od agenta úroveň **silver**. Overené testom celej cesty: agent
   navrhne, človek schváli, transakcia zapíše. Pred opravou vyšlo `silver`, teraz `bronze`.
   Teraz sa odstránia všetky bloky od pisateľa.
2. **Dôvera (1f3c379):** keď nový text začínal riadkom `--- ` (s medzerou), zachovaný blok sa
   vložil na miesto, kde ho čítačka nehľadá, a poznámka stratila úroveň (padla na predvolenú).
3. **Bundle (11a705e):** `wiki/./a.md`, `wiki//a.md` a `wiki/a.md/` prešli ako tri rôzne mená,
   hoci ide o jeden súbor. Jeden balík tak mohol priniesť ten istý súbor dvakrát s rôznym
   obsahom. Z vaultu sa tým nedalo uniknúť. Teraz musí byť meno v základnom tvare.

### 5. Pokrytie
| súbor | pred | po |
| --- | --- | --- |
| `contract/__init__` | 46 % | 100 % |
| `cli.py` | 65 % | 100 % |
| `domain/importer.py` | 81 % | 95 % |
| `modules/selfcheck` | 79 % | 91 % |
| celý balík | 89 % | 89 % (20 357 príkazov) |

Testy skúšajú správanie (lenivé načítanie, `--home`, chybný kontrakt importu, nečitateľný
bundle…), nie riadky. `CONTRACT_FILE_MISSING` je teraz overený menom a ubudol zo zoznamu
neoverených kódov.

### 6. Zápisníky agentov (len čítanie, žiadny nový príkaz)
`tools/notebook_review.py VAULT` (alebo `--synthetic N`) zoskupí podobné poznámky jedného agenta
a v každej skupine ukáže najnovšiu a staršie, ktoré pravdepodobne nahrádza. Nič nemení (test
overuje bajty aj čas zmeny). Na syntetickom vaulte so známou správnou odpoveďou:

| poznámok | presnosť | záchyt | čas |
| --- | --- | --- | --- |
| 250 | 1,00 | 0,93 | ~50 ms |
| 1 000 | 1,00 | 0,81 | ~230 ms |
| 4 000 | 1,00 | 0,78 | ~1,8 s |

Obyčajná zhoda slov mala pri 4 000 poznámkach presnosť len 0,29: reťazila poznámky cez bežné
slová. Preto majú slová váhu podľa vzácnosti a skupina sa tvorí okolo najnovšej poznámky.
Unikajú najmä páry „stav“ a „oprava“ tej istej veci s málo spoločnými slovami.

**Návrh (nezavedené):** `kb note --supersedes PATH`. Agent pri zápise povie, ktorú svoju staršiu
poznámku nová nahrádza; stará sa potom vyradí (retire) alebo pri hľadaní zníži. Do `kb health`
by pribudol počet „pravdepodobne zastaraných“ poznámok z tohto nástroja. Obe sú zmena kontraktu
a nová funkcia, preto len návrh.

## Čo zostáva otvorené / rozhoduješ ty

1. **Pravidlo „žiadna sada horšia“ nie je splnené úplne.**
   - Oproti `lab/hladanie` je jedna agentská otázka horšia: „What do we do with access when
     someone leaves?“ (bola 1., teraz nič). Je to cena za opravu otázok bez odpovede (+6 otázok
     správne prázdnych).
   - Oproti `lab/vylepsenia` je pri 2 000 šumových poznámkach none horšia o jednu otázku
     (85 % → 81 %). Pri 200 šumových a bez šumu je lepšia.
   - Ostatné skúšané varianty (iné prahy a váhy) boli horšie. Odporúčam zmenu nechať.
   Rozhodni, či to beriem.
2. **Zlúčenie:** `lab/kolo2` obsahuje 1. kolo aj hľadanie. Odporúčam zlúčiť ju namiesto
   `lab/hladanie`. Bezpečnostná oprava 9db4ad0 platí aj pre ostrú verziu: oprava z 1. kola bola
   neúplná.
3. ~~Neplatná hlavička od pisateľa~~ **Vyriešené (04bd7c8)**: keď agent pošle hlavičku, ktorá sa
   nikdy neuzavrie, poznámka s platným blokom ho už nestratí. Blok ostane vpredu a poznámka je
   „zastaraná“ ako po každej úprave. Poznámka bez bloku sa nezmení: vrstva dôvery ju nahlási
   a nikdy jej neverí.
4. Návrh `kb note --supersedes` a počet v `kb health` (vyššie).
5. Jadro (nemenené): diagnostiky pri každom štarte stoja každé CLI volanie asi 0,4–0,6 s;
   MCP hlási každý nenulový exit ako chybu. Platí naďalej, pozri kapitolu „Jadro“.
6. Kópia `bundle` prenáša atestácie (bod 3 z 1. kola). Stále otvorené.

Pomocné skripty a výsledky meraní sú v `~/lab-scratch` (mimo repozitára).
