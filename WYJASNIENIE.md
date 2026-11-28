# Symulacja mikrosieci EV + BESS + OZE w Krakowie – zasady działania i wyniki

## Co modelujemy

**9 mikrosieci w Krakowie.** Każda ma stację ładowania EV, odbiory bazowe (budynki), fotowoltaikę, czasem turbinę
wiatrową, magazyn BESS i transformator z limitem mocy `P_max` w punkcie przyłączenia do sieci (PCC).
Wszystkie węzły są zasilane z jednego GPZ.

| węzeł | typ odbiorcy | ładowarki | P_max [kW] | PV [kWp] | wiatr [kW] | BESS [kWh] |
|---|---|---:|---:|---:|---:|---:|
| AGH / Czarna Wieś | biurowiec / uczelnia | 12 | 250 | 150 | 20 | 250 |
| Nowa Huta – os. Centrum | osiedle | 10 | 200 | 80 | 40 | 180 |
| Kazimierz | handel i usługi | 14 | 300 | 100 | – | 300 |
| Bonarka / Podgórze | handel i usługi | 30 | 600 | 300 | – | 500 |
| Ruczaj / Kampus UJ | biurowiec / uczelnia | 22 | 380 | 200 | – | 300 |
| Dworzec Główny | handel i usługi | 13 | 238 | 60 | – | 150 |
| Czyżyny | osiedle | 8 | 152 | 60 | 10 | 100 |
| Bieżanów-Prokocim | osiedle | 14 | 238 | 90 | – | 150 |
| Prądnik Biały | osiedle | 10 | 152 | 50 | – | 120 |

Pierwsze 3 węzły pochodzą z wersji początkowej. Pozostałe 6 leży w miejscach największych skupisk ładowarek
według OpenStreetMap. Ich moc przyłącza wynika z typoszeregu transformatorów 160/250/400/630 kVA.

## Dane wejściowe

Dane są **rzeczywiste** (albo syntetyczne, do wyboru). Pochodzą z publicznych API, które nie wymagają kluczy,
i są zapisane w `data/cache/`, więc symulator działa offline.

- **Open-Meteo:** nasłonecznienie na płaszczyznę paneli, temperatura, wiatr na 10 i 100 m.
  - Moc PV jest liczona z uwzględnieniem temperatury ogniw (gorący panel ma mniejszą sprawność).
  - Moc turbiny: wiatr przeliczony na wysokość piasty (30 m) i krzywa mocy.
- **PSE:**
  - ceny **RCE** co 15 minut (bywają ujemne);
  - zapotrzebowanie **KSE** (kształt dobowy odbiorów).
- **Profile odbiorców:** osiedle, biurowiec / uczelnia, handel.
  - Osobne profile dla dni roboczych i wolnych; w handlu uwzględnione niedziele niehandlowe.
  - Ogrzewanie poniżej 15 °C, klimatyzacja powyżej 22 °C.
- **Flota EV:** 17 popularnych w Polsce modeli BEV (prawdziwe pojemności i moce), ładowarki AC 22 kW i DC 50 kW.
- **OpenStreetMap:** 195 istniejących ładowarek w Krakowie (warstwa na mapie i podstawa wyboru nowych węzłów).

## Jak działa symulacja

**Symulacja jest hybrydowa** (`simulation.py`):

1. **Część zdarzeniowa (SimPy):** auta przyjeżdżają losowo, a natężenie przyjazdów zmienia się w ciągu doby
   (niejednorodny proces Poissona).
   - Gdy wszystkie ładowarki są zajęte, auto czeka w kolejce FIFO.
   - Gdy kolejka jest pełna, auto odjeżdża od razu (*balked*).
   - Gdy czas postoju minie w kolejce, auto też odjeżdża (*reneged*).
2. **Krok bilansowy co Δt (1/5/15 min):** sterownik EMS ustala moc każdego auta i BESS. Potem liczony jest
   bilans mocy w PCC:

   ```
   P_grid = P_load + ΣP_EV ± P_BESS − P_PV − P_Wind
   ```

Wszystkie strategie dostają te same profile i tę samą flotę aut (ten sam seed). Różnice w wynikach wynikają
więc wyłącznie ze sterowania.

## Cztery strategie sterowania

- **A – Baseline (bez sterowania):** każde auto ładuje się pełną mocą od podłączenia, BESS jest wyłączony.
- **B – Peak shaving:**
  - gdy pobór przekracza 85% limitu, rozładowuje się BESS;
  - jeśli to nie wystarcza, ładowanie aut jest proporcjonalnie przycinane;
  - przy niskim obciążeniu albo nadwyżce OZE BESS się ładuje.
- **C – Smart charging + V2G:**
  - moc dostają najpierw auta z najmniejszym zapasem czasu (EDF);
  - gdy energia jest droga, ładowanie aut z zapasem powyżej 2 h jest odkładane;
  - auta z zapasem powyżej 3 h mogą oddawać energię (V2G);
  - BESS kupuje tanio i oddaje drogo.
