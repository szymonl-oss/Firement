# Pożoga: platforma analityczna pożarów przyrodniczych (Polska)

Pożoga działa jak „Palantir dla pożarów”, zbudowany wyłącznie z otwartych danych i własnych analiz. Łączy wykrycia satelitarne, pogodę, pokrycie terenu, granice administracyjne i infrastrukturę w jedną **ontologię obiektów** (incydent → komórka → gmina → nadleśnictwo → remiza → stacja pogodowa → podobne incydenty). Na tej podstawie liczy własny wskaźnik FWI i model ryzyka, a wynik pokazuje na mapie operacyjnej z suwakiem czasu, panelem obiektu i analityką.

Zakres MVP obejmuje **pożary przyrodnicze w Polsce** (lasy, łąki i nieużytki, uprawy i ścierniska, torfowiska) w latach 2012–2026.

![Mapa operacyjna: pożar Biebrzy, IV 2020](reports/screens/biebrza_incydent.png)

![Analityka](reports/screens/analityka.png)

## Co jest w środku

| Warstwa | Co robi | Kod |
|---|---|---|
| Ingest | NASA FIRMS (archiwa krajowe + NRT co 30 min), IMGW synop (archiwum + bieżące), prognoza met.no, zagrożenie pożarowe lasów IBL, PRG (woj./pow./gminy/RDLP/nadleśnictwa/komendy PSP), OSM (remizy PSP/OSP, budynki, drogi, kolej), ESA WorldCover | `backend/pozoga/ingest/` |
| Filtr przemysłu | `type=2` z FIRMS plus **własna maska** z historii (wykrycia w ≥ 4 latach, ≥ 6 miesiącach, także zimą) | `analytics/static_mask.py` |
| Incydenty | Czasoprzestrzenna klasteryzacja wykryć (1,5 km / 48 h) → obrys, czas trwania, ΣFRP, ślad [ha], klasa terenu, ciężkość | `analytics/incidents.py` |
| FWI | Kanadyjski system FWI (Van Wagner 1987): FFMC, DMC, DC, ISI, BUI, FWI, z zimowym resetem, ze stacji IMGW o 12 UTC | `analytics/fwi.py` |
| Ekspozycja | Zabudowa na styku z lasem (WUI), budynki w promieniu 2 km, odległość do remizy | `analytics/exposure.py` |
| Model ryzyka v2 | LightGBM + kalibracja izotoniczna: P(pożar wykryty z satelity w komórce H3 ~36 km² danego dnia). Cechy: pogoda i FWI, teren, struktura drzewostanów (BDL), wilgotność gleby i opad (MERRA-2), NDVI (MODIS), historia i czas od ostatniego pożaru, kalendarz. Ocena prognozy na 1–7 dni na archiwalnych prognozach pogody | `model/` |
| Wiarygodność | Porównanie z oficjalną statystyką GUS (dane PSP i LP) per rok i województwo; spalona powierzchnia z Sentinel-2 (dNBR) dla incydentów ≥ 100 ha | `analytics/validation.py`, `analytics/burned_area.py` |
| Analityk w pętli | Oznaczenie incydentu lub komórki jako źródło przemysłowe, fałszywy alarm, potwierdzony pożar lub inna klasa terenu. Uwagi od razu zmieniają maskę, incydenty i etykiety; można je cofnąć | `ops/feedback.py` |
| Alerty | Subskrypcje dla jednostki (gmina, powiat, nadleśnictwo, komenda PSP, RDLP, województwo): webhook (Slack/Teams/n8n) lub e-mail przy nowym incydencie, z progiem ważności i filtrem zabudowy | `ops/alerts.py` |
| Raport jednostki | Drukowalna strona dla nadleśnictwa lub gminy: historia, miejsca powtarzalne, sezonowość, prognoza 7 dni, ekspozycja WUI, struktura lasu, porównanie z innymi jednostkami | `ops/unit_report.py`, `web/src/Ops.tsx` |
| Scenariusz | Eliptyczny model rozprzestrzeniania (Alexander 1985, paliwa FBP) dla 1/3/6 h | `analytics/spread.py` |
| Ontologia | Tabela `links` (located_in, nearest_station, weather_from, similar_to) i endpoint `/api/ontology/{typ}/{id}` | `ontology/links.py` |
| API | FastAPI, ok. 25 endpointów: ryzyko, incydenty, wykrycia, alerty, wyszukiwarka, statystyki | `api/main.py` |
| UI | React + MapLibre + deck.gl: heksagony ryzyka, incydenty, wykrycia, remizy, EFFIS WMS, panel obiektu, analityka | `web/src/` |
| Raport | Wnioski z danych generowane z bazy | `pozoga/report.py` → [`reports/raport_polska.md`](reports/raport_polska.md) |

