# Testy ręczne — lista kontrolna

Lista do przejścia przed wdrożeniem większej zmiany. Większość punktów ma też odpowiednik automatyczny w `web/e2e/`
(kolumna „E2E”). Uruchomienie automatów:

```bash
cd web && VITE_STATIC=1 npx vite build && python3 -m http.server 8090 -d dist   # demo statyczne
node e2e/run.cjs http://localhost:8090             # wszystkie przebiegi
node e2e/run.cjs https://pozoga.vercel.app autonomy # jeden przebieg na produkcji
```

Zrzuty zapisują się w `.e2e-out/<przebieg>/`. Wynik: `OK` / `FAIL` przy każdym punkcie i podsumowanie.

## A. Mapa i podkłady

| # | Kroki | Oczekiwany wynik | E2E |
|---|---|---|---|
| A1 | Mapa, woj. pomorskie → przełącz kolejno Mapa / Szczegółowa / Ortofoto / Teren | po każdej zmianie zdarzenia, remizy, zgłoszenia, heksy i maska obszaru **zostają** (bez zoomu i klikania) | map-basemap |
| A2 | Włącz 3D i warstwice, potem zmień podkład | punkty zostają, rzeźba widoczna | map-basemap |
| A3 | Zmień motyw dzień ↔ noc na mapie i na pulpicie | punkty na mapie i mini-mapie zostają | map-basemap |
| A4 | Ćwiczenie w toku → zmień podkład | mapa taktyczna (strefy, SD/PPS, trasy) zostaje | map-basemap |
| A5 | Telefon (390 px): mapa, zmiana podkładu | jw., panel nie zasłania przełącznika | map-basemap |
| A6 | Kliknij punkt zdarzenia po zmianie podkładu | otwiera się karta zdarzenia | map-basemap |
| A7 | Karta miejsca (klik w pusty punkt mapy) | wysokość, nachylenie, PUWG 1992, działka | terrain |
| A8 | Pierwsze wejście na mapę (KP, bez zadań) | warstwy zwinięte, panel boczny zamknięty, brak kropek jednostek; „Moment” i „Co widzisz” jako jedna linijka | map-basemap, settings-matrix |
| A9 | Otwórz zdarzenie | pojawiają się jednostki PSP (i OSP przy pożarze) — tryb akcji | autonomy |
| A10 | Panel mapy → „Do decyzji” | sytuacja w 3 zdaniach, najwyżej 5 pozycji z „Zalecenie:”, „Później” odkłada na 30 min, pakiet AI z „Przyjmij wszystkie” | now-profiles, autonomy |

## B. Ustawienia, profile, obszary

| # | Kroki | Oczekiwany wynik | E2E |
|---|---|---|---|
| B1 | Profil: dyżurny KP / KW / KCKRiOL / prewencja / analityk | każdy profil ma swój pulpit, bez błędów konsoli | settings-matrix, now-profiles |
| B2 | Obszar: kraj → województwo → KP → gmina | kamera i maska obszaru, liczniki zawężone | settings-matrix |
| B3 | Presety warstw | warstwy zgodne z presetem, mapa niepusta | settings-matrix |
| B4 | Tryby: stan bieżący, ćwiczenie, odtworzenie pożaru, odtworzenie powodzi | dane trybu na mapie, pasek trybu | settings-matrix |
| B5 | Lista „Teraz” dla każdego profilu | pozycje zgodne ze szczeblem | now-profiles |
| B6 | Wszystkie trasy: pulpit, mapa, Sztab, Służba, Analityka, Delta, Infrastruktura, archiwum, raport | treść, bez błędów | routes |

## C. Ćwiczenia (demo)

| # | Kroki | Oczekiwany wynik | E2E |
|---|---|---|---|
| C1 | „Pożar budynku”, ×8 | Krytyk proponuje przeniesienie SD po zmianie wiatru; Woda — punkt czerpania | swarm |
| C2 | „Wichura” | plan sił MILP dla dwóch zdarzeń z porównaniem z heurystyką | swarm, exercise-wichura |
| C3 | „Wypadek autobusu” | zestaw wg wytycznych MZ-2.3, START, UN 1202, lista działań, IzZ | exercise-bus |
| C4 | Plan terenowy w ćwiczeniu | warianty SD/PPS, plan ewakuacji, trasy, zamknięcie drogi | field-plan |
| C5 | Asystent w ćwiczeniu | odpowiedzi z zapisu z narzędziami | live-ai |

## D. Autonomia AI (ćwiczenie „Zgłoszenie od zera”)