- **D – MPC (sterowanie predykcyjne, programowanie liniowe):**
  - **Plan:** co 15 min (i przy każdym nowym aucie) liczony jest plan na **24 h do przodu**:
    w pierwszych 6 h co 15 min, dalej co godzinę. Liczy go solver HiGHS.
  - **Funkcja celu (minimalizowana):** koszt energii według pełnej taryfy, zużycie BESS, kara za przekroczenie
    limitu (50 PLN/kWh), kara za niedoładowane auto (5 PLN/kWh) i kara za gwałtowne zmiany poboru.
  - **Ograniczenia:** bilans mocy, pojemność i sprawność BESS, moce ładowarek, cel naładowania każdego auta.
  - **Horyzont przesuwny:** wykonywany jest tylko pierwszy krok planu, potem plan liczony jest od nowa.
  - **Prognoza:** *doskonała* (górna granica jakości) albo *„z wczoraj”* (odbiory, PV i wiatr jak dobę wcześniej).
  - **Przyszłe przyjazdy:** MPC uwzględnia auta, które statystycznie dopiero przyjadą, i zostawia dla nich
    zapas mocy oraz energii w BESS.

## Ekonomia

- **Taryfa C2x** (orientacyjna, Tauron). Składniki kosztu:
  - energia po cenie rynkowej + marża (eksport po cenie spot);
  - dystrybucja;
  - opłata mocowa (dni robocze 7–22);
  - opłata stała;
  - **kara za przekroczenie mocy umownej**;
  - zużycie BESS.
- **Moc umowna ≠ moc przyłącza:** przyłącze to limit techniczny transformatora, moc umowna to limit z umowy,
  od którego liczone są opłaty i kary. Analiza w panelu szuka najtańszej mocy umownej.
- **Starzenie BESS:**
  - *cykliczne*: liczba cykli metodą rainflow, krzywa Wöhlera (głębokie cykle zużywają bardziej);
  - *kalendarzowe*: bateria starzeje się też w spoczynku, szybciej w cieple i przy wysokim SoC (prawo Arrheniusa).

## Awaria GPZ (blackout)

W panelu można wyłączyć zasilanie z GPZ na wybrany czas. Wszystkie węzły przechodzą wtedy w **pracę wyspową**
(`P_grid = 0`). Symulator koryguje polecenia sterownika tak, żeby bilans się domknął:

- **brak mocy:** BESS → ograniczenie ładowania EV → V2G → **odłączenie odbiorców** (energia niedostarczona, ENS);
- **nadmiar mocy:** BESS → mniej V2G → doładowanie aut → **ograniczenie produkcji PV i wiatru**.

**Awaria zapowiedziana** (np. planowe wyłączenie przez OSD): MPC zna ją z wyprzedzeniem i zawczasu ładuje BESS.
Każda kWh niedostarczona kosztuje go 20 PLN (VoLL).

Przykład (AGH, awaria o 17:00 na 5 h):

| | A | B | C | D (nagła) | D (zapowiedziana) |
|---|---:|---:|---:|---:|---:|
| ENS [kWh] | 520 | 429 | 456 | 440 | **387** |

## Farma wiatrowa poza miastem

Turbiny w mieście (30 m) pracują średnio na ok. 5% mocy. Dlatego model ma opcję **wspólnej farmy wiatrowej
poza miastem** (domyślnie 3 MW, piasta 120 m, na płn.-zach. od Krakowa). Jej produkcja jest dzielona między
węzły proporcjonalnie do mocy umownej. W okolicach Krakowa daje to CF ok. 14–29% zamiast 2–9%.

Dwa warianty podłączenia:

| | **PPA (przez sieć OSD)** | **przyłączona do GPZ** |
|---|---|---|
| fizycznie | farma gdzie indziej w sieci, energia płynie przez sieć publiczną | farma przy tym samym GPZ co węzły |
| rachunek | udział po cenie PPA (380 PLN/MWh) zamiast ceny spot; nadwyżka odsprzedana | tak samo |
| odciąża transformatory węzłów | **nie** | **nie** |
| pomaga przy awarii GPZ | **nie** | **tak** – GPZ pracuje wyspowo z farmą |

Wnioski (9 węzłów, 2 doby, dane rzeczywiste):

- **Zimą** farma obniża koszt o ok. 8%. Latem PPA jest nieco droższe niż bardzo tania energia w południe.
- **Farma nie rozwiązuje problemu przeciążeń transformatorów**: energia i tak przechodzi przez PCC.
  To nadal zadanie BESS i sterowania ładowaniem.
- **Przy awarii** farma przy GPZ latem zmniejszyła energię niedostarczoną 3× (4,2 → 1,4 MWh). Zimą w oknie
  awarii słabo wiało, więc zysk był niewielki.

## Wskaźniki (KPI)