## Najważniejsze wyniki

Pełna wersja jest w [raporcie](reports/raport_polska.md).

* **80% „pożarów” wykrytych z satelity nad Polską to przemysł** (huty, elektrownie, koksownie). Bez filtra mapa pożarów jest mapą przemysłu.
* Sezon ma dwa rolnicze szczyty: **III–IV** (wypalanie traw) i **VIII** (ścierniska). Wypalanie traw maleje o ~10 incydentów rocznie, a pożary upraw rosną.
* Pożar Biebrzy z IV 2020 odtwarza się jako jeden incydent torfowiskowy o śladzie 4,8 tys. ha (oficjalnie ok. 5,5 tys. ha).
* Model ryzyka na niewidzianych latach 2024–2025 osiąga **ROC-AUC 0,87 wobec 0,75 dla samego FWI**. W 10% najgroźniejszych komórko-dni mieści się 60% pożarów (sam FWI: 28%). Po kalibracji średnia prognoza zgadza się z obserwowaną częstością (wcześniej była 2,5× za wysoka).
* **Satelita widzi ok. 4% pożarów lasów z ewidencji GUS**, ale dobrze oddaje zmienność między latami (korelacja rang 0,80). Według GUS wyładowania to poniżej 1% przyczyn, a podpalenia ponad jedną trzecią.
* Sentinel-2 potwierdza skalę Biebrzy: ok. 4 tys. ha spalenizny (dNBR ≥ 0,10) wobec 4,8 tys. ha śladu VIIRS i ~5,5 tys. ha według danych oficjalnych.

## Uruchomienie

Wymagania: Docker z Compose. Do zasilania danych lokalnie potrzebny jest Python 3.12 z `uv`, a do frontendu w trybie deweloperskim Node 20.

```bash
cp .env.example .env
```

```bash
make up
```