| # | Kroki | Oczekiwany wynik | E2E |
|---|---|---|---|
| D1 | Start ćwiczenia | pilne zgłoszenie od razu staje się zdarzeniem „Pożar budynku” (nie wichura) | autonomy |
| D2 | Karta zdarzenia #1 | karta „Pakiet startowy”: siły, strefa wstępna, SD, PPS, lista działań; „wykonane: N, do potwierdzenia: M” | autonomy |
| D3 | Każda czynność | znacznik „AI — do potwierdzenia”, „okno: N min”, przyciski „Potwierdź” i „Cofnij” | autonomy |
| D4 | Lista zastępów | 2 zastępy zadysponowane przez AI bez kliknięcia | autonomy |
| D5 | Widok KDR | na mapie przerywany fioletowy kontur / pierścień i etykieta „AI — do potwierdzenia” przy obiektach AI | autonomy |
| D6 | „Potwierdź” jednej czynności | znacznik znika, „potwierdzone: Twoja nazwa” | autonomy |
| D7 | „Cofnij” zastępu | zastęp odwołany, karta „cofnięte”, wpis w dzienniku | autonomy |
| D8 | „Potwierdź wszystko” | nic nie czeka na potwierdzenie; znaczniki na mapie zdjęte, obiekty zostają | autonomy |
| D9 | Cysterna (zdarzenie #2) | strefa wstępna 100 m + klin z wiatrem, plan ewakuacji, zestaw wg wytycznych | — |
| D10 | Rój → „Cała komenda (KP)” → „propozycje” | przycisk zaznaczony; nowe czynności tylko jako propozycje | autonomy |
| D11 | Zdarzenie #4 (po przełączeniu KP) | „wykonane: 0”, propozycje z „Przyjmij” | autonomy |
| D12 | Rój: agenci Koordynator KW i Koordynator krajowy | meldunek zbiorczy KW, zadania KCKRiOL → SK KW | autonomy |
| D13 | „jak wyżej” przy KP | ustawienie usunięte, poziom z województwa / domyślny | — |
| D14 | Telefon: karta pakietu | mieści się w szerokości ekranu, przyciski dostępne | autonomy |
| D15 | Polecenie ewakuacji ludności, komunikat, zakończenie zdarzenia | zawsze propozycja, nigdy auto (także na poziomie „auto”) | pytest |

## E. Serwer (API, z bazą)

| # | Kroki | Oczekiwany wynik | Test |
|---|---|---|---|
| E1 | `POST /api/live/calls` z „Pali się dom, w środku są ludzie” | zdarzenie, pakiet startowy w tej samej chwili | test_autonomy |
| E2 | `POST /api/swarm/proposals/{id}/undo` dla zastępu | dysponowanie „zakończony [odwołany]”, zdarzenie „zgłoszone” | test_autonomy |
| E3 | `POST /api/swarm/proposals/{id}/confirm` | `confirmed_at`; 409 dla czynności niewykonanej przez AI; 403 dla innego obszaru | test_autonomy |
| E4 | `POST /api/swarm/autonomy` z `area_id` KP i `level: propose` | następne zdarzenie w KP: tylko propozycje | test_autonomy |
| E5 | JRG z jednym samochodem gaśniczym jako jedyna w KP | dysponowanie zostaje propozycją z powodem „rezerwa” | test_autonomy |
| E6 | `GET /api/swarm/unconfirmed?area_id=woj:22&overdue=1` | czynności po oknie potwierdzenia; pozycja w „Teraz” | test_autonomy |

Pełny zestaw: `cd backend && PYTHONPATH=$PWD ../.venv/bin/python -m pytest -q`.

## F. Pogoda, obiekty PSP, „Na podstawie” (etap K)

| # | Kroki | Oczekiwany wynik | Test |
|---|---|---|---|
| F1 | Ćwiczenie „Pożar budynku”, karta zdarzenia, propozycja AI | „Na podstawie (n)” z n ≥ 1; rozwinięte: źródło, typ, rekord, czas, metoda; etykieta „ćwiczenie” | sources-evidence |
| F2 | Pulpit → „Do decyzji” | pozycja AI ma „Na podstawie”; żadna nie ma „brak zapisanych danych źródłowych” | sources-evidence |
| F3 | Karta zdarzenia w demo → „Pogoda i obiekty w pobliżu” | informacja, że pogoda pochodzi ze scenariusza ćwiczenia | sources-evidence |
| F4 | Serwer: `GET /api/wx/point?lat=54.12&lon=17.98` | pomiar z odległością i wiekiem albo „brak bliskiej obserwacji”; prognoza ICON-D2; etykiety; lista źródeł | test_weather_point |
| F5 | Serwer: `POST /api/ai/proposals` bez `podstawa` (konto `asystent`) | 409 „propozycja bez podstawy w danych jest odrzucana”; wpis w `ai_rejected` | test_ai, test_evidence |
| F6 | Serwer: źródło ICON-D2 przeterminowane | propozycja na jego podstawie bez autonomii, etykieta „dane nieaktualne” | test_evidence |
| F7 | Czat: „jaki wiatr przy #N?” / „obiekty w pobliżu #N” | odpowiedź z pomiaru/prognozy ze źródłami; obiekty ze źródłem i uwagą o kompletności OSM | ręcznie |
| F8 | Serwer: `GET /api/objects/psp/catalog?bbox=16.69,53.49,19.66,54.84` | liczby OSM / BDOT10k per rodzaj, rozbieżności, „brak danych w źródłach” | test_objects_psp |
| F9 | Strefa zagrożenia obejmująca DPS / szkołę / stację LPG | Krytyk: pozycja z nazwą obiektu i źródłem | test_objects_psp (inside) |

## G. Pomiar jakości prognozy, stacje przy granicy, rejestry (etap L)

| # | Kroki | Oczekiwany wynik | Test |
|---|---|---|---|
| G1 | GitHub → Actions → `wx-hourly` (3 kolejne godziny) | przebiegi zielone; wydanie `wx-skill` ma `wx-state.dump`; w logu „doby w wx_skill: przed N0, po N1”, N1 ≥ N0 | ręcznie |
| G2 | Demo → karta zdarzenia → Pogoda | tabela „Zmierzony błąd prognozy (N dni)” z MAE 0–6 h; przy N < 30 etykieta „miara wstępna” | sources-evidence (wx-skill) |
| G3 | Serwer: `python -m pozoga.ingest.chmi_obs` | ~160 stacji czeskich przy granicy; wartości w `obs_value` ze źródłem `chmi` | test_chmi_obs |
| G4 | Serwer: `python -m pozoga.ingest.rejestry 22` | NID i SIO w `infra` tylko z dokładnością „adres”; reszta w `registry_coverage` | test_rejestry |
| G5 | `GET /api/objects/psp/catalog` (bez bbox) | `rejestry_poza_mapa`: wpisy, na mapie, tylko przybliżone, nie znalezione, stan danych | test_objects_psp |
| G6 | Rekomendacja „Infrastruktura krytyczna w strefie” przy prognozie zespołowej | w uzasadnieniu `prawdopodobienstwo` z opisem „to nie jest prawdopodobieństwo awarii obiektu” | test_infra |
| G7 | Ortofoto: 20 losowych obiektów NID/SIO | punkt na właściwym budynku lub działce (raport w scratchpadzie sesji) | ręcznie |

## H. Gotowe plany i wyspa poleceń (etap E)

| # | Kroki | Oczekiwany wynik | Test |
|---|---|---|---|
| H1 | Mapa → zakładka „Plany” → plan z prognozy | raport: 3 zdania, sekcje z „Na podstawie”, „Ograniczenia danych”; strefa, obiekty i jednostki na mapie | plans |
| H2 | Raport planu → „Drukuj / PDF” | A4 z mapą i wszystkimi sekcjami | plans |
| H3 | Ćwiczenie „Pożar budynku” → karta zdarzenia → „Plan działań” | etykieta „ćwiczenie”; plan zmienia się z przebiegiem (strefy, siły, działania) | plans |
| H4 | Wyspa: „pokaż powiat kartuski”, „włącz radar”, „Cofnij” | kadr na powiat; radar włączony i wyłączony po „Cofnij” | island |
| H5 | Ćwiczenie → „zadysponuj najbliższy zastęp do zdarzenia 1” | karta propozycji; nic się nie dzieje do „Potwierdź” / „potwierdzam” | island |
| H6 | Wyspa → mikrofon (prawdziwy głos, cicho i w hałasie): 10 poleceń z tabeli w README | zapisz: rozpoznany tekst, intencję, czas; oczekiwane ≥ 7/10 intencji przy cichym otoczeniu | ręcznie |
| H7 | Pierwsze użycie mikrofonu na słabym łączu | pasek pobierania modelu (77 MB), potem praca bez sieci (tryb samolotowy) | ręcznie |
| H8 | Narzędzia przeglądarki → Sieć podczas mówienia | brak żądań z nagraniem; tylko pliki modelu przy pierwszym użyciu | ręcznie |
| H9 | Ustawienia systemu bez polskiego głosu lokalnego | „odpowiedź głosem” wyłączona z podpowiedzią | ręcznie |

## I. Obiekty PSP w całej Polsce (etap O)

| # | Kroki | Oczekiwany wynik | Test |
|---|---|---|---|
| I1 | Mapa → Warstwy → „Obiekty PSP (cała Polska)”, widok kraju | heksagony w całej Polsce; „Co widzisz”: liczba obiektów w Polsce, punkty od przybliżenia 8 | objects-pl |
| I2 | Przybliż Kraków, Białystok, Szczecin (zoom 12) | punkty w kolorach kategorii, potwierdzone z białą obwódką; „Co widzisz”: N w kadrze | objects-pl |
| I3 | Klik w obiekt | karta: kondygnacje, kategoria wysokości, hydrant, dojazd JRG; „Na podstawie” z identyfikatorami; braki jako „brak w źródłach” | objects-pl |
| I4 | Karta → „Kompletność danych w powiecie” | tabela rodzajów ze źródłami, stan BDOT10k, wpisy poza mapą, lista braków (RPWDL, SWD PSP, hydranty) | objects-pl |
| I5 | Filtr „tylko potwierdzone” | zostają tylko obiekty z ≥ 2 źródeł | objects-pl |
| I6 | Wyspa: „włącz obiekty PSP”, „pokaż szkoły” | 6 warstw kategorii / kategoria „Ludzie” | objects-pl, intents |
| I7 | 10 losowych obiektów z różnych województw → ortofoto i EGiB | położenie na właściwym budynku; nazwa i rodzaj zgodne z terenem | ręcznie |
| I8 | Sieć przeglądarki przy przesuwaniu mapy po kraju | pliki tylko województw w kadrze, każdy raz (≤ 3,5 MB przed kompresją) | ręcznie |

## J. Obrysy obiektów i wody (etap W)

| # | Kroki | Oczekiwany wynik | Test |
|---|---|---|---|
| J1 | Obiekty PSP, Kraków Stare Miasto z16 i Gdańsk port z13 | budynki i tereny jako obszary w kolorze kategorii (jak „Duże obiekty”), małe obrysy na wierzchu; obiekty bez obrysu jako punkty | objects-pl |
| J2 | Najechanie / klik w obrys | dymek i karta: źródło obrysu (BDOT10k / OSM / przybliżony teren Seveso), powierzchnia, od którego przybliżenia | ręcznie |
| J3 | Przybliżanie od 8 do 16 w jednym mieście | obrys pojawia się, gdy ma ≥ 6 px; mapa płynna (rysowane tylko obrysy w kadrze) | ręcznie |
| J4 | 10 obrysów z różnych województw na ortofoto | obrys pokrywa właściwy budynek / teren | ręcznie |
| J5 | Warstwa „Wody”, widok kraju | Wisła, Odra, Warta, Bug, Narew, duże jeziora; bez zamalowanego morza terytorialnego | hydro |
| J6 | Mazury z11, Warszawa z13 | wszystkie jeziora i stawy, jedno Śniardwy bez szwów, nazwy; Wisła jako koryto | hydro |
| J7 | Najechanie na jezioro / rzekę | dymek: nazwa, rodzaj, powierzchnia lub szerokość, „BDOT10k (GUGiK)” | hydro |
| J8 | Wody na podkładach Ortofoto i ciemnym | woda czytelna, nazwy z obwódką | ręcznie |
| J9 | Wyspa: „włącz rzeki i jeziora” | warstwa „Wody” włączona | hydro |

## K. Karta wyjazdowa (etap X)

| # | Kroki | Oczekiwany wynik | Test |
|---|---|---|---|
| K1 | Prawy klik w budynek szkoły (np. Wola Zachariaszowa pod Krakowem) → „Karta wyjazdowa” | panel po lewej; „Obiekt w miejscu”: szkoła w obrysie z liczbą uczniów; gmina z działki ULDK; punkt i okrąg 300 m widoczne obok panelu | departure |
| K2 | Link `#/mapa/pl?wyjazd=52.587,19.6518` (Płock) | w 300 m zakłady Seveso i rafineria z odległością i kierunkiem; numery na mapie jak w karcie | departure |
| K3 | „Kopiuj tekst” i wklejenie do SMS | 5–8 linii: obiekt, uwaga 300 m, ludzie, woda, wiatr / dojazd | departure |
| K4 | „Drukuj / PDF” | A4: mapa i 8 sekcji, czytelne w druku czarno-białym | departure (układ), ręcznie (wydruk) |
| K5 | Ćwiczenie „Pożar budynku” → karta zdarzenia → „Karta wyjazdowa →” | tytuł #N, etykieta ĆWICZENIE, zastępy z czasami, wiatr z obrazu taktycznego | departure |
| K6 | Wyspa: „karta wyjazdowa” przy otwartym zdarzeniu; „karta na wyjazd do Kartuz” | karta zdarzenia; karta dla miejsca | departure, intents |
| K7 | Telefon w kabinie: link z „Link na tablet” | karta w dolnej części ekranu, duże litery, przewijanie jedną ręką | departure (emulacja), ręcznie |
| K8 | Punkt w lesie / na wodzie / przy granicy gmin | „brak obiektu z katalogu PSP w miejscu”; woda „punkt na wodzie”; gmina z ULDK zgodna z kartą miejsca | ręcznie |
| K9 | Bez sieci do Open-Meteo / ULDK | „prognoza wiatru niedostępna”; gmina z komórki z dopiskiem „przy granicy sprawdź” | ręcznie |
| K10 | 10 losowych punktów w różnych województwach | obiekt w miejscu i sąsiedztwo zgodne z ortofoto i z tym, co widać na mapie | ręcznie |

## L. Karta+, offline w wozie i dodatkowe źródła (etapy Y1–Y5)

| # | Kroki | Oczekiwany wynik | Test |
|---|---|---|---|
| L1 | Karta wyjazdowa dla punktu poza Kościerzyną (np. Kraków) | „Dojazd i siły”: trasa z najbliższej JRG z czasem i długością, ograniczenia tonażu / wysokości na trasie albo jawne „brak grafu” | departure |
| L2 | Ta sama karta: sekcja „Co tu się zwykle dzieje” i „Pomoc medyczna” | interwencje KSRG gminy (średnio na rok) z miesiącem szczytu; najbliższy SOR (OSM, etykieta kompletności) i baza LPR z dyżurem | departure |
| L3 | Telefon / tablet: „Zainstaluj” (PWA), „Pobierz powiat do pracy offline”, potem tryb samolotowy | karta, mapa powiatu i trasa działają z etykietą „offline, dane z …” | offline (emulacja), ręcznie na urządzeniu |
| L4 | Tryb kabiny w nocy, „Przeczytaj kartę” | duże przyciski, ciemny motyw; czyta lokalny głos albo jawny brak głosu | offline, ręcznie (głośność w wozie) |
| L5 | Warstwa „Jakość powietrza” + karta przy pożarze | stacja GIOŚ z odległością i godziną, dopisek „odczyt stacji, nie pomiar w miejscu” | osint |
| L6 | Warstwa „Statki powietrzne” przy akcji z LPR | LPR / śmigłowce wyróżnione; „brak na mapie ≠ brak w powietrzu” | osint, ręcznie (porównanie z dyspozytorem) |
| L7 | Warstwa „Wyłączenia prądu” w czasie wichury | awarie PGE / Tauron z obszarem i godzinami; z warstwą Obiekty PSP — szpitale, DPS, SUW w obszarze obwiedzione; Enea / Energa / Stoen „bez danych” | osint, ręcznie (porównanie z mapą operatora) |
| L8 | Karta dla adresu z ogłoszonym wyłączeniem | „Awaria prądu / Wyłączenie planowane — punkt w obszarze” z godzinami; etykieta „nieoficjalne” | osint |
| L9 | Warstwa „Śnieg na dachach” zimą + Obiekty PSP (ludzie) | komórki ≥ 25/50/80% s_k strefy 1; hale ≥ 50% wyróżnione; „założenie — sprawdź strefę i projekt budynku” | osint, ręcznie (strefa i projekt hali) |
| L10 | Karta dla hali przy dużym obciążeniu | „rozważ kontrolę dachu przed wejściem” tylko przy hali i ≥ 50% | ręcznie |

## Czego automaty nie sprawdzają

* wyglądu na prawdziwym tablecie w wozie (słońce, rękawice) — tylko emulacja 390 px; dotyczy też karty wyjazdowej;
* dyktowania meldunku głosem (zależy od przeglądarki) i dokładności wyspy na prawdziwym głosie (test automatyczny używa syntezy mowy);
* pracy z prawdziwym SWD PSP i rejestrem sił komendy — demo używa danych przykładowych;
* poprawności merytorycznej założeń stref wstępnych i liczby zastępów — to ustawienia komendy, nie normy;
* położenia obiektów w terenie — losowa kontrola na ortofoto jest ręczna (BDOT10k i OSM mogą się mylić);
* zgodności wyłączeń prądu z rzeczywistością (usługi operatorów są nieoficjalne) i nośności dachów (przesiew względem strefy 1, nie obliczenie konstrukcji).