| KPI | znaczenie |
|---|---|
| SSR | jaka część zapotrzebowania jest pokryta przez lokalne OZE |
| SSR_import | 1 − (energia pobrana z sieci / zapotrzebowanie) |
| T_over, ΔP_over_max | ile minut na dobę i o ile kW przekroczono limit |
| UDR | odsetek aut, które odjechały z SoC poniżej docelowego |
| UDR wykonalne | jw., ale tylko dla aut, które fizycznie dało się naładować w czasie postoju |
| EFC | liczba pełnych cykli BESS |
| Utrata SoH BESS | ile „zdrowia” (pojemności) stracił magazyn – starzenie cykliczne + kalendarzowe |
| Koszt całk. | suma składników taryfy + zużycie BESS (w rozbiciu na 6 składników) |
| ENS | energia niedostarczona odbiorcom w czasie awarii [kWh, %] |
| Ograniczenie OZE | energia PV/wiatru, której nie dało się wykorzystać w czasie awarii |
| Farma: energia, pokrycie poboru | udział węzła w produkcji farmy i część poboru z sieci pokryta nią w tym samym kroku |

Symulacja sprawdza też bilans energii: rezydua w PCC, BESS i EV powinny wynosić ok. 0.

## Wyniki (9 węzłów, 7 dni, dane rzeczywiste, realna flota)

Koszty w PLN, suma 9 węzłów. Lato = tydzień od 15.06.2026, zima = tydzień od 12.01.2026.

| strategia | koszt – lato | w tym kary | koszt – zima | w tym kary | UDR wykonalne lato/zima |
|---|---:|---:|---:|---:|---:|
| A | 541 445 | 350 377 | 1 280 922 | 950 373 | 0,0% / 0,0% |
| B | 194 520 | 0 | 324 021 | 0 | 0,5% / 5,9% |
| C | 184 435 | 0 | 320 614 | 0 | 1,0% / 8,3% |
| D | **177 553** | 0 | **314 132** | 0 | 2,1% / 8,6% |

## Wnioski

- **Bez sterowania kary za moc to 65% kosztu latem i 74% zimą.** Samo sterowanie szczytem (B) obniża koszt
  ok. 3–4×.
- **D (MPC) jest najtańsze w obu sezonach:** −3,7% latem i −2,0% zimą względem C. Zimą zużywa magazyn
  najoszczędniej: płytsze cykle dają o 36% niższy koszt starzenia niż C.
- **Prognoza przyjazdów pomaga:** zimą UDR w Nowej Hucie spadł z 38,7% do 28,4% przy koszcie wyższym o ok. 0,3%.
- **Optymalizacja kosztu może pogorszyć obsługę.** Bez wyceny niedoładowanych aut algorytm „sprzedaje” jakość
  obsługi. Dlatego w panelu jest kara za każdy punkt procentowy UDR.
- **Zimą najtrudniej mają małe osiedlowe przyłącza** (Bieżanów-Prokocim, Czyżyny, Prądnik Biały). Ogrzewanie
  podnosi odbiory, a transformator 160/250 kVA zostawia mało miejsca na EV.
- **Wiatr w mieście prawie nic nie daje:** turbina pracuje średnio na ok. 5% mocy znamionowej.
  Zimą PV pokrywa 4–7% zapotrzebowania, latem 10–18%.
- **Magazyn starzeje się o ok. 1,5–3% na rok.** Część kalendarzowa jest porównywalna z cykliczną, więc
  nieużywany magazyn też traci pojemność.
- **W czasie awarii BESS działa jak rezerwa.** Jeśli awaria jest zapowiedziana, MPC przygotowuje się do niej
  i zmniejsza energię niedostarczoną.

## Wizualizacje i analizy (panel Streamlit)

- **Animacje** (▶ / suwak / tempo):
  - schemat węzła z płynącymi przepływami mocy;
  - parking stacji z autami;
  - porównanie dwóch strategii obok siebie;
  - wykres Sankeya;
  - mapa Krakowa z cząstkami energii.
- **Mapy** działają bez klucza API (kafelki OpenStreetMap / OpenFreeMap).
- **Analizy:**
  - Monte Carlo z 95% przedziałem ufności;
  - dobór PV × BESS z kosztem inwestycji;
  - dobór mocy umownej;
  - raport HTML.

## Ograniczenia

- Stawki taryfy są orientacyjne; trzeba je zweryfikować z aktualną taryfą OSD.
- MPC planuje dla wartości oczekiwanej przyjazdów. Kolejny krok to MPC uwzględniające niepewność (stochastyczne).
- Przyjazdy i postoje aut warto skalibrować na danych z prawdziwych ładowarek.

## Uruchomienie

```bash
uv sync
uv run pytest                                   # 51 testów
uv run streamlit run app.py                     # panel interaktywny (pierwsze ładowanie ~25–30 s)
uv run python run.py --data real --fleet real --days 2 --anim --report --no-show
```