Polecenie startuje PostGIS, API (:8000), worker z harmonogramem i frontend (http://localhost:5173).

Pierwsze zasilenie bazy (ok. 4 GB pobrań, 1–3 h, głównie OSM i WorldCover):

```bash
make setup
```

```bash
make backfill
```

Krok `make backfill` wykonuje kolejno `reference`, `fires`, `weather`, `enrich` (GUS, BDL, NASA POWER, NDVI), `incidents`, `model`, `links`, `burned` (Sentinel-2) i `report`. Ocenę prognozy na archiwalnych prognozach pogody uruchamia `make skill` (pobieranie jest wolne, kilka godzin). Każdy można uruchomić osobno, np. `make incidents YEAR=2020`.

Potem worker utrzymuje dane na bieżąco. FIRMS NRT jest pobierany co 30 min. Pogoda, prognoza, ryzyko i wzbogacanie incydentów odświeżają się co 3 h, a zagrożenie IBL o 8:00 i 13:00. Jednorazowe odświeżenie: `make update`. Testy: `make test`.

Bez Dockera bazę wskazuje zmienna `DATABASE_URL`. API uruchamia `make api`, a UI w trybie deweloperskim `make web` (proxy `/api` → :8000).

### Zmienne środowiskowe (operacje)

| Zmienna | Znaczenie |
|---|---|
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_STARTTLS` | wysyłka alertów e-mail; bez `SMTP_HOST` alert jest zapisywany ze statusem `skipped_no_smtp` |
| `POZOGA_PUBLIC_URL` | adres UI używany w linkach w alertach (`…/#/incident/{id}`) |
| `POZOGA_READ_ONLY=1` | blokuje zapis uwag analityka i subskrypcji (instancja publiczna) |
| `POZOGA_ALLOW_PRIVATE_WEBHOOKS=1` | pozwala na webhooki w sieci prywatnej (domyślnie odrzucane, ochrona przed SSRF) |

Uwagi analityka i subskrypcje nie mają uwierzytelniania. Instancję z zapisem wystawiaj tylko w sieci wewnętrznej albo za proxy z logowaniem, a publicznie z `POZOGA_READ_ONLY=1`.

### Wersja demonstracyjna (Vercel, bez bazy)

`make static` zapisuje zrzut API (wybrane dni, okna 1–30 dni, cała analityka i obiekty ontologii) do `web/public/data/*.json`. Frontend zbudowany z `VITE_STATIC=1` czyta te pliki zamiast `/api/...` (reguła mapowania: `staticPath` w `web/src/api.ts` i `static_path` w `backend/pozoga/export_static.py`). Projekt Vercel wskazuje katalog `web`; konfiguracja jest w `web/vercel.json`. Wersja demo nie ma workera, więc dane się nie odświeżają. Aby je zaktualizować, uruchom `make static` przy działającej bazie i wypchnij zmiany.

### Klucz FIRMS (opcjonalny)

NASA publikuje roczne archiwum krajowe z opóźnieniem. Do tego czasu bieżący rok zasilają tylko pliki NRT z ostatnich 7 dni. Darmowy `FIRMS_MAP_KEY` (https://firms.modaps.eosdis.nasa.gov/api/map_key/) wpisany w `.env` pozwala uzupełnić lukę poleceniem `python -m pozoga.ingest.firms gap`.

## Źródła danych i licencje

| Źródło | Dane | Licencja / warunki |
|---|---|---|
| NASA FIRMS (VIIRS S-NPP, NOAA-20, NOAA-21; MODIS) | wykrycia ognia, FRP, `type` | otwarte dane NASA ESDIS; wymagane przypisanie |
| IMGW-PIB (danepubliczne.imgw.pl) | archiwum terminowe i bieżące synop | „Źródłem pochodzenia danych jest Instytut Meteorologii i Gospodarki Wodnej – Państwowy Instytut Badawczy”; dane przetworzone |
| NOAA ISD history | współrzędne stacji synoptycznych | domena publiczna |
| MET Norway (api.met.no) | prognoza pogody | CC BY 4.0 / NLOD |
| ESA WorldCover 2021 v200 | pokrycie terenu 10 m | CC BY 4.0, © ESA WorldCover project / Copernicus Sentinel |
| GUGiK PRG (WFS) | granice administracyjne, RDLP, nadleśnictwa, komendy PSP | zasób otwarty, Prawo geodezyjne i kartograficzne |
| OpenStreetMap | remizy, budynki, drogi, kolej | ODbL, © współtwórcy OpenStreetMap |
| IBL / traxelektronik.pl | dzienny stopień zagrożenia pożarowego lasów | dane publiczne; pobierane z umiarem, tylko w sezonie |
| EFFIS (JRC) | warstwa WMS FWI w UI | © European Union, EFFIS |
| CARTO basemap | podkład mapy | © CARTO, © OpenStreetMap |
| GUS, Bank Danych Lokalnych (API) | pożary lasów, upraw i nieużytków wg województw i przyczyn (dane PSP i LP) | otwarte dane publiczne, „Źródło: GUS” |
| Lasy Państwowe, Bank Danych o Lasach (WMS) | gatunek panujący, wiek, typ siedliskowy drzewostanów (próbka punktów) | dane publiczne BDL; pobierane z umiarem |
| NASA POWER (MERRA-2) | wilgotność gleby, opad, temperatura (siatka 0,5° × 0,625°) | NASA, bez ograniczeń; wymagane przypisanie |
| MODIS MOD13A1 przez Microsoft Planetary Computer | NDVI (16 dni, 500 m) | domena publiczna NASA LP DAAC |
| Sentinel-2 L2A (Element 84 Earth Search, AWS Open Data) | sceny do dNBR (B08, B12, SCL) | Copernicus Sentinel data, licencja otwarta ESA |
| Open-Meteo Previous Runs API | archiwalne prognozy pogody do oceny wyprzedzenia | CC BY 4.0, dane modeli NWP |

## Architektura

```
ingest (APScheduler) ──► PostGIS: hotspot · incident · grid_cell(H3 r6) · weather_daily · risk_daily · links …
                               │
          analytics (maska, klastry, FWI, ekspozycja) ── model (LightGBM, cechy z SQL)
                               │
                          FastAPI /api/* ──► React + MapLibre + deck.gl
```

Siatka analityczna to H3 rozdz. 6 (9 727 komórek, ok. 36 km²). Maska statyczna działa na rozdz. 8, a zabudowa WUI na rozdz. 9.

## Ograniczenia

* **Satelity nie widzą małych pożarów.** Próg wykrycia VIIRS to ok. 0,1–1 ha płomienia w bezchmurnym przelocie. Większość pożarów lasów w statystykach PSP (często poniżej 1 ha) jest niewidoczna, a pożary pod okapem drzew i przy zachmurzeniu są pomijane. Ślad incydentu to suma pikseli wykryć, a nie zmierzone pogorzelisko.
* **Model przewiduje wykrycie satelitarne**, a nie każdy pożar. Etykiety pochodzą tylko z VIIRS-SNPP, żeby nie mieszać zmian w konstelacji. Kalibracja jest dopasowana do lat 2024–2025; przy wyraźnej zmianie częstości pożarów trzeba ją odświeżyć (`make model`).
* **Nowe cechy v2 (BDL, gleba, NDVI) poprawiają ranking tylko nieznacznie.** Główną korzyścią v2 są skalibrowane prawdopodobieństwa i cechy znane z wyprzedzeniem. BDL to próbka punktów z lasów PGL LP; lasy prywatne mają mniej danych.
* **dNBR na terenach rolniczych jest niepewny** (żniwa i orka też obniżają NBR), a pod torfem i wodą zaniża spaleniznę.
* **Luki danych.** Archiwum FIRMS za 2026 nie jest jeszcze opublikowane (patrz klucz wyżej). Archiwum IMGW kończy się na ostatnim opublikowanym miesiącu, a dalej działa prognoza met.no. Zagrożenie IBL publikowane jest tylko w sezonie (III–X).
* **Pogoda punktowa.** Pogoda dnia i FWI pochodzą z najbliższej stacji synoptycznej IMGW (stacje górskie i morskie są wykluczone). Siatkową reanalizę (MERRA-2) wykorzystujemy tylko do stanu wolnozmiennego (gleba, opad 30 dni), bo nie ma dla niej prognozy.
* **„Las” w WorldCover** to każde zadrzewienie, więc udziały są wyższe niż oficjalna lesistość.
* **Maska przemysłu** jest heurystyczna. Kilka komórek z klasą „zabudowa” i pożarami co roku (np. Twardogóra) wymaga ręcznej weryfikacji; raport je wypisuje.
* **Scenariusz rozprzestrzeniania** jest poglądowy, nie operacyjny: jednorodne paliwo, stały wiatr, brak topografii i działań gaśniczych.
