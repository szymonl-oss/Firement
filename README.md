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
| **Pulpit obszaru** | Strona startowa na każdym szczeblu (kraj → województwo → komenda PSP → gmina): sytuacja jednym zdaniem, 5 zagrożeń × 72 h, do zrobienia, zagrożona infrastruktura, siły, pożary, tabela podjednostek. Wspólny obszar i tryb (stan rzeczywisty / ćwiczenie / odtworzenie) dla wszystkich widoków | `api/area.py`, `web/src/Pulpit.tsx`, `web/src/context.tsx` |
| **Delta** | Wspólny obraz sytuacji i rekomendacje wyprzedzające (72 h) dla pięciu zagrożeń: pożary, powodzie i podtopienia, wichury i burze, upał i susza, mróz, śnieg i oblodzenie. Rejestr sił i środków, czasy dojazdu po grafie drogowym, bilans sprzętu z propozycjami przesunięć, briefing (szablon lub opcjonalnie model językowy), scenariusze ćwiczebne | `delta/`, `web/src/Delta.tsx` |
| **Delta: skutki i obserwacje** | Model skutków (LightGBM: spodziewane interwencje PSP gmina × dzień, w silniku dla wichur), prognoza zespołowa ECMWF ENS z ECMWF Open Data (prawdopodobieństwo poziomów na siatce 0,25°), opad z radaru 24 h, próba modelu podtopień na gęstej sieci posterunków IMGW, zalew z satelity Sentinel-1 (Copernicus GFM) z potwierdzeniem hydrologicznym i zamykaniem dróg | `delta/impact.py`, `ingest/ecmwf_ens.py`, `ingest/ensemble.py`, `ingest/opad.py`, `ingest/radar.py`, `ingest/gfm.py`, `web/src/ImpactQuality.tsx` |
| **Opad obserwowany „na dziś”** | Posterunki telemetryczne IMGW co 10 min (~790, opad 10-min i poryw), radar kalibrowany na bieżąco do posterunków (mean-field bias z par godzinowych, ocena leave-one-station-out), korekta przy posterunkach, sumy 1 / 3 / 6 / 24 h; w dobie 0 silnika opad ≥ kryteriów IMGW i poryw zmierzony | `ingest/telemetry.py`, `ingest/radar.py`, `delta/observed.py` |
| **Praca na żywo z AI** | Dziennik akcji (zgłoszenia, dysponowanie zastępów z czasem dojazdu, etapy, meldunki tekstem) widoczny u wszystkich w ≤ 2 s; asystent AI z narzędziami tylko do odczytu, obserwator akcji, odczyt meldunków, szkic meldunku dla przełożonych, @AI w wątkach i streszczenie zmiany. **AI tylko proponuje — decyduje człowiek.** W demo: ćwiczenie z nagranym przebiegiem | `live.py`, `ai/`, `api/live.py`, `api/ai.py`, `web/src/live/` |
| **Rój agentów AI** | 12 agentów na wspólnej tablicy faktów (Prognosta, Woda, Optymalizator sił MILP, Krytyk + dotychczasowe moduły jako agenci): podpis agenta na każdej propozycji, priorytety (życie > bezpieczeństwo ratowników > rozwój zdarzenia > logistyka > dokumentacja), autopilot niskiego ryzyka z „Cofnij”, poziom na agenta; widok KDR na tablet i telefon | `swarm/`, `api/swarm.py`, `web/src/live/Swarm.tsx`, `web/src/live/Kdr.tsx` |
| **Praca zespołowa** | Przydział zadań (rekomendacji) do kont, komentarze z @wzmiankami, zdarzenia na żywo (SSE: dzwonek, toasty), widok Sztab z tablicą zadań i obecnością, przekazanie dyżuru z raportem zmiany i potwierdzeniem przejęcia | `team.py`, `api/team.py`, `web/src/team.tsx`, `web/src/Sztab.tsx` |
| **Konta, role i dziennik zmian** | Logowanie (argon2id, sesja w ciasteczku HttpOnly, CSRF), role admin / dyżurny / analityk / obserwator z obszarem konta, podpis decyzji z konta, dziennik zmian spięty łańcuchem sha256 | `auth.py`, `api/auth.py`, `web/src/auth.tsx`, `web/src/Journal.tsx` |
| **Infrastruktura** | Techniczny podgląd Polski z OSM: 39 rodzajów obiektów w 10 sektorach (energetyka, paliwa i gaz, woda, drogi, kolej, lotniska i porty, górnictwo, ratownictwo i zdrowie, obiekty wrażliwe, łączność), obrysy dużych obiektów, krytyczność 1–3, położenie w strefie zalewowej ISOK, dojazd PSP, zagrożenia Delta w miejscu obiektu. Rekomendacje Delta „ochrona infrastruktury” | `ingest/infra.py`, `delta/infra_exposure.py`, `api/infra.py`, `web/src/Infra.tsx` |
| **Porządek informacji** | „Do decyzji”: sytuacja w 3 zdaniach i najwyżej 5 decyzji z gotowym zaleceniem, pakiety propozycji AI; mapa na pierwszym planie (zwinięte panele, menu „Mapa ▾”, jednostki tylko przy zdarzeniu); lista „Teraz” (działaj / obserwuj / tło) z jawnym powodem przy każdej pozycji, profile widoku wg roli i szczebla (dyżurny KP, KW, KCKRiOL, prewencja, analityk), legenda mapy „Co widzisz” (pokazane / ukryte / dlaczego), fokus obszaru, tryb akcji, stan źródeł danych; obrysy dużych obiektów (jeziora, lotniska, elektrownie, kopalnie, Seveso) | `attention.py`, `sources.py`, `web/src/attention.ts`, `web/src/Teraz.tsx`, `web/src/Decyzje.tsx`, `web/src/profile.ts`, `web/src/map/Legend.tsx` |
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
| `POZOGA_AUTH` | `1` (domyślnie): logowanie wymagane do odczytu i zapisu, zapisy sprawdzają rolę i obszar konta; `0`: tryb deweloperski bez kont (używa go też eksport demo) |
| `POZOGA_READ_ONLY=1` | blokuje wszystkie zapisy (instancja publiczna) |
| `POZOGA_LLM_PROVIDER`, `POZOGA_LLM_MODEL`, `ANTHROPIC_API_KEY` | briefing Delta: `template` (domyślnie) albo `anthropic`; klucz opcjonalny |
| `POZOGA_AI_PROVIDER`, `POZOGA_AI_MODEL`, `POZOGA_AI_DAILY_LIMIT` | asystent AI pracy na żywo: `offline` (domyślnie, reguły bez modelu) albo `anthropic` (Claude, `claude-opus-5-5`); limit wywołań na dobę (300) |
| `POZOGA_AI_OBSERVER=api` | obserwator akcji w procesie API, gdy nie działa worker z harmonogramem |
| `POZOGA_ALLOW_PRIVATE_WEBHOOKS=1` | pozwala na webhooki w sieci prywatnej (domyślnie odrzucane, ochrona przed SSRF) |

### Konta, role i dziennik zmian

Konta zakłada administrator — nie ma samorejestracji:

```bash
cd backend && python -m pozoga.auth add-user dyz.opole --role dyzurny --name "kpt. Jan Nowak" --unit "SK KW PSP Opole" --area woj:16
python -m pozoga.auth passwd dyz.opole      # hasło w prompcie (≥ 10 znaków) albo --password-stdin
python -m pozoga.auth list | disable LOGIN | enable LOGIN | verify-audit
```

| rola | może |
|---|---|
| `admin` | wszystko, konta (widok „Dziennik zmian” → „Konta”), cały kraj |
| `dyzurny` | status i podpis rekomendacji, przydział zadań, przekazanie i przejęcie dyżuru, siły i środki, przeliczenie Delty, komentarze, uwagi, subskrypcje — w obszarze konta; dziennik zmian swojego obszaru |
| `analityk` | komentarze do zadań, uwagi analityka (maska, etykiety), subskrypcje; bez podpisu decyzji i przydziału |
| `prewencja` | karty obiektów i czynności kontrolno-rozpoznawcze w obszarze konta, asystent AI; poza tym odczyt |
| `obserwator` | tylko odczyt |

* **Obszar konta** (`pl`, `woj:…`, `kppsp:…`) ogranicza zapisy: rekomendację podpisuje konto, którego obszar obejmuje jednostkę rekomendacji (hierarchia z `/api/area`). Inne obszary można przeglądać — z paskiem „poza obszarem konta, tylko odczyt”.
* **Sesja**: losowy token w ciasteczku `HttpOnly`, `SameSite=Strict` (`Secure` za HTTPS), w bazie tylko jego skrót sha256; wygasa po 12 h bezczynności. Zapisy wymagają nagłówka `X-Pozoga-CSRF` zgodnego z ciasteczkiem. Po 5 nieudanych próbach logowania na login w 15 min kolejne są odrzucane.
* **Podpis decyzji** bierze imię, stopień i jednostkę z konta (`delta_reco_log.user_id`), nie z formularza.
* **Dziennik zmian** (`audit_log`, widok „Dziennik zmian” w menu konta): każda decyzja, zmiana sił i środków, uwaga, subskrypcja, zmiana konta i logowanie. Każdy wpis zawiera skrót sha256 poprzedniego, więc edycja lub usunięcie wpisu wstecz rozrywa łańcuch — `python -m pozoga.auth verify-audit` lub `/api/auth/audit/verify` wskazuje pierwszy naruszony wpis. Łańcuch wykrywa manipulację, ale nie chroni przed administratorem bazy, który przeliczy cały łańcuch — do tego potrzebny jest zewnętrzny zapis skrótów (np. codzienny wydruk ostatniego skrótu).

API: `POST /api/auth/login|logout`, `GET /api/auth/me`, `GET/POST /api/auth/users`, `PATCH /api/auth/users/{login}`, `GET /api/auth/audit?object_type=&login=&since=`, `GET /api/auth/audit/verify`.

Wersja demonstracyjna nie ma logowania („Gość · tylko odczyt”); jej „Dziennik zmian”, Sztab i dzwonek pokazują przykładową aktywność kont demo (`python -m pozoga.demo_activity`, przez prawdziwe API — także w codziennym potoku demo).

### Wersja demonstracyjna (Vercel, bez bazy) — odświeżana codziennie

`make static` zapisuje zrzut API (wybrane dni, okna 1–30 dni, cała analityka i obiekty ontologii) do `web/public/data/*.json`. Frontend zbudowany z `VITE_STATIC=1` czyta te pliki zamiast `/api/...` (reguła mapowania: `staticPath` w `web/src/api.ts` i `static_path` w `backend/pozoga/export_static.py`). Projekt Vercel wskazuje katalog `web`; konfiguracja jest w `web/vercel.json`.

**Potok `demo-daily`** (`.github/workflows/demo-daily.yml`, codziennie 08:47 UTC, ręcznie przez „Run workflow”):
1. **Baza z paczki referencyjnej.** Gałąź `demo-ref` (tylko dane, ~130 MB w częściach < 50 MB z sumami sha256) zawiera szczupły zrzut PostGIS: bez danych służących wyłącznie do trenowania modeli (NDVI, interwencje PSP, budynki r9, pełne `risk_daily`), bez kont i dziennika. Do tego ostatnie 30 dni ryzyka pożarowego i pliki modeli. Tworzy ją jednorazowo `python -m pozoga.demo_bundle ref DIR --pg "docker exec -i pozoga-db-1"` z pełnej instancji; potok odtwarza ją na usłudze `postgis/postgis:16-3.4` (~1 min).
2. **Stan narastający** (archiwum wydań, sumy dobowe radaru i telemetrii, ocena miesięczna) przechodzi między przebiegami jako asset `demo-state.dump`.
3. **Przebieg** `python -m pozoga.demo_daily`: ostrzeżenia i wodowskazy IMGW, prognoza punktowa Open-Meteo, GloFAS, ECMWF ENS, nowcasting, radar z 24 h, migawka telemetrii, GFM → silnik Delty (stan rzeczywisty i ćwiczenia) → aktywność kont demo.
4. **Eksport** `delta`, `forecast`, `areas` → **walidacja** (`demo_bundle validate`: wydanie z dziś, komórki z zagrożeniami, liczba plików). Przy błędzie nic nie jest publikowane i demo zostaje na poprzednim dniu.
5. **Publikacja**: `web/public/data` jako `demo-data-RRRR-MM-DD.tar.gz` w wydaniu `demo-data` (7 ostatnich), potem commit wskaźnika `web/demo-data.json` (data, adres, sha256) na `main`.
6. **Vercel**: commit uruchamia build; `web/scripts/fetch-demo-data.mjs` pobiera paczkę z adresu z wskaźnika (tylko wydanie `demo-data` tego repozytorium), sprawdza sha256 i podmienia `public/data`. Przy błędzie pobrania lub sumy zostają dane z repozytorium (rozpakowanie obok `public/`, podmiana z kopią); gdy po skrypcie brak `delta/meta.json`, build jest przerywany i Vercel zostawia poprzednie wdrożenie. Znacznik w nagłówku pokazuje datę danych, a przy danych starszych niż 36 h — „demo nieaktualne”.

Co się **nie** odświeża: ryzyko pożarowe z modelu, wykrycia FIRMS i incydenty (model i FIRMS wymagają pełnej instancji z kluczem — zostają ze zrzutu referencyjnego), a radar w demo jest niekalibrowany (telemetria to jedna migawka, bez sum godzinowych). Aktualizacja paczki referencyjnej: `demo_bundle ref` i wymuszone wypchnięcie gałęzi `demo-ref`. Potok uruchamia się też po zmianie pliku workflow lub `backend/pyproject.toml`. Szczupła instancja nie ma surowych paczek SYNOP, więc model skutków używa map kwantyli zapisanych przez pełną instancję (`models/impact_qmap.json`). Gdy zespół ECMWF nie daje nigdzie ≥ 10% szans na poziom umiarkowany (spokojna pogoda), warstwa „Szansa zagrożenia” jest pusta i mówi to notką.

### Klucz FIRMS (opcjonalny)

NASA publikuje roczne archiwum krajowe z opóźnieniem. Do tego czasu bieżący rok zasilają tylko pliki NRT z ostatnich 7 dni. Darmowy `FIRMS_MAP_KEY` (https://firms.modaps.eosdis.nasa.gov/api/map_key/) wpisany w `.env` pozwala uzupełnić lukę poleceniem `python -m pozoga.ingest.firms gap`.

## Jak korzystać — każdy szczebel

Na każdym szczeblu są dwa ekrany i jeden przycisk: **Pulpit** (co się dzieje, co zrobić, co się zmieniło), **Mapa** (zagrożenia, pożary i infrastruktura na jednej mapie, w tym samym momencie czasu) i **Meldunek** (druk / PDF jednym kliknięciem).

Pożoga otwiera się na Pulpicie wybranego obszaru. Przy pierwszej wizycie pyta „Gdzie pracujesz?”: kraj, województwo, komenda PSP albo gmina. Wybór zapamiętuje przeglądarka i niesie go adres (`#/pulpit/kppsp:1331814`), więc link wysłany koledze otwiera ten sam obraz. Nie ma logowania; wybór obszaru to wygoda, nie uprawnienia.

![Pulpit komendy PSP](reports/screens/pulpit_komenda.png)

**Pulpit odpowiada na trzy pytania dyżurnego.** Na górze jedno zdanie sytuacji („Powodzie i podtopienia: wysokie od dziś”), powód z dowodem (wodowskaz, ostrzeżenie IMGW) i liczba ludzi w strefie; kafle tylko dla zjawisk ≥ umiarkowane, a reszta jednym wierszem „W normie: …”. Pod spodem trzy kolumny: **Co się zmieniło** (od wydania albo od mojej wizyty), **Do zrobienia** (trzy najważniejsze zadania + link do wszystkich) i **Kto to robi** (wykonawcy zadań, liczba zadań bez wykonawcy, ostatnie przekazanie dyżuru). Szczegóły (mapa obszaru, podjednostki, ostrzeżenia, siły, infrastruktura) są niżej; „Jak czytać pulpit” ze słowniczkiem pojęć — w stopce.

**Pulpit wg szczebla.** Te same karty, inna kolejność: kraj i województwo zaczynają od mini-mapy i tabeli podjednostek (porównanie), komenda — od zadań, ostrzeżeń i sił, gmina — od obowiązujących ostrzeżeń IMGW i wodowskazów, jednostek z czasem dojazdu i obiektów wrażliwych (szpitale z SOR, DPS, szkoły, przedszkola — z flagą „strefa Q 1%” / „zagrożenie ≥ wysokie”). Klik w komórkę mini-mapy otwiera pulpit szczebla niżej.

![Pulpit gminy](reports/screens/pulpit_gmina.png)

**Co się zmieniło.** Przeglądarka zapamiętuje migawkę pulpitu (poziomy zagrożeń, otwarte zadania, pożary, wodowskazy powyżej ostrzegawczego, poziomy podjednostek) i przy następnej wizycie pokazuje pasek „Od Twojej ostatniej wizyty: ▲ powodzie umiarkowane → bardzo wysokie · 1 nowe zadanie · 6 wodowskazów powyżej stanu ostrzegawczego…”; każdy element prowadzi we właściwe miejsce. „Oznacz jako przejrzane” ustawia nowy punkt odniesienia. Zmiany liczone są od ostatniej wizyty na tym urządzeniu, nie od wydania dla wszystkich (bez kont).

**Jedna scalona mapa** (zakładka **Mapa**, `#/mapa`). Zagrożenia, pożary i infrastruktura są na jednej mapie naraz. Domyślnie mapa pokazuje tylko to, co wymaga decyzji (zestaw **Przegląd**): poziom zagrożenia **od wysokiego w górę**, zadania, ostrzeżenia IMGW i **zagrożoną infrastrukturę** (obiekty w komórkach z zagrożeniem ≥ wysokie — kolor = sektor, obwódka = poziom). Poziom umiarkowany, który zimą potrafi pokryć pół kraju (mróz, oblodzenie), jest schowany i zastąpiony jednym paskiem nad mapą („Poziom umiarkowany (mróz, powódź): 2604 komórek — ukryte… **Pokaż**”); ten sam próg obowiązuje na mini-mapie Pulpitu. Zestawy warstw jednym kliknięciem: **Przegląd · Powódź** (wodowskazy, opad obserwowany, zalew z satelity, ISOK) **· Wichura i burze** (radar) **· Pożary** (ryzyko z modelu, incydenty, wykrycia) **· Siły** (PSP, OSP, punkty wody); zestaw ustawia też filtr zjawiska. Wodowskazy w stanie normalnym pojawiają się dopiero po przybliżeniu — w skali kraju widać tylko te ponad stanem ostrzegawczym. Opisy warstw są schowane pod „ⓘ jak czytać”, a notki nad mapą mają jedną linijkę (szczegóły w podpowiedzi). Pełne sektory infrastruktury z OSM, ryzyko pożaru z modelu, wykrycia satelitarne, FWI, OSP, punkty wody i granice dokłada się w lewym panelu warstw (wybór zapamiętuje przeglądarka). Prawy panel jest zawsze w tym samym miejscu: zaznaczony obiekt (komórka, jednostka, obiekt infrastruktury, pożar) albo zakładki **Zadania · Ostrzeżenia · Pożary · Obiekty · Siły · Briefing · Dziennik**. Nad mapą pasek stanu obszaru — liczniki zadań, pożarów i zagrożonych obiektów otwierają właściwą zakładkę — i przycisk Meldunek. Stare adresy (`#/zagrozenia`, `#/pozary`, `#/infra`, `#/delta?rec=…`, `#/infra?obj=…`, `#/incident/…`) otwierają tę samą mapę z odpowiednią zakładką panelu. Na telefonie panele są arkuszami od dołu.

**Kolory = pilność.** Jedna skala w całej aplikacji (mapa, pulpit, meldunek, ryzyko pożaru): **umiarkowane — żółty, wysokie — pomarańczowy, bardzo wysokie — czerwony**; „niskie” jest szare i na mapie w ogóle nie jest zaznaczane, więc kolor widać tylko tam, gdzie potrzebna jest uwaga lub pomoc. Rozróżnialność kolorów sprawdzona także dla daltonizmu. Odcienie poziomów są zbliżone do skali ostrzeżeń IMGW / MeteoAlarm (żółty `#f5c518`, pomarańczowy `#ef7d16`, czerwony `#d7263d`); ponieważ żółty ma słaby kontrast z jasnym tłem, każdy poziom ma też słowo i ciemniejszą krawędź znacznika — kolor nigdy nie niesie informacji sam. Akcent interfejsu (przyciski, wybór, linki) jest granatowy, a ćwiczenia — fioletowe, żeby nic nie udawało zagrożenia. Klasy ryzyka pożaru mają te same nazwy co poziomy zagrożeń (klasa k = poziom k).

![Mapa sytuacyjna](reports/screens/mapa_sytuacyjna.png)

**Jedna oś czasu** (na dole mapy, w adresie jako `t=`): „najbliższe 12 h” (godzina po godzinie, tylko stan rzeczywisty), „dziś · +24 · +48 · +72 h” (siatka zagrożeń Delty i prognoza ryzyka pożaru na ten sam dzień), „historia…” (dowolny dzień z archiwum: pożary, wykrycia, ryzyko). **Tryb** (w menu konta, prawy górny róg): stan rzeczywisty, ćwiczenie (dane syntetyczne), odtworzenie powodzi IX 2024 (suwak dnia wydania na osi czasu) albo odtworzenia pożarowe (Biebrza IV 2020, susza VII 2022, wiosna 2025 — ustawiają dzień, okno i kamerę). Ćwiczenie i odtworzenie są zawsze oznaczone paskiem, a w meldunku ramką.

**Wygląd i obsługa.** Domyślnie jasny motyw „dzień” (papier i tusz — czytelny na rzutniku w sali odpraw i na wydruku); motyw „noc” na dyżur nocny przełącza się w menu konta i jest zapamiętywany (bez wyboru — zgodnie z ustawieniem systemu). Mapa zmienia wtedy podkład (CARTO Positron / Dark Matter). Krój IBM Plex Sans (polskie znaki, cyfry tabelaryczne), własne ikony SVG zamiast emoji (te same na każdym systemie). Nagłówek ma tylko: zakładki, obszar (klik — wybór obszaru, gwiazdka — mój obszar), znacznik demo, **wyszukiwarkę** (`Ctrl K` albo `/` — gminy, komendy, województwa, zadania; strzałki i Enter), dzwonek i **menu konta** (tryb pracy, motyw, dziennik zmian, wylogowanie). Na telefonie zakładki są dolną belką. Nazwy komend skracane w listach (`KP PSP w Bytowie`, pełna nazwa w podpowiedzi). Teksty kontrastu ≥ 4,5:1 w obu motywach, widoczny fokus klawiatury, wszystkie przyciski z nazwą dostępną dla czytnika ekranu.

| Kto | Typowy przebieg |
|---|---|
| **KG PSP / kraj** | Pulpit Polski: mini-mapa i województwa od najbardziej zagrożonego → klik w województwo. Tryb „Ćwiczenie” przełącza cały system na dane syntetyczne. |
| **KW PSP / wojewoda** | Pulpit województwa: komendy od najbardziej zagrożonej, zadania regionalne (gotowość, przesunięcia sprzętu), ostrzeżenia i wodowskazy w województwie. Meldunek zawężony do województwa. |
| **KP/KM PSP** | Pulpit komendy: zadania własne i z poziomu KW, ostrzeżenia, siły i czasy dojazdu, zagrożona infrastruktura i obiekty wrażliwe, gminy. Status zadania (przyjęte / zrealizowane) trafia do dziennika decyzji. „Powiadamiaj mnie” zapisuje webhook lub e-mail. |
| **Gmina (wójt, burmistrz, OSP)** | Pulpit gminy: obowiązujące ostrzeżenia i wodowskazy w okolicy, OSP i JRG z dojazdem, szpitale / DPS / szkoły na terenie gminy, wycinek zadań komendy, linki do IMGW, RCB i hydroportalu ISOK. |

API pulpitu: `GET /api/area/{id}?scenario=` (id: `pl`, `woj:02`, `kppsp:…`, `gmi:…`; m.in. `status`, `hazards`, `recommendations` z `open_ids`, `warnings`, `hydro`, `vulnerable`, `forces`, `fires`), `GET /api/area/{id}/children`, `GET /api/area?q=&level=` (wyszukiwarka obszarów), `GET /api/area/at/{h3}` (gmina, komenda i województwo komórki). Zakres obszaru przyjmują też `/api/delta/recommendations?scope=`, `/api/delta/briefing?scope=` i `/api/infra/exposure?scope=&scenario=`. W demo (Vercel) pulpity kraju, województw i komend są dla stanu rzeczywistego i obu ćwiczeń, gmin — dla stanu rzeczywistego, a odtworzenie powodzi — dla kraju i województw; listy zawęża przeglądarka tymi samymi regułami co serwer. Krajowe wskaźniki pożarowe (dawny pasek nad mapą pożarów) są w Analityce; historyczny raport jednostki — „Analiza historyczna obszaru” w stopce Pulpitu.

## Delta: wspólny obraz sytuacji i rekomendacje wyprzedzające

Delta to silnik zagrożeń i rekomendacji, którego wynik widać na mapie (`#/mapa`; stare adresy `#/delta?rec=…` działają): wszystkie żywioły na dziś i kolejne 72 h oraz to, co z tego wynika dla sił i środków.

![Delta: ćwiczenie „Orkan”](reports/screens/delta_orkan.png)

**Zagrożenia** liczone są na siatce H3 r6 dla dni 0–3. Każda komórka dostaje poziom 0–4 (brak, niskie, umiarkowane, wysokie, bardzo wysokie) **z listą powodów**, które UI pokazuje przy komórce. Progi są jawne, w `backend/pozoga/delta/engine.py`:

| Zagrożenie | Źródła i progi (poziomy 1/2/3/4) |
|---|---|
| Pożary przyrodnicze | klasa ryzyka z modelu (skalibrowane P wykrycia, `risk_daily`) |
| Powodzie i podtopienia | prognoza przepływu GloFAS (Q5 → umiarkowane, Q20 → wysokie; trend koryguje stan wodowskazu, niżej); wodowskazy IMGW: ≥ 80% stanu ostrzegawczego / ≥ 90% i rośnie albo wzrost > 30 cm na dobę / stan ostrzegawczy / alarmowy, rozchodzone po strefach zalewowych ISOK (niżej); opad 12/17/33/80 mm na dobę (eksperckie 20/30/50/80) w komórkach ze strefą ISOK, zabudową > 10% lub wodą/mokradłami; ostrzeżenia hydro IMGW |
| Wichury i burze | porywy 48/55/80/110 km/h (eksperckie 55/70/90/110), komórki burzowe z radaru IMGW (≥ 45 dBZ umiarkowane, ≥ 55 dBZ wysokie), burze (kody WMO 95, 96, 99; z gradem: wysokie), ostrzeżenia meteo IMGW |
| Upał i susza | Tmax 30/33/35/37 °C, ostrzeżenia o upale i suszy hydrologicznej |
| Mróz, śnieg i oblodzenie | trzy mechanizmy: **mróz** — Tmin −10/−15/−20/−25 °C (umiarkowane −15 °C potwierdzone na skutkach); **śnieg** — 4/6/12/30 cm na dobę (eksperckie 5/10/20/30); **gołoledź** — kod „opady marznące” w prognozie: niskie, z opadem ≥ 3 mm umiarkowane (dawniej zawsze umiarkowane); ostrzeżenia IMGW (1. stopień tylko z potwierdzeniem w prognozie, niżej) |

Progi porywów, opadu i śniegu dla poziomów umiarkowane/wysokie są **skalibrowane na interwencjach PSP** (niżej); tabela pokazuje wartości po kalibracji, w nawiasie progi eksperckie. Ostrzeżenie IMGW stopnia 1/2/3 podnosi poziom w swoim obszarze (powiat lub województwo) do odpowiednio 2/3/4. Wyjątek: **zimowe ostrzeżenie 1. stopnia** (opady marznące, oblodzenie, śnieg, zawieje, mróz) daje „umiarkowane” tylko w komórkach, w których prognoza pokazuje ten sam mechanizm co najmniej na poziomie „niskie” (szansa ≥ 10% w prognozie zespołowej albo wartość ponad próg „niskie”); w pozostałych — „niskie” z powodem „… (st. 1) — bez potwierdzenia w prognozie”. Ostrzeżenie zostaje na liście i w warstwie ostrzeżeń. Mgła i przymrozki nie mają zjawiska w silniku: są na liście ostrzeżeń, ale nie malują mapy.

**Zima: trzy mechanizmy.** Zjawisko „mróz, śnieg i oblodzenie” ma w każdym powodzie rozpoznany mechanizm — **gołoledź**, **śnieg** albo **mróz** (`engine.cold_mech`). Kafel na Pulpicie i panel komórki nazywają mechanizm („Gołoledź: umiarkowane od dziś”), a zadania mają tytuł, działania i bilans sprzętu właściwe dla mechanizmu dominującego w strefie:
* gołoledź — gotowość SLRt do zdarzeń drogowych, uzgodnienie z GDDKiA / ZDW / ZDP posypywania odcinków o dużym ruchu, liczba km autostrad i dróg ekspresowych w strefie (OSM);
* śnieg — kontrola obciążenia dachów hal z nadzorem budowlanym, piły do drzew łamanych pod śniegiem, odśnieżenie dojazdów do remiz, szpitali i DPS;
* mróz — z gminą i OPS: noclegownie, ogrzewalnie, osoby w pustostanach; komunikat o czadzie i sadzy; agregaty i nagrzewnice dla DPS i szpitali; przy ≥ 3 dobach z Tmin ≤ −5 °C — gotowość ratownictwa lodowego.

Scalanie w województwie łączy tylko zadania z tym samym mechanizmem („Podnieś gotowość: gołoledź — umiarkowane w 9 powiatach”). Zimą „luka pokrycia” powstaje dopiero przy poziomie wysokim: długi dojazd przy rozległym, umiarkowanym mrozie nie wymaga decyzji.

**Strefy zalewowe ISOK.** Mapy zagrożenia powodziowego Wód Polskich (ISOK, usługa INSPIRE `NZ.Fluvial`) dają zasięg wód Q 10% (raz na 10 lat), Q 1% (raz na 100 lat) i Q 0,2% (raz na 500 lat). Usługa WFS jest zbyt ciężka (50 obiektów to 56 MB), więc `ingest/isok.py` rasteryzuje warstwę przez WMS `GetMap` z własnym stylem SLD (wypełnienie wg scenariusza, EPSG:2180, kafle 2048 px po 10 m) i próbkuje ją w punktach zabudowy (1 mln komórek H3 r9). Wynik w `grid_cell`: budynki w strefach Q 10% / Q 1% / Q 0,2% i powierzchnia strefy Q 1% w komórce. W kraju to 4,6 tys. komórek r6 ze strefą i ok. 337 tys. budynków w Q 1% (Kłodzko: ~650 budynków w Q 1% w jednej komórce).

Jak ISOK zmienia silnik:
* Stan ostrzegawczy lub alarmowy wodowskazu przenosi się na komórki ze strefą Q 1% w promieniu 3 komórek (~20 km), z powodem „strefa zalewowa ISOK Q 10%/Q 1%: ~N bud.”. Komórki bez strefy dostają poziom niższy i tylko w najbliższym sąsiedztwie. Bez danych ISOK działa dawne przybliżenie (wodowskaz i sąsiedzi, ~10 km).
* Ekspozycja i priorytet rekomendacji powodziowych liczone są z budynków w strefie (a nie wszystkich budynków komórki). Dowody pokazują `budynki_w_strefie_ISOK_Q10` i `_Q1`.
* W UI: warstwa „Strefy zalewowe ISOK (Q 1%)”. Przy dużym oddaleniu to heksagony z tego zestawienia, przy powiększeniu ≥ 12 to podgląd WMS ISOK na żywo.

Ograniczenie: mapy MZP obejmują rzeki wyznaczone w planach zarządzania ryzykiem, a nie wszystkie cieki. Poza nimi działa przybliżenie z wodowskazów i opadów.

**Rekomendacje** to deterministyczne reguły, a nie czarna skrzynka. Każda ma uzasadnienie (powody) i dowody (liczba budynków, komórek, wodowskazów, czasy dojazdu):

* **Gotowość:** dla komendy powiatowej PSP przy zagrożeniu ≥ umiarkowanym, z listą działań właściwych dla żywiołu. Poziom umiarkowany w ≥ 3 komendach województwa (wysoki: w ≥ 6) scala się w jedną rekomendację dla KW PSP. Poziom bardzo wysoki nie jest nigdy scalany.
* **Sprzęt:** porównanie zapotrzebowania (np. wichura: 4 × PIL, SLRt, agregat; powódź: 2 × PNP, łódź) ze sprzętem jednostek gotowych w zasięgu 30 min. Brak jest uzupełniany **propozycją przesunięcia z odwodów** (do 90 min) z rejonów bez zagrożenia. Przydział liczy jedno zadanie optymalizacyjne dla całego kraju (MILP, `delta/optimize.py`, HiGHS przez SciPy): najpierw pokryć jak najwięcej braków, potem minimalny łączny czas dojazdu. Każda jednostka jedzie najwyżej do jednej strefy, a w każdej komendzie macierzystej zostaje co najmniej jedna gotowa jednostka PSP. Wcześniejsza heurystyka „najbliższa wolna” potrafiła proponować tę samą jednostkę do kilku stref. Brak, którego nie da się pokryć, trafia do akcji „odwody wojewódzkie/centralne”.
* **Luka pokrycia:** komórki w strefie zagrożenia z dojazdem PSP powyżej 20 min i OSP powyżej 15 min (zimą tylko przy poziomie ≥ wysokie).
* **Woda:** komórki leśne bez hydrantów i punktów czerpania przy zagrożeniu pożarowym ≥ umiarkowanym.

Priorytet zależy od poziomu, liczby budynków i rozległości strefy. Ranking w UI jest numerowany i powiązany z mapą.

**Siły i środki.** Rejestr `ops_unit` / `ops_equipment` obsługuje edycję w UI, zmianę statusu (gotowa, w akcji, ograniczona, wyłączona) i import CSV:

```
id;name;kind;lat;lon;ksrg;staff_ready;status;GBA;GCBA;SCD;SLRt;SRw;PNP;PIL;AGR;ZBW
```

Przecinek dziesiętny jest akceptowany. Raport zwraca błędy per wiersz. Początkowo rejestr zawiera **dane przykładowe** wygenerowane deterministycznie dla 8,6 tys. remiz z OSM (flaga `sample=true`), oznaczone w UI. Czasy dojazdu liczone są algorytmem Dijkstry po grafie drogowym OSM w siatce H3 r8, z prędkościami wg klasy drogi i czasem wyjazdu (PSP 2 min, OSP 7 min). Wynik: mediana dojazdu PSP 10,9 min, 977 komórek powyżej 20 min.

**Model językowy (opcjonalny).** Silnik nie używa modelu do decyzji ani priorytetów. Model może jedynie zredagować briefing z gotowych danych. Domyślnie `POZOGA_LLM_PROVIDER=template` daje briefing z szablonu, bez sieci. Ustawienie `anthropic` (wymaga `ANTHROPIC_API_KEY` i `pip install anthropic`) wysyła do API wyłącznie zagregowany kontekst: zagrożenia, ostrzeżenia i 15 pierwszych rekomendacji, bez danych osobowych. Każdy błąd dostawcy wraca do szablonu. Własnego dostawcę dodaje `llm.register()`.

**Ćwiczenia.** Scenariusze „Orkan — pas północny” i „Wezbranie — dorzecze Odry” nakładają syntetyczną prognozę, stany wód i ostrzeżenia w pamięci, bez zmiany tabel źródłowych. Wyniki są zapisywane osobno (kolumna `scenario`) i w UI oznaczone jako ĆWICZENIE. Służą do treningu i sprawdzenia rekomendacji, gdy sytuacja rzeczywista jest spokojna.

**Pętla decyzji.** Każdą rekomendację można oznaczyć jako przyjętą, odrzuconą lub zrealizowaną, z komentarzem i podpisem. Zapis trafia do dziennika `delta_reco_log`, który tylko przyjmuje nowe wpisy (pełna historia: kto, kiedy, dlaczego); zakładka „Dziennik” pokazuje go dla bieżącego trybu. Przeliczenie silnika nie kasuje statusów, bo identyfikator rekomendacji jest stały w obrębie dnia wydania. Karta podpowiada też decyzję z poprzedniego wydania dla tej samej komendy, zagrożenia i rodzaju („poprzednio: przyjęta”). Lista ma filtr statusu i licznik otwartych (nowe + przyjęte). Pierwsze 60 kart widać od razu, resztę po „Pokaż wszystkie”. Podpis to na razie wolny tekst, bo system nie ma jeszcze logowania.

**Alerty Delta.** Subskrypcja (e-mail lub webhook) dla województwa, powiatu, gminy albo komendy może mieć temat „rekomendacje Delta” z progiem poziomu (umiarkowane, wysokie, bardzo wysokie). Po każdym przeliczeniu (co godzinę) worker wysyła nowe rekomendacje ze stanu rzeczywistego (nigdy z ćwiczeń ani odtworzeń) z linkiem `#/mapa?rec=…`. Ta sama rekomendacja wraca najwcześniej po 3 dniach albo przy wzroście poziomu.

**Meldunek (druk / PDF).** Przycisk „Meldunek” na Pulpicie i w pasku stanu mapy składa stronę A4 dla bieżącego obszaru, trybu i wydania: sytuacja jednym zdaniem, zrzut mapy (MapLibre i deck.gl), tabela zagrożeń × dni (dziś…+72 h) w komórkach obszaru, ostrzeżenia i wodowskazy, 10 najważniejszych zadań ze statusami, zagrożona infrastruktura i obiekty wrażliwe, siły, pożary, podjednostki z zagrożeniem, tekst briefingu i miejsce na podpis. Ćwiczenie i odtworzenie oznacza ramka „nie stan rzeczywisty”. PDF zapisuje przeglądarka, bez biblioteki serwerowej.

**Odtworzenie: powódź IX 2024.** Tryb „Odtworzenie” liczy silnik dla każdego dnia wydania od 9 do 20 IX 2024 tak, jak działałby rano w danym dniu. Wejścia:
* prognozy z archiwum przebiegów modeli (Open-Meteo Previous Runs: dzień d0+k z przebiegu sprzed k dni);
* stany wód z poprzedniego dnia (archiwum dobowe IMGW `codz_2024.zip`, średnie dobowe);
* strefy ISOK;
* bez ostrzeżeń IMGW, bo ich archiwum nie jest otwarte.

![Delta: odtworzenie powodzi IX 2024, ocena wyprzedzenia](reports/screens/delta_powodz2024.png)

Suwak „wydanie” na osi czasu wybiera dzień wydania, a zakładka „Ocena” pokazuje wynik per komenda powiatowa PSP. Sygnał to pierwszy dzień wydania z poziomem powodziowym ≥ wysokie w 72 h. Obserwacja to pierwszy dzień ze średnim stanem dobowym ≥ alarmowy (lub ostrzegawczy) na wodowskazie w obszarze komendy.

Wynik:

| | |
|---|---|
| komendy z przekroczeniem stanu alarmowego | 52, w tym **51 z sygnałem nie później** niż przekroczenie |
| mediana wyprzedzenia | **3 dni** (Kłodzko: 4, Nysa: 4, Wrocław: 2) |
| wszystkie weryfikowalne komendy (121) | 64 trafienia, 6 spóźnień, 2 chybienia, **49 fałszywych alarmów** |

Fałszywe alarmy dotyczą głównie południowo-wschodniej Polski: ulewy z prognoz niżu Boris, bez przekroczenia stanów na wodowskazach.

Uczciwie o kalibracji: pierwsze przeliczenie (reguła opadowa tylko dla komórek z zabudową > 10% lub wodą) dało 49 z 52 przy 42 fałszywych alarmach, a dla Kłodzka sygnał dopiero w dniu przekroczenia. Komórka Kłodzka ma 8% zabudowy, więc prognozy 30–55 mm na dobę były odrzucane. Po dodaniu warunku „komórka ze strefą zalewową ISOK” wynik to 51 z 52, ale 49 fałszywych alarmów. Progi liczbowe nie były dopasowywane do wyniku.

**Backtest progów** (`delta/backtest.py`) porównuje prognozę z wyprzedzeniem 1–3 dni z reanalizą ERA5 w 56 węzłach, IX 2024 – II 2025, licząc POD, FAR i CSI dla progów ≥ umiarkowane i ≥ wysokie. Wyniki dla progu „wysokie” i wyprzedzenia 1 dnia:
* opad: POD 0,62, FAR 0,38;
* porywy: POD 0,12, FAR 0,78. ERA5 wygładza porywy, więc „obserwowanych” zdarzeń jest za mało i FAR jest zawyżony; mimo to próg porywów warto przejrzeć z IMGW.

Mrozu, śniegu i upału ≥ wysokie w tym okresie prawie nie było, więc dla nich backtest jest nierozstrzygający. To ocena prognozy i progów zjawisk, a nie skutków: otwartych danych o interwencjach PSP brak. Uruchomienie: `make delta-eval` (~15 min), wynik także w `reports/raport_polska.md`.

**Nowcasting 0–12 h.** Przycisk „0–12 h” w horyzoncie przełącza mapę na prognozę godzinową z suwakiem godzin. Źródło to Open-Meteo `icon_seamless`: ICON-D2 (~2 km, przebiegi co 3 h) tam, gdzie sięga jego domena (Polska mniej więcej na zachód od 20° E), a dalej ICON-EU (~7 km). Węzły leżą co 0,33° (434 węzły, `POZOGA_NOWCAST_STEP`), a każda komórka bierze wartości z najbliższego węzła. Odświeżanie co 3 h (`ingest/nowcast.py`, ok. 3,5 tys. wywołań API na dobę). Progi godzinowe (`delta/nowcast.py`):

| Zjawisko | Progi poziomów | Uwagi |
|---|---|---|
| porywy | jak w prognozie dobowej | |
| burza (kod WMO) | 95 → umiarkowane; 96/99 (grad) → wysokie | |
| potencjał wyładowań LPI | 0,5 / 2 / 5 / 10 J/kg | tylko ICON-D2; bez silnych porywów najwyżej wysokie |
| CAPE | 1000 / 2000 J/kg | najwyżej umiarkowane, bo to potencjał, a nie burza |
| nawalny opad | 10 / 20 / 30 / 50 mm/h | komórki ze strefą ISOK, zabudową lub wodą |

Komendy z poziomem ≥ wysokie w 12 h trafiają na listę „Najbliższe godziny” z pierwszą godziną, szczytem, powodami i działaniami.

Ograniczenia nowcastu:
* To model próbkowany co ~30 km, a nie radar. Pojedyncze komórki burzowe między węzłami mogą umknąć.
* Na wschodzie brak LPI (ICON-EU go nie liczy).
* Obserwowanych wyładowań nie dodajemy (brak otwartego źródła z odpowiednią licencją). Radar IMGW poprawia 0–2 h (sekcja niżej), ale lista produktów IMGW bywa opóźniona o kilka godzin — wtedy warstwa jest wyszarzona, a poziomy pochodzą tylko z modelu.
* **Licencja:** darmowe API Open-Meteo jest tylko do użytku niekomercyjnego. Użycie operacyjne wymaga planu komercyjnego (`POZOGA_OPENMETEO_KEY` przełącza na `customer-api.open-meteo.com`) albo własnego strumienia IMGW lub DWD.

API: `/api/delta/nowcast/meta` (godziny, przebieg, rekomendacje), `/api/delta/nowcast?h=0..12`, `/api/delta/nowcast/cell/{h3}`.

**Uruchomienie:** `make delta` (graf drogowy, dojazdy, rejestr przykładowy, dane IMGW i Open-Meteo, silnik). Worker odświeża zagrożenia i rekomendacje co godzinę, a dojazdy raz w tygodniu.

API: `/api/delta/meta|summary|hazards?k=|cell/{h3}|recommendations|warnings|hydro|units|points|briefing`, każdy z opcjonalnym `?scenario=` (ćwiczenie albo wydanie odtworzenia `powodz2024@2024-09-13`). Do tego `/api/delta/floodzones`, `/api/delta/eval?scenario=powodz2024`, `/api/delta/journal` i `/api/delta/recommendations/{id}/log`. Zapis (`PUT/DELETE /units/{id}`, `POST /units/{id}/status`, `POST /units/import`, `POST /recommendations/{id}/status`, `POST /run`) jest blokowany przez `POZOGA_READ_ONLY=1`.

## Delta: jakość prognozy, archiwum i nowe źródła

![Analityka: progi skalibrowane na interwencjach PSP i archiwum wydań](reports/screens/delta_quality.png)

**Kalibracja progów na interwencjach PSP** (`delta/calibrate.py`, `make delta-calibrate`). Źródłem skutków są meldunki KSRG o zdarzeniach (dane.gov.pl, „informacja o zdarzeniach”, 2021–2025, 2,19 mln wierszy po agregacji do gmina × doba × rodzaj; `ingest/psp_izz.py`). Każda gmina należy do najbliższej stacji synoptycznej IMGW, więc dla 56 stacji powstaje seria: pomiar stacji (poryw maks., opad dobowy, przyrost pokrywy śnieżnej) i liczba interwencji na 100 tys. mieszkańców (silne wiatry, opady i podtopienia, śnieg). Zdarzenie „umiarkowane” to ≥ 2, „wysokie” ≥ 10 interwencji na 100 tys. na dobę. Próg wybierany jest tak, by CSI było największe, a następnie przeniesiony na skalę prognozy modelu dopasowaniem kwantyli (stacja mierzy punkt, prognoza to średnia z węzła ~50 km, więc porywy w prognozie są niższe). Wynik w `delta/thresholds.json`, który silnik wczytuje przy starcie (bez pliku: progi eksperckie).

| zmienna, poziom | próg ekspercki → skalibrowany | CSI przed → po | POD · FAR po |
|---|---|---|---|
| poryw, umiarkowane | 70 → 55 km/h | 0,21 → 0,27 | 0,47 · 0,61 |
| poryw, wysokie | 90 → 80 km/h | 0,16 → 0,24 | 0,38 · 0,61 |
| opad dobowy, umiarkowane | 30 → 17 mm | 0,12 → 0,20 | 0,30 · 0,64 |
| opad dobowy, wysokie | 50 → 33 mm | 0,10 → 0,17 | 0,35 · 0,75 |
| świeży śnieg, umiarkowane | 10 → 6 cm | 0,15 → 0,18 | 0,31 · 0,70 |
| świeży śnieg, wysokie | 20 → 12 cm | 0,08 → 0,14 | 0,24 · 0,75 |

Niższe progi to więcej sygnałów: wykrywalność rośnie mniej więcej dwukrotnie, a fałszywe alarmy zostają wysokie, bo jeden punkt pomiarowy nie oddaje skutków w całym regionie. Upał nie ma kategorii w meldunkach, więc jego progi zostają eksperckie; poziom „bardzo wysokie” też (za mało zdarzeń). Mróz i gołoledź — niżej („Zima na skutkach”). Ta sama tabela PSP sprawdza **klasy ryzyka pożarowego**: od klasy bardzo niskiej do bardzo wysokiej odsetek powiato-dni z pożarem lasu rośnie monotonicznie (0,8% → 3,9% → 6,6% → 8,5% → 12,2%). Obie tabele są w Analityce.

**Zima na skutkach** (`delta/winter_eval.py`, uruchamiane z `calibrate.py`; karta „Zima: trafność” w Analityce). Meldunki KSRG mają więcej niż cztery rodzaje miejscowych zagrożeń, z których korzystaliśmy. Słownik ustaliliśmy z rozkładów kodu obiektu i przyczyny dla każdej flagi, bo opis zbioru go nie podaje. Na tej podstawie doszły cztery kategorie (2021–2025):

| kategoria (`kind`) | z meldunku | zdarzeń |
|---|---|---|
| `road` — zdarzenia drogowe | MZ, rodzaj 10 („drogowe”; 82% z obiektem 504 „samochody osobowe”) | 292 904 |
| `heating` — pożary od ogrzewania | pożar z przyczyną 13–20 (urządzenia ogrzewcze elektryczne, na paliwo stałe — w tym sadza w kominie — ciekłe i gazowe) | 71 232 |
| `co` — czad i gaz w mieszkaniach | MZ, rodzaj 5 („chemiczne”) w budynku mieszkalnym (obiekt 2xx) | 29 922 |
| `ice` — woda i lód zimą | MZ, rodzaj 13 („na wodzie”) w miesiącach XI–III | 9 339 |

Drogowe i pożary zdarzają się cały rok, dlatego skutkiem zimowym jest **nadwyżka ponad normę**: liczba zdarzeń w województwie tego dnia minus mediana dla województwa i miesiąca, na 100 tys. mieszkańców. Próg nadwyżki dobraliśmy tak, by dni „umiarkowane” i „wysokie” były tak samo częste jak dla śniegu (≥ 2 i ≥ 10 MZ śniegowych na 100 tys. — 1,2% i 0,2% województwo-dni). Gołoledź to zdarzenia drogowe, mróz — pożary od ogrzewania i czad, śnieg — MZ „opady śniegu”. Pogoda województwa pochodzi z depesz synoptycznych IMGW: średnia Tmin, udział stacji z gołoledzią (opad marznący albo lód na gruncie), średni opad, największy przyrost śniegu. Skala województwa nie jest przypadkowa: w obszarze jednej stacji zimowych zdarzeń jest kilka na dobę i sygnał ginie w szumie (CSI 0,02–0,06). W skali kraju jest wyraźny: przy średniej Tmin ≤ −10 °C pożarów od ogrzewania jest o 60% więcej, a wyjazdów do czadu o 67%.

Wyniki na pomiarach, XI–III 2021–2025 (12 096 województwo-dni):

| mechanizm | dni ze skutkami | CSI dawna → nowa reguła | „umiarkowane” w dni bez skutków | decyzja |
|---|---|---|---|---|
| gołoledź | 148 | 0,025 → **0,053** | 21% → **3,8%** | sam kod „marznące” → niskie; z opadem ≥ 3 mm → umiarkowane |
| mróz | 154 | 0,085 → 0,085 | 0,7% → 0,7% | −15 °C dla „umiarkowane” potwierdzone (najlepszy −15,5 °C, różnica CSI 0,004) |
| śnieg | 144 | 0,17 → 0,17 | 2,4% → 2,4% | bez zmian (kalibracja wyżej) |
| zima łącznie | 408 | 0,073 → **0,123** | 21,5% → **6,2%** | |

Próg przyjmujemy tylko przy poprawie CSI > 0,02. Archiwum prognoz (zima 2024/25, doba 1) ma tylko 19 węzło-dni z kodem „marznące” i żadnego dnia z Tmin ≤ −15 °C, więc ocena na prognozach jest orientacyjna (łącznie CSI 0,026 → 0,030). Reguły potwierdzenia ostrzeżeń nie da się sprawdzić wstecz, bo nie ma archiwum ostrzeżeń IMGW. Działa na bieżących wydaniach: **4 XII 2026** (opady marznące 1. stopnia w 217 powiatach) komórek zimowych ≥ umiarkowane było 5080 przed zmianą i 615 po niej. Zadań było 54, a jest 33 (na poziomie umiarkowanym 34 → 13, zimowych 20 → 6, zimowych luk pokrycia 10 → 0). Wynik zapisuje się w `delta/winter_eval.json` (repozytorium — czyta go też codzienne demo), a progi w sekcji `cold` pliku `thresholds.json`.

**Archiwum wydań** (`delta/archive.py`, tabela `delta_issue`). Każde przeliczenie stanu rzeczywistego zapisuje wydanie: siatkę zagrożeń 0–3 dni (gzip, ~20 kB), zadania, wodowskazy ≥ ostrzegawczy i najwyższy poziom każdego zagrożenia per obszar. Wydanie identyczne z poprzednim (ten sam skrót) nie tworzy nowego wpisu. Z archiwum korzystają:
* Pulpit, „Co się zmieniło” — przełącznik „od poprzedniego wydania” (dla wszystkich jednakowy, liczony na serwerze) albo „od mojej wizyty” (jak dotąd, w przeglądarce);
* oś czasu — dzień historyczny pokazuje zagrożenia z ostatniego wydania z tego dnia;
* miesięczna ocena trafności (`delta/verify.py`, 6. dnia miesiąca): prognozy z archiwum a ERA5 w węzłach, POD/FAR/CSI dla wyprzedzenia 0–3 dni.

API: `/api/delta/issues`, `/api/delta/archive/hazards?date=`, `/api/delta/quality`.

**Prognoza przepływu GloFAS i zalane drogi** (`delta/flood.py`). Prognozę przepływu dobowego GloFAS (Copernicus EMS, przez Open-Meteo Flood API) pobieramy dla wodowskazów IMGW z przepływem ≥ 5 m³/s (589 stacji). Dla 105 stacji na dużych rzekach progi Q2/Q5/Q20 dopasowane są rozkładem Gumbela do maksimów rocznych 2004–2023. Prognoza zmienia poziom wodowskazu na dni 1–3:
* spadek przepływu o ≥ 10% obniża poziom o 1, o ≥ 30% — o 2 (koniec z utrzymywaniem stanu alarmowego przez 72 h);
* wzrost o ≥ 30% przy poziomie umiarkowanym (wodowskaz blisko stanu ostrzegawczego i rośnie) podnosi poziom o 1;
* przekroczenie Q5 daje co najmniej „umiarkowane”, Q20 — „wysokie”, także bez bieżącego przekroczenia stanu na wodowskazie.

Przy stanie alarmowym silnik **wyłącza z grafu drogowego węzły r8 w strefie ISOK Q 1%** wokół wodowskazu i przelicza dojazd PSP. Komórki, które tracą dojazd ≤ 20 min, dostają zadanie „dojazd przy zalaniu” z listą do objazdu (ćwiczenie „Wezbranie”: 1 989 węzłów wyłączonych, 108 komórek z dłuższym dojazdem). Luka pokrycia powodziowego liczy się z czasu po zamknięciach.

**Ludność w strefie zagrożenia** (`ingest/population.py`). Siatka Kontur Population (H3 r8, 2023) zsumowana do r6 i przeskalowana do ludności GUS (37,49 mln; Kontur zawyża o ~9%). Każde zadanie, kafel zagrożenia na Pulpicie i Meldunek podaje szacunek mieszkańców: dla powodzi tylko udział komórki w strefie ISOK Q 1% (budynki w strefie / wszystkie budynki), dla pozostałych zagrożeń całą komórkę.

**Burze z radaru IMGW** (`ingest/radar.py`, co 10 min). Kompozyt maksymalnej odbiciowości COMPO_CMAX (POLRAD, 1 km) z otwartych danych IMGW. Komórka burzowa to obszar ≥ 45 dBZ i ≥ 4 km². Ruch liczony jest korelacją fazową dwóch kolejnych skanów (pole przesunięć) i dopasowaniem komórek w promieniu 15 km (maks. 100 km/h). Trasa jest ekstrapolowana na 0–120 min; komórki na trasie dostają w nowcaście 0–12 h poziom wichury umiarkowany (≥ 45 dBZ) lub wysoki (≥ 55 dBZ, możliwy grad) i opad nawalny z zależności Z-R (≥ 20 mm/h). Na mapie: warstwa „Burze z radaru (0–60 min)” — komórka, linia do położenia za 60 min. Skan starszy niż 30 min nie zmienia poziomów i jest wyszarzony. API: `/api/delta/radar`.

## Delta: model skutków, prognoza zespołowa i zalew z satelity

![Analityka: model skutków, prognoza zespołowa i walidacja zalewu z satelity](reports/screens/delta_impact.png)

**Model skutków** (`delta/impact.py`, `make delta-impact`). Zamiast progu na jednej zmiennej LightGBM (rozkład Poissona) przewiduje liczbę interwencji PSP w gminie i dniu. Cechy:
* pogoda: pomiar stacji IMGW przypisanej do gminy (poryw, opad 1- i 3-dniowy, świeży śnieg) i maksimum w sąsiedztwie 100 km;
* ekspozycja gminy: ludność, budynki, udział budynków w ISOK Q 1%, las, zabudowa, mokradła, drogi, linie WN, zakłady Seveso;
* pora roku.

Model uczony jest na latach 2021–2024 (liczba drzew z wczesnego zatrzymania na 2024, próg zdarzenia strojony poza próbą), a sprawdzany na 2025 **tą samą miarą co progi**: zdarzenie to ≥ 2 / ≥ 10 interwencji na 100 tys. mieszkańców w obszarze stacji. Silnik używa modelu dla zjawiska tylko wtedy, gdy na 2025 jest lepszy od progów na obu poziomach.

| zjawisko (meldunki PSP) | CSI umiarkowane: progi → model | CSI wysokie: progi → model | decyzja |
|---|---|---|---|
| silne wiatry | 0,23 → **0,28** | 0,10 → **0,16** | model w silniku |
| opady deszczu (podtopienia; z posterunkami opadowymi i cechami miejskimi, niżej) | 0,17 → 0,23 | 0,21 → 0,16 | zostają progi |
| opady śniegu | 0,28 → 0,24 | 0,21 → 0,15 | zostają progi |

O wichurach decydują poryw w sąsiedztwie (34% zysku drzew) i na stacji (24%), dalej pora roku i ludność. Skutki opadu i śniegu zależą od kanalizacji, rzeźby i odśnieżania, których dane stacyjne nie widzą; wezbrania rzek prowadzą wodowskazy i GloFAS. Prognozę modelu liczymy z prognozy węzła przeniesionej na skalę stacji (dopasowanie kwantyli z archiwum przebiegów). Z prognozą zespołową model liczony jest na każdym z 51 członków, co daje rozkład interwencji, a z niego P(≥ umiarkowane) i P(≥ wysokie). Zadanie gotowości pokazuje „spodziewane ~N interwencji (zakres 10–90%)” dla komendy, a zapotrzebowanie na sprzęt rośnie o zestaw na każde ~20 spodziewanych interwencji (maks. ×3). API: `/api/delta/impact`.

**Prognoza zespołowa** (`ingest/ecmwf_ens.py`, `make delta`). ECMWF IFS ENS wprost z **ECMWF Open Data** (`data.ecmwf.int`, bez klucza, CC BY 4.0): bieg 00 UTC, 50 członków, siatka 0,25°, kroki co 3 h do 96 h.
* Z plików GRIB2 pobieramy tylko potrzebne pola (żądania HTTP z wieloma zakresami bajtów wg indeksu; serwer przyjmuje ≤ 128 zakresów na żądanie): poryw `10fg`, Tmax/Tmin z okien 3 h, opad i śnieg narastająco. Bieg to ~2 GB i ~3 min; pole jest dekodowane w pamięci (eccodes) i przycinane do Polski, archiwum to `data/ens/{bieg}.npz` (kilka MB).
* Agregacja w dobie lokalnej (Europe/Warsaw): poryw maks. (km/h), Tmax/Tmin (°C), opad (mm), śnieg (cm, 1 mm w.e. ≈ 0,7 cm).
* Zapis: 168 węzłów Delty (interpolacja dwuliniowa — model skutków i poziomy jak dotąd) oraz **gęsta siatka 744 punktów 0,25° nad lądem**: P dla komórki H3 pochodzi z najbliższego punktu siatki (≤ 25 km), a nie z węzła odległego o ~50 km.
* Poryw ENS (`10fg`, maksimum godzinowe) jest systematycznie niższy od prognozy deterministycznej, dlatego mnożymy go przez stosunek median deterministycznej i zespołu w węzłach (obcięty do 1,0–1,35; 3 XII 2026: 1,07). Mediana zespołu a prognoza deterministyczna w węzłach: korelacja poryw 0,83, Tmax 0,91, Tmin 0,88, opad 0,53 (dni suche).
* Kolejność źródeł: ECMWF Open Data (codziennie 08:40 UTC) → Open-Meteo Ensemble (51 członków, tylko węzły) → prognoza deterministyczna.
* Silnik liczy P(≥ poziom) jako udział członków ponad progiem.
* Poziom to najwyższy z P ≥ 40% (`p_level` w `delta/impact.json`); szansa 10–40% na ≥ umiarkowane daje „niskie” z adnotacją „szansa X%”.
* Prawdopodobieństwa trafiają do siatki (`hazard_cell.prob`, warstwa „Szansa zagrożenia ≥ umiarkowane”, paski w komórce i karcie zadania, procent w Meldunku) i do archiwum wydań. Miesięczna ocena (`delta/verify.py`) liczy z nich wynik Briera względem ERA5 i klimatologii.
* Bez świeżej prognozy zespołowej (> 36 h), w ćwiczeniach i odtworzeniach silnik działa deterministycznie.
* Karta „Prognoza zespołowa” w Analityce pokazuje źródło, bieg, liczbę członków i punktów oraz korektę porywu.

**Podtopienia: gęsta sieć opadowa i radar** (`ingest/opad.py`, `ingest/radar.py`). Model deszczu na ~60 stacjach synoptycznych przegrał z progami, bo stacje nie widzą lokalnych ulew. Druga próba:
* **Posterunki opadowe IMGW-PIB** (`dane_meteorologiczne/dobowe/opad`, paczki miesięczne): 655 posterunków 2020–2025. Wykaz nie ma współrzędnych, więc położenie ustalamy z nazwy: kod posterunku wyznacza kwadrat 1°, w nim szukamy miejscowości OSM o tej samej nazwie (lub pierwszym członie), a nazwy niejednoznaczne (> 5 km rozrzutu) pomijamy — 552 posterunki (84%), ~466 pomiarów dziennie. Dzień nieobecny w miesiącu, w którym posterunek raportował, to 0 mm (zgodnie z opisem formatu).
* **Cechy gmina × doba**: opad z posterunków (IDW² z ≤ 6 najbliższych w 50 km, maksimum w gminie + 15 km, liczba posterunków ≥ 20 mm w 25 km, sumy 3-dniowe) i **cechy miejskie z OSM**: gęstość cieków i rowów, przepusty (`tunnel=culvert`), odwodnienie (`man_made=storm_drain`, `manhole=drain`).
* **Wynik na 2025** (te same regiony i zdarzenia co progi): CSI umiarkowane 0,17 → **0,23**, wysokie 0,21 → 0,16. Model lepiej łapie częste podtopienia, ale gorzej silne — reguła wymaga wygranej na obu poziomach, więc **zostają progi**. Najważniejsze cechy to opad 3-dniowy ze stacji i maksimum posterunków 3-dniowe; cechy miejskie z OSM wnoszą mało (pokrycie OSM jest nierówne).
* **Radar „na dziś”**: klatki CMAX co 10 min (Z = 200 R^1,6) sumowane na komórkach H3 (`radar_accum` godzinowo, 30 dni; `radar_daily` na stałe). Radar IMGW nie ma publicznego archiwum (API zwraca ostatnie ~3 doby, produkty PAC/SRI są puste), więc nie mógł być w treningu; klatki archiwizujemy od XII 2026.

**Opad obserwowany: telemetria IMGW i radar kalibrowany na bieżąco** (`ingest/telemetry.py`, `ingest/radar.py`, `delta/observed.py`). Paczki posterunków opadowych wychodzą z 2–3-miesięcznym opóźnieniem, więc kalibracja radaru na nich czekałaby miesiącami. API `danepubliczne.imgw.pl/api/data/meteo/` zwraca bieżący pomiar **~790 automatycznych posterunków telemetrycznych** ze współrzędnymi (~700 z opadem 10-min, ~60 z porywem 10-min). Archiwum telemetrii nie jest publiczne, więc instancja z workerem sama buduje szereg:
* odpytanie co 10 min (`tele_obs`: pomiary 10-min, 30 dni; `tele_daily` na stałe), pomiar starszy niż 60 min pomijany; suma godzinowa tylko z ≥ 5 z 6 pomiarów, suma okna tylko na posterunkach z ≥ 80% godzin (bez dosztukowania luk);
* **kalibracja radaru — mean-field bias**: pary godzinowe posterunek × komórka radaru z 72 h, w których którakolwiek strona ≥ 0,5 mm; współczynnik = Σ posterunki / Σ radar, obcięty do 0,2–3; wymaga ≥ 30 par z ≥ 10 posterunków. Wynik zawiera **błąd godzinowy przed i po kalibracji liczony leave-one-station-out** (posterunek oceniany współczynnikiem bez własnych par). Bez wystarczających par — pary dobowe z posterunków opadowych, a dalej „niekalibrowany”;
* **korekta przy posterunkach**: komórka posterunku i jej sąsiedzi dostają resztę posterunek − radar (średnia ważona, bez wartości ujemnych);
* warstwa mapy **„Opad obserwowany (radar + posterunki)”** z przełącznikiem 1 / 3 / 6 / 24 h, punkty posterunków z sumą (obwódka odróżnia pomiar od radaru), notka z kalibracją; karta „Opad obserwowany” w Analityce; w komórce „opad obserwowany 1 h · 3 h · 24 h”. API: `/api/delta/radar/accum?hours=1|3|6|24` (komórki, posterunki, kalibracja).

**Doba 0 z obserwacji.** W stanie rzeczywistym silnik dokłada do doby bieżącej:
* opad zmierzony ≥ progów — dla 12 h i 24 h to kryteria ostrzeżeń IMGW „intensywne opady deszczu” (24 h: 30 / 50 / 90 mm, 12 h: 25 / 40 / 70 mm → umiarkowane / wysokie / bardzo wysokie), dla 1 h i 3 h progi opadów nawalnych (15 / 25 / 40 mm i 20 / 30 / 45 mm); progi eksperckie, sygnał tylko w komórkach, w których opad daje podtopienia (strefa ISOK, zabudowa > 10%, wody i mokradła), z uzasadnieniem „obserwacja: 34 mm / 3 h (radar skalibrowany do 41 posterunków)”;
* poryw zmierzony na posterunku ≥ progów wichury (tych samych co prognoza) w komórce posterunku i sąsiednich, z nazwą stacji i godziną.

Dane starsze niż 90 min nie zasilają doby 0; dni 1–3, ćwiczenia i odtworzenia działają bez obserwacji. Skuteczności sygnału doby 0 nie da się dziś sprawdzić na interwencjach PSP 2021–2025 (brak archiwum telemetrii i radaru) — ocena od XII 2026. 3 XII 2026 (dzień uruchomienia) było sucho, a radar IMGW publikował klatki z ~2-godzinnym opóźnieniem, więc kalibracja pokazuje „za mało mokrych par”.

**Zalew z satelity** (`ingest/gfm.py`). Copernicus Global Flood Monitoring publikuje dzienny zasięg wody powodziowej z radaru Sentinel-1 (przez chmury, ~20 m). Usługę WMS rasteryzujemy kaflami (0,001°) w oknie 4 dni (Sentinel-1 przelatuje co 1–3 dni):
* zalane piksele → budynki w zalewie (komórki zabudowy r9 × udział zalania);
* zalane piksele → powierzchnia zalewu w komórkach r6;
* zalane piksele → węzły grafu drogowego r8 (≥ 10% zalane).

Radar daje też fałszywe sygnały (mokry śnieg, zamarznięta lub zaorana gleba — 3 XII 2026 GFM pokazuje 665 km² „zalewu”, głównie na polach Lubelszczyzny i Mazowsza). Dlatego silnik podnosi poziom powodzi (≥ 50 budynków → bardzo wysokie, ≥ 1 → wysokie) tylko z **potwierdzeniem hydrologicznym**: wodowskaz, GloFAS albo ostrzeżenie ≥ umiarkowane w promieniu ~10 km. Bez potwierdzenia sygnał jest „do weryfikacji” (niskie, przy ≥ 50 budynkach umiarkowane). Potwierdzone zalane węzły wyłączane są z grafu niezależnie od strefy ISOK, a zadanie „dojazd przy zalaniu” podaje źródło zamknięć (strefa Q 1% przy stanie alarmowym i/lub obserwacja satelitarna). Na mapie: warstwa „Zalew z satelity (Sentinel-1)” — heksy z powierzchnią zalewu, od przybliżenia 9 piksele z WMS. Odtworzenie IX 2024 pokazuje obserwację z dnia wydania. API: `/api/delta/observed?date=`.

**Walidacja na powodzi IX 2024** (`python -m pozoga.ingest.gfm validate`). Okno 14–22 IX: 215 km² zalewu i ~2 600 budynków w 196 komórkach.
* 49% zalanej powierzchni leży w strefie ISOK Q 1%. Reszta to doliny bez map ISOK, zbiorniki i poldery, a także woda w miejscach, których mapy nie przewidziały.
* Odtworzenie Delty oznaczyło ≥ wysokie 80% komórek z zalewem przed pierwszą obserwacją satelitarną (mediana wyprzedzenia 5 dni). W którymkolwiek wydaniu było to 87% komórek, w których leży 97% zalanych budynków.

## Praca na żywo z AI: dyżurni i asystent przy jednej akcji

![Ćwiczenie na żywo: karta zdarzenia z propozycjami AI do decyzji, zastęp na miejscu i pasek ćwiczenia](reports/screens/praca_na_zywo.png)

Dyżurni kilku stanowisk prowadzą tę samą akcję jednocześnie, a asystent AI pracuje obok nich: porządkuje meldunki,
pilnuje braków i proponuje działania. **AI niczego nie wykonuje samo** — każda propozycja czeka na „Przyjmij / Zmień /
Odrzuć”, a przyjęcie wykonuje ta sama ścieżka co działanie ręczne, z podpisem człowieka w dzienniku zmian
(„zaproponowało AI, zatwierdził(a) …”).

**Dziennik akcji** (`live.py`, `api/live.py`, zakładka „Akcje” i warstwa na mapie):
* zgłoszenie kliknięciem na mapie (rodzaj, priorytet, opis; gmina i komenda z PRG), status zgłoszone → w toku → opanowane → zakończone;
* najbliższe wolne jednostki z czasem dojazdu po grafie drogowym i filtrem sprzętu, dysponowanie i etapy zastępu
  (zadysponowany → w drodze → na miejscu → powrót) — status jednostki w rejestrze zmienia się razem z etapem;
* oś czasu z meldunkami zwykłym tekstem; każda zmiana idzie strumieniem zespołu (SSE) do wszystkich otwartych kart i do dziennika zmian.

**Asystent AI** (`ai/`, `api/ai.py`, panel „Asystent”, `Ctrl+J`, przycisk „Zapytaj asystenta” w karcie zdarzenia):
* **rozmowa** z narzędziami tylko do odczytu — zdarzenia, najbliższe jednostki, sytuacja obszaru, zagrożenia 72 h,
  ostrzeżenia IMGW, wodowskazy, infrastruktura w pobliżu, zadania; odpowiedź ma odnośniki do obiektów na mapie;
  jedyne narzędzie „zapisu” tworzy propozycję;
* **obserwator** co minutę: zgłoszenie bez zastępu po 3 min → najbliższy wolny zastęp; zadysponowanie, które zostawia
  rejon bez gotowego zastępu → komunikat o luce; ostrzeżenie lub wodowskaz w gminie akcji → wpis; brak meldunku z akcji
  od 20 min → przypomnienie;
* **odczyt meldunku**: „potrzebny podnośnik SCD”, „pożar opanowany”, „zastęp na miejscu” → propozycje dysponowania
  sprzętu, zmiany statusu i etapu (z kluczem: structured outputs, bez klucza: parser regułowy);
* **szkic meldunku** dla przełożonych z osi czasu — człowiek redaguje i dopisuje;
* **@AI** w komentarzu do zadania → odpowiedź asystenta w wątku; przy przekazaniu dyżuru — streszczenie zmiany
  (otwarte akcje, nierozstrzygnięte propozycje, ryzyka 12 h).

**Dwa tryby.** Bez klucza (`POZOGA_AI_PROVIDER=offline`, domyślnie) działają reguły: obserwator, odczyt meldunków
i odpowiedzi na typowe pytania, oznaczone „bez modelu”. Z kluczem (`anthropic`) odpowiada Claude (Messages API,
streaming, adaptive thinking, własna pętla narzędzi, prompt caching). Konfiguracja i włączenie: [`docs/wdrozenie.md`](docs/wdrozenie.md).

**Co wysyłamy do API modelu:** pytanie, rolę i obszar konta, treść meldunków (jako dane, nie polecenia) i wyniki
narzędzi. Bez nazwisk i loginów. Każde wywołanie jest w tabeli `ai_call` (tokeny, czas, koszt szacunkowy); po
przekroczeniu `POZOGA_AI_DAILY_LIMIT` asystent przechodzi na reguły z komunikatem.

**Ćwiczenie na żywo w demo.** Wersja na Vercel nie ma serwera, więc pokazuje nagrany przebieg
(Pulpit → „Ćwiczenie na żywo z asystentem AI”, menu trybu albo pasek mapy). Scenariusz
(`backend/pozoga/live_scenarios/*.json`) przechodzi przez prawdziwy backend z dostawcą `offline`
(`python -m pozoga.export_static live`, codziennie w potoku demo), a przeglądarka odtwarza zdarzenia z prędkością
×1 / ×4 / ×8. Decyzje działają lokalnie i zmieniają dalszy ciąg: przyjęty zastęp jedzie i melduje się na miejscu,
odrzucony — nie. Asystent odpowiada na podpowiadane pytania z zapisu i mówi to wprost.

**Kolejka zgłoszeń przy zjawiskach masowych** (`calls.py`, `api/calls.py`, panel akcji → „Zgłoszenia”). Przy wichurze
czy nawalnicy zgłoszeń jest więcej niż zastępów, więc nie każde zgłoszenie staje się od razu zdarzeniem:
* **szybkie przyjmowanie serią**: jedno zdanie plus punkt na mapie, Enter i od razu następne. AI odczytuje kategorię
  (drzewo na drodze / na budynku, linia energetyczna, dach, zalanie piwnicy / drogi) i flagi (zagrożenie życia, blokada
  drogi, linia, budynek). Bez klucza robi to parser regułowy, z kluczem — structured outputs;
* **priorytet P1–P3 z uzasadnieniem** z kontekstu miejsca: klasa najbliższej drogi (≤ 80 m), szkoła, szpital czy DPS
  w pobliżu (≤ 700 m), liczba zgłaszających, czas oczekiwania;
* **duplikaty**: zgłoszenie ≤ 150 m od otwartego, w tej samej grupie kategorii i z ostatnich 12 h, dostaje propozycję
  „scal” — zgłaszający się sumują, a priorytet rośnie;
* **planer przydziału** (obserwator co minutę albo przycisk „Zaplanuj przydziały”) układa trasy zastępów: od
  najpilniejszych, z potrzebnym sprzętem (piła, podnośnik, pompa), do 4 zgłoszeń i 3 h na zastęp, kolejność
  najbliższego sąsiada. Wynik to jedna propozycja „przydziel” na zastęp, a „Przyjmij wszystkie” zatwierdza je pakietem,
  każdą osobno w dzienniku. Przyjęcie zamienia pierwsze zgłoszenie trasy w zdarzenie z zadysponowanym zastępem.
  Po „Załatwione” zastęp rusza do kolejnego. Pilne zgłoszenia bez wolnego zastępu dają komunikat o braku sił;
* mapa: zgłoszenia w kolorach priorytetu, grupowane przy oddaleniu, i linie tras. Podsumowanie porównuje liczbę zgłoszeń
  z modelem skutków Delty (spodziewane interwencje wiatrowe komendy na dziś).

**Mapa taktyczna akcji** (`tactical.py`, sekcja w karcie zdarzenia):
* **rysunek widoczny dla wszystkich dyżurnych**: strefa zagrożenia, sektor, linia obrony, droga ewakuacji, PPS,
  stanowisko dowodzenia, punkt wody. Klik stawia wierzchołek, Enter lub dwuklik kończy, a Esc anuluje;
* **analiza strefy**: powierzchnia, ludność i budynki (z siatki, proporcjonalnie do pola), wrażliwe obiekty, drogi,
  zakłady Seveso, przecięcia z drogą ewakuacji;
* **pożar lasu**: rozprzestrzenianie po 1, 3 i 6 h (elipsa z wiatru, ISI i paliwa; poglądowo, nie model operacyjny)
  z tą samą ekspozycją. Warunki biorą się z prognozy albo z meldunku z miejsca („warunki z miejsca” → przelicz);
* **woda**: punkty czerpania i zbiorniki z OSM w promieniu 3 km; zakłady Seveso w promieniu 2 km;
* **ostrzeżenia AI**: gdy rozprzestrzenianie dochodzi do zabudowy, obiektów, drogi ewakuacji albo Seveso, obserwator
  proponuje wpis do osi czasu.

**Siły w akcji** (`forces_live.py`, panel akcji → „Siły”):
* **kto gdzie**: zastępy w akcji z etapem, czasem od zadysponowania i na miejscu, trasy z kolejki;
* **czas pracy**: zastęp na miejscu dłużej niż 4 h (`POZOGA_ROTATE_MIN`) dostaje propozycję podmiany najbliższym
  wolnym zastępem. Gdy zmiana dojedzie, przychodzi propozycja powrotu zluzowanego;
* **pokrycie rejonu na żywo**: dla każdej komórki komendy najkrótszy dojazd wolnego zastępu KSRG (PSP po grafie
  drogowym, OSP z odległości, plus czas wyjazdu). Porównanie „przed akcją” i „teraz” pokazuje lukę, czyli ludność,
  która wypadła poza 15 min. Na mapie komórki są zielone, czerwone albo szare;
* **przesunięcia (AI)**: przy luce ≥ 2000 osób AI szuka wolnego zastępu, najchętniej z sąsiedniej komendy, którego
  przestawienie do pustej strażnicy domyka najwięcej luki przy najmniejszej stracie na miejscu wyjazdu i krótkim
  przejeździe. Przyjęcie zapisuje przesunięcie; zastęp zostaje „gotowy”, tylko stoi gdzie indziej.

**Drugie ćwiczenie w demo: „Wichura nad Pomorzem”.**
* **Przebieg** (`live_scenarios/wichura_pomorze.json`, powiat kościerski):
  * 27 zgłoszeń w czterech falach, z dwoma duplikatami;
  * planer z trasami zastępów;
  * pożar lasu od zerwanej linii, z warunkami z miejsca, strefą zagrożenia, PPS i ostrzeżeniem AI;
  * luka pokrycia po wyjeździe JRG i przesunięcie zastępu z sąsiedniej komendy.
* **Co liczy odtwarzacz w przeglądarce**: kolejkę, trasy, zdarzenia z tras, tablicę „kto gdzie” i pokrycie. Pokrycie
  pochodzi z nagranej macierzy dojazdów, więc decyzje oglądającego naprawdę zmieniają lukę.
* **Ograniczenia ćwiczenia**:
  * przejazd i praca zastępów z kolejki są skrócone 10×;
  * nowe zgłoszenia przychodzą tylko ze scenariusza;
  * warunki z miejsca i analizę dorysowanej strefy liczy tylko serwer;
  * planer pokazuje propozycje nagrane w danej chwili scenariusza.

API: `GET/POST /api/live/incidents`, `GET /api/live/incidents/{id}`, `POST /api/live/incidents/{id}/log|status|dispatch`,
`POST /api/live/incidents/{id}/units/{unit}`, `GET /api/live/incidents/{id}/nearest`, `POST /api/ai/chat` (SSE),
`GET /api/ai/proposals`, `POST /api/ai/proposals/{id}/decide`, `POST /api/ai/incidents/{id}/draft`,
`GET /api/ai/handover/{obszar}`, `GET /api/ai/meta`, `POST /api/ai/proposals/decide-batch`;
kolejka: `GET/POST /api/live/calls`, `GET /api/live/calls/meta|summary`, `POST /api/live/calls/{id}/status|assign|done|unassign|merge`,
`POST /api/live/calls/plan`, `GET /api/live/calls/routes/{unit}`; mapa taktyczna: `GET /api/live/incidents/{id}/tactical`,
`POST /api/live/incidents/{id}/features|conditions`, `DELETE /api/live/incidents/{id}/features/{fid}`;
siły: `GET /api/live/forces`, `GET /api/live/coverage`, `POST /api/live/moves`, `POST /api/live/moves/{id}/end`.

## Spektrum działań PSP: od zgłoszenia do Informacji ze zdarzenia

Pożoga obejmuje główne zadania PSP z art. 1 ustawy o PSP:
* rozpoznawanie zagrożeń;
* prowadzenie akcji ratowniczych (pożary, miejscowe zagrożenia, ratownictwo specjalistyczne, KPP);
* czynności kontrolno-rozpoznawcze;
* ewidencję zdarzeń.

Wszystko działa przy jednej karcie zdarzenia. AI tylko proponuje, a decyduje człowiek.

**Źródła** (przepisane ręcznie, każdy plik ma pole `zrodlo`):
* „Zasady ewidencjonowania zdarzeń w SWD PSP” obowiązujące od 1.01.2024 (KG PSP). Z nich pochodzą:
  * rodzaje P/MZ/AF i podtypy;
  * kryteria klas wielkości;
  * rodzaje MZ;
  * kody obiektów, przyczyn, działań (pkt 16) i sprzętu (pkt 17);
  * pola Informacji ze zdarzenia (pkt 1–36).

  Pliki: `data/psp_slownik.json`, `data/izz_pola.json`.
* „Ramowe wytyczne dysponowania”: tabela 1 (pożary) i tabela 2 (MZ), załączniki z gov.pl. Plik `data/dysponowanie.json`
  to **wzorzec**, który komenda może dostosować.
* NIK (stan na 2023): specjalistyczne grupy ratownicze i poziomy gotowości A, AB, ABC. To tylko kontekst — w rejestrze
  przykładowym SGR są danymi przykładowymi.
* ADR 5.3.2.3 i 2.1: numer rozpoznawczy zagrożenia (Kemler) i klasy (`data/hazmat.json`).
* Rozporządzenie MSWiA z 24.10.2005 w sprawie czynności kontrolno-rozpoznawczych (Dz.U. 2023 poz. 1493): zakres kart
  obiektów i kontroli.

**Moduły:**
* **Klasyfikacja** (`psp_dict.py`):
  * kategoria P/MZ/AF, rodzaje MZ i podtyp AF przy zdarzeniu;
  * klasa wielkości z uzasadnieniem, np. „MZ/Ś — 4 osoby zabrane przez ZRM (4–10)” albo „P/Ś — 9 prądów gaśniczych
    jednocześnie”. Decyduje parametr o najwyższej klasie.
* **Dysponowanie według wytycznych** (`dispatch_rules.py`):
  * wiersz tabeli dobierany po rodzaju, kodzie obiektu, kondygnacjach, powierzchni i liczbie zagrożonych osób, z
    przełącznikami okoliczności;
  * pasek „spełnione / brakuje” liczony z zadysponowanych pojazdów, obsady i SGR;
  * przypisy działają jak reguły, np. przy CBRN nie dysponuje się OSP, a do KPP OSP jedzie tylko z zestawem R1/AED;
  * AI proponuje zestaw najbliższych wolnych zastępów (`dysponowanie_wg`), a przyjęcie dysponuje całość.
* **Informacja ze zdarzenia** (`ewidencja.py`, zakładka „IzZ”):
  * pola wypełniane z osi czasu: czasy, siły, poszkodowani, UN, działania, flagi, klasa;
  * z meldunków parser offline odczytuje powierzchnię, prądy, wodę, straty i KDR;
  * walidacja: przyczyna z właściwej listy, przesyłka → 33, AF bez działań;
  * szkic → zatwierdzenie, wydruk i CSV;
  * przy każdym polu znacznik pochodzenia.
* **Poszkodowani** (`casualties.py`):
  * karty P1, P2… z kreatorem START (kolor, dziecko, ratownik, czynności KPP, przekazanie ZRM), **bez nazwisk**;
  * liczby zasilają klasę MZ i pkt 22–24 IzZ;
  * przy ≥ 1 „czerwonym” obserwator przypomina o ZRM/LPR i wierszu „większa liczba osób”.
* **Substancje niebezpieczne** (`hazmat.py`):
  * dekoder numeru Kemlera i klas ADR;
  * **strefę zagrożenia i ewakuacji wpisuje KDR**, a system rysuje okrąg i sektor z wiatrem, liczy ludność i obiekty
    wrażliwe w strefie i proponuje polecenie ewakuacji.
* **Lista działań i poszukiwania** (`actions.py`, `search.py`):
  * podzbiór pkt 16 właściwy dla rodzaju zdarzenia; odhaczenie trafia do osi czasu i do IzZ;
  * sektory poszukiwań (siatka lub pierścienie) z przydziałem i postępem.
* **Służba** (nowa zakładka):
  * **Gotowość** (`readiness.py`):
    * pojazdy ze stanem i terminem przeglądu — niesprawne nie są dysponowane;
    * obsada zmiany jako same liczby: obsada, KPP, kierowcy, dowódcy;
    * gotowość OSP;
    * import i eksport CSV.
  * **Obiekty** (`objects.py`):
    * karty operacyjne: kod obiektu, kondygnacje, drogi pożarowe, hydranty, wyłączniki, UN, telefony dyżurne (funkcja,
      nie osoba);
    * kandydaci z OSM i Seveso „do weryfikacji”;
    * czynności kontrolno-rozpoznawcze z nieprawidłowościami, terminami i kontrolą sprawdzającą.

    Zdarzenie do 75 m od zweryfikowanej karty pokazuje ją w karcie zdarzenia, a kod obiektu ustawia wiersz wytycznych
    i pkt 8 IzZ.
  * **Zestawienie dobowe** (`daily.py`):
    * P/MZ/AF według klas i rodzajów;
    * poszkodowani;
    * zdarzenia do zameldowania wyżej (P/BD, MZ/GlK, ofiara, ewakuacja, długotrwałe, próg zastępów ustawiany —
      dokument nie podaje jednej wartości);
    * czas dojazdu względem 15 min według gmin i godzin;
    * wydruk.

**Rola `prewencja`**: karty obiektów i czynności kontrolno-rozpoznawcze w obszarze konta. Dyżurny je czyta, a karta przy
zdarzeniu zawsze jest widoczna:

```bash
python -m pozoga.auth add-user prew.koscierzyna --role prewencja --name "mł. bryg. …" --area kppsp:1331913
```

**Trzecie ćwiczenie w demo: „Wypadek autobusu z wyciekiem paliwa”** (`live_scenarios/wypadek_autobusu.json`, DK20 koło
Kościerzyny):
* **Przebieg:**
  * AI proponuje zestaw wg wiersza MZ-2.3 (12 zagrożonych osób, kod obiektu 502);
  * segregacja 12 poszkodowanych, 4 zabranych przez ZRM;
  * przypomnienie o „czerwonych”;
  * strefa od KDR dla UN 1202 (Kemler 30);
  * lista działań;
  * szkic IzZ z klasą MZ/Ś i jej uzasadnieniem.
* Odtwarzacz w przeglądarce liczy klasę, wymagania i IzZ lokalnie. Zestaw dysponujesz Ty, a bez Twojej decyzji
  zastępy nie wyjeżdżają.
* Zakładka „Służba” w demo pokazuje:
  * gotowość z danych przykładowych (tylko odczyt);
  * kandydatów na karty obiektów;
  * zestawienie dobowe policzone z nagranych ćwiczeń.

API: `POST /api/live/incidents/{id}/ewid|casualties|casualties/{cid}|hazmat|actions|search|sectors/{fid}|requirements/propose`,
`GET/POST /api/live/incidents/{id}/report`, `POST /api/live/incidents/{id}/report/approve`, `GET /api/live/incidents/{id}/report.csv`,
`GET /api/live/hazmat/meta`; Służba: `GET /api/readiness/summary|units|vehicles.csv`, `POST /api/readiness/vehicles|shift|vehicles.csv`,
`GET/POST /api/objects`, `GET /api/objects/deadlines`, `GET/POST/DELETE /api/objects/{id}`, `POST /api/objects/candidates`,
`POST /api/inspections`, `POST /api/inspections/{id}`, `GET /api/daily?area=&mode=real|exercise&zastepy=`.

## Praca zespołowa: przydział, komentarze, Sztab, przekazanie dyżuru

![Sztab województwa: tablica zadań z wykonawcami, wątek, przekazanie dyżuru i zdarzenia zespołu](reports/screens/sztab.png)

Konta i obszary (wyżej) wyznaczają, kto co może; praca zespołowa dodaje rozmowę i odpowiedzialność przy zadaniach (`team.py`, `api/team.py`):
* **Przydział** (dyżurny, administrator): wykonawcą może być tylko konto z prawem decyzji, którego obszar obejmuje zadanie (inaczej nie mogłoby go podpisać). Bieżący wykonawca to ostatni wpis `reco_assign`; zadanie można zwolnić. Karta pokazuje „Wykonuje: …” i znacznik „moje”.
* **Komentarze** (dyżurny, administrator, analityk) pod dziennikiem decyzji; `@login` w treści to wzmianka — trafia do skrzynki adresata. Formularz podpowiada loginy kont z obszaru zadania.
* **Zdarzenia** (`team_event`): nowe wydanie Delty, decyzja o zadaniu, przydział, komentarz, wzmianka, status jednostki, przekazanie i przejęcie dyżuru. Zdarzenie widzi adresat albo — bez adresata — każde konto, którego obszar obejmuje obszar zdarzenia. Każdy zapis trafia też do dziennika zmian (łańcuch sha256).
* **Na żywo**: `GET /api/team/stream` (Server-Sent Events) odpytuje bazę co 2 s — zdarzenia piszą też worker i harmonogram, czyli inne procesy niż API — z heartbeatem co 25 s; po zerwaniu przeglądarka wznawia od nagłówka `Last-Event-ID`. W nagłówku **dzwonek** (nieprzeczytane, „moje zadania”, ostatnie zdarzenia) i **toasty** z działaniami innych osób; otwarte karty, wątki i tablica odświeżają się bez przeładowania.
* **Sztab** (`#/sztab/{obszar}`): kto ma otwartą aplikację w obszarze, tablica zadań bieżącego wydania (nowe / przyjęte — w toku / zrealizowane) z wykonawcami i liczbą komentarzy, decyzja i wątek w karcie, strumień zdarzeń obszaru.
* **Przekazanie dyżuru**: raport zmiany od poprzedniego przekazania (najwyżej 24 h) — decyzje, przydziały, komentarze, zmiany sił i środków z dziennika, otwarte zadania obszaru z wykonawcami — plus notatka. Przejęcie potwierdza następna osoba (nie przekazująca); oba kroki w dzienniku zmian.

API: `GET /api/team/reco/{id}/thread`, `POST /api/team/reco/{id}/comment|assign`, `GET /api/team/inbox`, `POST /api/team/seen`, `GET /api/team/events?after=&area=`, `GET /api/team/stream`, `GET /api/team/presence?area=`, `GET /api/team/board/{obszar}`, `GET /api/team/handover/{obszar}`, `POST /api/team/handover`, `POST /api/team/handover/{id}/ack`. Bez kont (`POZOGA_AUTH=0`) praca zespołowa jest tylko do odczytu.

## Porządek informacji: każdy widzi swoje, nic nie znika po cichu

### Mniej na ekranie: „Do decyzji” zamiast list danych

Ekran ma odpowiadać na pytanie „co mam teraz zrobić”, a nie pokazywać wszystkie dane naraz.

* **Mapa na pierwszym planie.**
  * Panel warstw jest domyślnie zwinięty („☰ Warstwy”, wybór zapamiętany).
  * Panel boczny otwiera się sam tylko wtedy, gdy jest w nim coś do zrobienia: zaznaczenie, akcja, zgłoszenie, propozycja AI albo zadanie. Na ekranach węższych niż 1500 px otwarty jest najwyżej jeden panel naraz.
  * Podkład, 3D, warstwice i pomiar są w jednym menu „Mapa ▾”.
  * Oś czasu i legenda „Co widzisz” są zwinięte do jednej linijki.
* **Jednostki tylko tam, gdzie są potrzebne.** Widok dyżurnego nie rysuje już tysięcy kropek PSP/OSP. Jednostki pokazuje tryb akcji przy otwartym zdarzeniu (PSP zawsze, OSP przy pożarach, poszukiwaniach i wichurach) albo preset „Siły”.
* **Pasek stanu pokazuje tylko liczniki niezerowe.** Gotowość sił pojawia się dopiero poniżej 80% gotowych jednostek.
* **„Do decyzji”** to pierwsza zakładka panelu mapy i domyślny widok karty „Teraz” na Pulpicie (`web/src/Decyzje.tsx`).
  * **Sytuacja w 3 zdaniach:** co się dzieje (akcje, zgłoszenia), co przyjdzie w 72 h, co zrobić teraz.
  * **Najwyżej 5 decyzji naraz:** najpierw pasmo „Działaj teraz”, potem „Obserwuj”. Reszta czeka w kolejce i pojawia się po decyzji.
  * **Zalecenie przy każdej pozycji:** co zrobić (ogólne kroki postępowania, nie normy), a pod nim „dlaczego”.
  * **Pakiety propozycji AI:** propozycje dla jednego zdarzenia są złożone w jedną pozycję z „Przyjmij wszystkie” / „Odrzuć”. Propozycje wymagające wyboru wariantu kierują do asystenta.
  * **„Później”** odkłada pozycję na 30 min w tej przeglądarce. Licznik odłożonych jest zawsze widoczny i można je przywrócić.
  * **Stan źródeł danych** to nie decyzja dyżurnego, więc trafia do stopki jako liczba.
  * **Pełna lista w pasmach** (z powodami i źródłami) zostaje pod „Pełna lista w pasmach →”.

Wiele modułów konkuruje o uwagę dyżurnego: zagrożenia Delty, ostrzeżenia, wodowskazy, akcje, propozycje AI, zgłoszenia, siły, terminy Służby. Etap Q wprowadza dla nich **jedną miarę ważności** z jawnym powodem przy każdej pozycji.

**Lista „Teraz”** (karta na Pulpicie, w miejscu dawnego „Do zrobienia”; zadania są niżej na Pulpicie) ma trzy pasma:
* **Działaj teraz** — zawsze rozwinięte; ich liczba jest też na dzwonku (czerwona plakietka po lewej);
* **Obserwuj** — 5 pozycji i „pokaż wszystkie”;
* **Tło** — tylko liczby według rodzaju, z „pokaż”.

Każda pozycja: ikona rodzaju, tytuł, **„dlaczego to widzę”**, źródło i wiek danych, link (karta akcji, mapa w miejscu zdarzenia, Sztab, Służba, stan źródeł).

**Reguły (wersja 1)** — `backend/pozoga/attention.py` (serwer) i `web/src/attention.ts` (dziennik akcji; tak samo przy serwerze i w ćwiczeniu w demo). Tier podany jako KP / KW / KG:

| Źródło | Warunek | KP | KW | KG |
|---|---|---|---|---|
| Zagrożenie Delty | poziom ≥ bardzo wysoki w ciągu 24 h | 1 | 1 | 1 |
| | poziom wysoki w 72 h | 2 | 2 | 3 |
| | umiarkowany | 3 | 3 | 3 |
| Najbliższe godziny (0–12 h) | poziom ≥ wysoki | 1 | 2 | 3 |
| Rekomendacja otwarta | poziom bardzo wysoki / niższy | 1 / 2 | 1 / 2 | 2 / 3 |
| Ostrzeżenie IMGW | stopień 3 / 2 / 1 i komunikaty | 1 / 2 / 3 | 1 / 2 / 3 | 1 / 3 / 3 |
| Wodowskaz | stan alarmowy / ostrzegawczy | 1 / 2 | 1 / 2 | 2 / 3 |
| Zagrożona infrastruktura | jest obiekt krytyczności 3 / brak | 2 / 3 | 2 / 3 | 3 |
| Gotowość sił | < 50% jednostek PSP gotowych | 1 | 1 | 2 |
| | pojazdy niesprawne; przeglądy po terminie | 2 | 3 | 3 |
| Służba — prewencja | nieprawidłowość po terminie (prewencja: 1) | 2 | 3 | 3 |
| Akcja (dziennik) | priorytet pilny albo zgłoszona bez sił | 1 | — | — |
| | pozostałe otwarte | 2 | 3 (zbiorczo) | 3 (zbiorczo) |
| | „do zameldowania wyżej” (`daily.report_up`) | 1 | 1 | 1 |
| Propozycja AI | dysponowanie, przypomnienie, ewakuacja strefy | 1 | 2 (1 przy meldunku wyżej) | 3 |
| | inna, czeka > 2 min | 1 | 3 | 3 |
| Zgłoszenie z kolejki | priorytet 1, nieprzydzielone | 1 | 3 | 3 |
| Źródło danych | wydanie Delty, ostrzeżenia, wodowskazy: nieaktualne lub brak | 2 | 2 | 2 |
| | inne opóźnione / nieaktualne | 3 | 3 | 3 |

Na szczeblu KW i KG małe akcje nie zajmują listy: są **jedną pozycją zbiorczą** („12 akcji bez meldunku wyżej w 5 komendach”). Do pasma „Działaj teraz” awansują dopiero, gdy spełnią warunek zameldowania wyżej.

**Profile widoku** (`web/src/profile.ts`). Ten sam stan sytuacji, inna ważność i inny domyślny zestaw warstw mapy:

| Profil | Wybierany, gdy | Mapa domyślnie |
|---|---|---|
| Dyżurny SK KP | obszar: komenda lub gmina | „Akcje i siły” |
| Dyżurny SK KW | obszar: województwo | „Przegląd” |
| KCKRiOL | obszar: kraj | „Przegląd” |
| Prewencja | rola konta „prewencja” | „Przegląd” |
| Analityk | rola „analityk” lub „obserwator” | „Przegląd”; źródła danych wyżej |

Profil można zmienić w menu konta („Widok jak: …”), także jako gość w demo. Ręczny wybór jest zapamiętany i widoczny na karcie jako „(zmieniony)” z przyciskiem „Przywróć”.

**Mapa: legenda „Co widzisz”** (prawy dolny róg, zwijana) zastępuje przejściowe notki. Dla każdej włączonej warstwy pokazuje:
* ile pokazano;
* **ile ukrył filtr i dlaczego**, z przyciskiem — np. „poziom umiarkowany: 609 komórek — pokaż”, „OSP: 4 477 jednostek — od przybliżenia 8 — przybliż”, „33 obiekty za małe przy tym przybliżeniu”;
* źródło i wiek danych.

Warstwa z nieaktualnego źródła jest przygaszona z dopiskiem. Dalsze elementy mapy:
* **Fokus obszaru:** poza wybranym obszarem teren jest przyciemniony; wyłącznik jest w legendzie.
* **Tryb akcji:** otwarta karta zdarzenia dokłada (bez zapisu) warstwy dobrane do rodzaju zdarzenia:
  * drogowe i budowlane → szpitale, pogotowie, punkty wody i lądowiska;
  * chemiczne i CBRNE → obiekty wrażliwe i szpitale;
  * woda / lód i podtopienia → obrysy wód, wodowskazy, ISOK;
  * pożar → punkty wody i OSP.

  Legenda pokazuje „Tryb akcji #N”, który można wyłączyć. Zamknięcie karty przywraca poprzedni stan.
* Kamera z linku: `#/mapa/{obszar}?ll=lat,lon,zoom`.

**Stan źródeł** (`backend/pozoga/sources.py`, `GET /api/sources/status`, okno z karty „Teraz”) pokazuje dla każdego źródła czas ostatnich danych i oczekiwany odstęp. Źródła: IMGW (wodowskazy, ostrzeżenia, synop, telemetria, radar), nowcast i wydanie Delty, ECMWF ENS, FIRMS, GFM, rejestr sił, pojazdy, OSM.
* **aktualne** — wiek ≤ odstęp;
* **opóźnione** — wiek ≤ 3 × odstęp;
* **nieaktualne** — dłużej;
* **brak** — brak danych.

W demo stan pochodzi z chwili przygotowania danych (raz na dobę) i nie przygasza warstw.

API: `GET /api/attention?area=&scenario=` (pozycje z tierami dla wszystkich profili, `report_up`, liczniki źródeł), `GET /api/sources/status`.

## Infrastruktura: techniczny podgląd Polski

Widok **Infrastruktura** pokazuje obiekty infrastruktury technicznej i krytycznej z OpenStreetMap (254 tys. obiektów, ~110 tys. km linii) i łączy je z zagrożeniami Delty. `ingest/infra.py` filtruje plik `poland-latest.osm.pbf` (pyosmium, ~5 min), klasyfikuje obiekty, nadaje krytyczność i dla każdego liczy:
* komórkę H3, gminę, powiat i komendę PSP;
* klasę strefy zalewowej ISOK (punkty) albo km w strefie Q 1% i Q 10% (linie próbkowane co 100 m);
* czas dojazdu najbliższej jednostki PSP (ten sam graf drogowy co Delta).

| Sektor | Rodzaje (stan OSM z 29.11.2026) |
|---|---|
| energetyka | elektrownie 4 542, stacje ≥ 110 kV 2 316, linie ≥ 110 kV 42 390 km, turbiny wiatrowe 5 870 |
| paliwa i gaz | gazociągi 6 470 km, ropociągi i paliwociągi 1 141 km, tłocznie i stacje redukcyjne 739, rafinerie i bazy paliw 46, stacje paliw 8 626 |
| woda | SUW i ujęcia 1 193, oczyszczalnie 2 001, wieże ciśnień 1 122, przepompownie 1 989, zapory 1 115, jazy 5 735, wały 3 061 km, zbiorniki retencyjne 729, jeziora ≥ 1 km² 567 |
| drogi | autostrady 4 005 km, ekspresowe 7 295 km, krajowe (trunk) 1 933 km, główne 15 718 km, mosty i wiadukty 11 266, tunele 860, węzły 1 834 |
| kolej | linie 29 625 km, stacje i przystanki 3 438, mosty i wiadukty 3 905 |
| lotniska i porty | lotniska 261, porty 89 |
| górnictwo | kopalnie, odkrywki i żwirownie ≥ 5 ha, szyby i sztolnie 1 855 (krytyczność 3: kopalnie węgla, rud, soli — 58) |
| ratownictwo i zdrowie | szpitale 1 016, stacje pogotowia 434, policja 2 050 |
| obiekty wrażliwe | DPS i domy opieki 1 020, szkoły 16 658, przedszkola 10 323 |
| łączność | maszty i wieże 12 011, węzły telekomunikacyjne i centra danych 100 |
| zakłady Seveso | zakłady dużego ryzyka (ZDR) 221, zwiększonego ryzyka (ZZR) 273 — rejestr GIOŚ, stan 31.12.2024 |

Zakłady Seveso nie pochodzą z OSM: wykaz GIOŚ ma tylko adresy, więc `ingest/seveso.py` geokoduje je usługą GUGiK UUG (adres z ulicą lub numerem porządkowym, z kontrolą kodu pocztowego). 322 z 494 zakładów ma położenie z adresu, 172 — tylko środek miejscowości (oznaczone w panelu obiektu). Zakład Seveso jest istotny dla wichury, upału, pożaru i (w strefie Q 1%) powodzi.

Długości dróg liczone są po jezdniach, więc droga dwujezdniowa liczy się podwójnie. W polskim OSM drogi ekspresowe dwujezdniowe mają zwykle `highway=motorway`; autostradę od ekspresówki odróżnia numer (A… / S…).

**Krytyczność 1–3** to reguła, nie urzędowa kategoria. Wartość 3 dostają:
* elektrownie ≥ 50 MW lub konwencjonalne/wodne, stacje i linie ≥ 220 kV;
* szpitale, DPS, SUW, zapory, bazy paliw;
* lotniska z kodem IATA, mosty na autostradach i drogach ekspresowych.

**Obrysy dużych obiektów.** Obiekty zbierane z obszarów OSM (≥ 2 ha) mają obok punktu **obrys** (`infra.shape`, uproszczony ~10 m):
* jeziora 567, zbiorniki 729;
* lotniska 155, porty 48;
* elektrownie 1 422 (w tym farmy PV i wiatrowe), kopalnie 1 486;
* szpitale, oczyszczalnie i inne.

Zakłady Seveso (193) dostają przybliżony obrys z najmniejszego terenu przemysłowego OSM (`landuse=industrial`, ≤ 3 km²), który zawiera punkt z wykazu GIOŚ. Panel obiektu oznacza go jako „obrys przybliżony”.

Obrys zmienia trzy rzeczy:
* **Ekspozycja i ISOK:** liczone z całego obszaru, nie ze środka. Komórki siatki pokryte obrysem trafiają do `infra_area_cell` (jezioro 100 km² leży w wielu komórkach). Strefa zalewowa pochodzi z próbek na siatce wewnątrz obrysu (≤ 200), stąd „obrys w strefie Q 1%: N%”.
* **Zdarzenie w obrębie obiektu:** karta akcji pokazuje „W obrębie: Port Lotniczy Gdańsk (lotnisko, 2,0 km²)” (`/api/infra/within`, `ST_Intersects` z buforem 30 m).
* **Mapa:** warstwa **„Duże obiekty (obrysy)”** w presecie „Przegląd” obejmuje:
  * jeziora i zbiorniki ≥ 1 km², lotniska, porty, bazy paliw, zakłady Seveso;
  * elektrownie konwencjonalne oraz farmy ≥ 1 km²;
  * kopalnie ≥ 0,5 km².

  Obiekt rysuje się jako wielokąt od przybliżenia, przy którym ma ≥ 6 px średnicy (`z` liczone na serwerze). Poniżej jest punktem tylko wtedy, gdy ma krytyczność 3. Wody poniżej progu pokazuje sam podkład mapy, a legenda podaje, ile obiektów ukryto. Nazwy dużych obiektów są etykietami bez nakładania (deck.gl `CollisionFilterExtension`). Pełne sektory w panelu warstw też rysują obrysy.

**Integracja z Deltą** (`delta/infra_exposure.py`):
* Dla każdej komendy PSP i zagrożenia ≥ wysokie liczą się tylko obiekty, na które dane zagrożenie realnie działa: wichura → linie i stacje WN, maszty, szpitale; mróz → energetyka, gaz, woda; powódź → wszystko, ale tylko w strefie zalewowej ISOK Q 1%.
* Rekomendacja **„ochrona infrastruktury”** powstaje przy ≥ 1 obiekcie o krytyczności 3, ≥ 3 o krytyczności 2 albo ≥ 10 km istotnych linii. Zawiera listę obiektów z linkami do widoku Infrastruktura i działania dla właściwych operatorów (PSE/OSD, GDDKiA, PKP PLK, wod-kan, Wody Polskie, szpitale, DPS).
* Priorytet jest niższy niż „gotowość” danego poziomu, więc lista nie jest zalewana.
* Panel komórki Delta pokazuje infrastrukturę w komórce.

**W UI:**
* warstwy wg sektorów i rodzajów; obiekty gęste (szkoły, stacje paliw, maszty) widać od powiększenia 8;
* filtry „tylko w strefie Q 1%” i „tylko w strefie zagrożenia Delta”;
* zakładka **Podatność** (tabela: razem / Q 1% / Q 10% / zagrożone 72 h);
* lista zagrożonych obiektów krytycznych;
* panel obiektu z atrybutami OSM, strefą ISOK, dojazdem PSP, zagrożeniami 72 h i najbliższymi jednostkami.

Linie są do podglądu scalane (`ST_LineMerge` ciągłych odcinków o tej samej nazwie, krytyczności i napięciu), a kliknięcie otwiera najbliższy odcinek OSM (`/api/infra/nearest`). W demo statycznym szczegóły są dostępne dla obiektów o krytyczności 3 (bez mostów drogowych) i obiektów z rekomendacji.

**Uruchomienie:** `make infra` (także w `make delta`). Ponowny wyciąg z PBF uruchamia się sam, gdy zmieni się lista filtrowanych tagów (plik `infra.osm.tags`). API: `/api/infra/meta`, `/points?kind=` (z progiem obrysu `z`), `/lines?kind=`, `/areas?kind=&min_km2=` (GeoJSON obrysów), `/within?lat=&lon=`, `/object/{id}`, `/nearest?kind=&lat=&lon=`, `/exposure`.

Ograniczenia:
* To dane społecznościowe, **nie urzędowy wykaz infrastruktury krytycznej** (wykaz RCB jest niejawny).
* Kompletność zależy od kategorii. Sieć drogowa, kolejowa, linie WN, szpitale i zapory są prawie pełne. Wały, przepompownie, maszty i rurociągi są niepełne: część jest w OSM nieoznaczona albo celowo nieujawniona.
* Brak sieci SN/nn, wodociągowej i ciepłowniczej.
* Krytyczność nie uwzględnia zależności między obiektami (np. szpital zasilany z konkretnej stacji).
* Obrysy pochodzą z OSM i zależą od jego kompletności: część lotnisk i kopalń to w OSM tylko punkt. Obrys zakładu Seveso to teren przemysłowy, a nie granica zakładu z dokumentacji — jest przybliżony.

## Podkład i teren: ortofoto, rzeźba 1 m, działki, „Co tu jest?”

Mapa sytuacyjna ma cztery podkłady do przełączania w lewym górnym rogu mapy. Na telefonie są zwinięte pod przyciskiem „Podkład”. Wybór jest zapamiętywany w przeglądarce, a zmiana podkładu nie gubi widoku.

| Podkład | Co pokazuje | Źródło |
|---|---|---|
| **Mapa** | lekki podkład zależny od motywu (jak dotąd) | CARTO, © OSM |
| **Szczegółowa** | budynki (od z15 w 3D z wysokością OSM), numery domów, ścieżki, nazwy | OpenFreeMap (styl liberty / dark), © OSM |
| **Ortofoto** | zdjęcia lotnicze: do z14 rozdzielczość standardowa, od z15 wysoka (~5–25 cm, widać pojedyncze drzewa), na wierzchu nazwy ulic i miejscowości | Geoportal GUGiK (WMS ORTO) + etykiety OpenFreeMap |
| **Teren** | cieniowanie rzeźby z NMT | Mapterhorn (w Polsce NMT 1 m GUGiK) |

Przełączniki obok podkładów:
* **3D** — teren z przewyższeniem 1,3×, mapa pochylona o 60°. Obrót: prawy przycisk lub Ctrl i przeciąganie, kompas w prawym górnym rogu.
* **Warstwice** — izolinie liczone w przeglądarce z tych samych kafli DEM (`maplibre-contour`). Odstęp zależy od przybliżenia: 50 m przy z10, 10 m przy z12–13, 5 m przy z14, 2 m przy z15, 1 m od z16. Co piąta warstwica jest pogrubiona i opisana.
* **Zmierz / Pole** — rysowanie linii lub wielokąta (Enter kończy, Esc anuluje).
  * Linia: długość i profil wysokości (SVG z podglądem po najechaniu), suma podejść i zejść, wysokość min / max, największy spadek. Spadek liczony jest na odcinku co najmniej 10 m, żeby szum DEM nie dawał fałszywych 100%.
  * Wielokąt: powierzchnia w m² / ha i obwód (wzory sferyczne).

W panelu warstw jest grupa **„Teren i ewidencja”** (WMS GUGiK, przezroczyste, nad każdym podkładem):
* **Działki ewidencyjne** z numerami (KIEG), od z15;
* **Punkty adresowe** (PRG), od z16;
* **Budynki z ewidencji** (KIEG), od z16.

Poniżej progu przybliżenia legenda „Co widzisz” podpowiada „przybliż”.

**„Co tu jest?”** — prawy klik na mapie (na telefonie długie przytrzymanie) otwiera kartę miejsca:
* współrzędne WGS84 (stopnie dziesiętne i DMS) oraz **PUWG 1992 (EPSG:2180)** — liczone w przeglądarce wzorem Gaussa–Krügera; zgodność z pyproj poniżej 2 cm, test `npm run test:terrain`;
* **wysokość n.p.m. i nachylenie** z kafli DEM z16: dekodowanie terrarium, interpolacja dwuliniowa, nachylenie metodą Horna z okna 3×3;
* **działka** z ULDK GUGiK: numer, obręb, gmina, powiat, województwo, identyfikator TERYT, powierzchnia z obrysu. Obrys jest rysowany na mapie. Usługa nie zwraca danych właściciela;
* najbliższy adres z kafla wektorowego (podkład Szczegółowa lub Ortofoto);
* skróty: Geoportal, Ortofoto, Widok 3D.

Wszystko działa bez kluczy i bez serwera: kafle i zapytania idą z przeglądarki prosto do źródeł (CORS). Tak samo działa to w demo statycznym.

Dokładność:
* NMT 1 m GUGiK ma błąd średni wysokości ok. 0,1–0,3 m na terenie otwartym, więcej w lesie i na skarpach. Mapterhorn kompresuje kafle WebP i podaje je z rozdzielczością ~1 m/piksel przy z16, więc karta podaje wysokość z dokładnością rzędu 0,5–1 m.
* Poza Polską źródłem jest Copernicus GLO-30 (ok. ±5 m).
* NMT to model terenu bez budynków i drzew: wysokość na dachu to wysokość gruntu pod budynkiem.

Ograniczenia:
* Ortofoto ma datę nalotu zależną od powiatu (zwykle 1–3 lata). To nie jest obraz bieżący; do bieżącej sytuacji służą warstwy satelitarne (Sentinel-1, FIRMS).
* W 3D warstwy aplikacji (siatka zagrożeń, obrysy, punkty deck.gl) są rysowane na poziomie morza. Na terenie płaskim to niewidoczne, w górach mogą się przesuwać względem podkładu. Mapa pokazuje o tym notkę; do dokładnej lokalizacji wyłącz 3D.
* Usługi GUGiK (ORTO, KIEG, PRG, ULDK) bywają wolne lub chwilowo niedostępne. Wtedy karta miejsca pisze „usługa niedostępna”, a mapa działa dalej bez tej warstwy.
* WMS BDOT10k i mapa topograficzna GUGiK nie mają CORS, więc nie są używane.
* Dane ewidencji w KIEG pochodzą z powiatów, a ich kompletność i aktualność jest różna.

## AI w terenie: trasy dojazdu, ewakuacja, miejsce dowodzenia, pożar z rzeźbą terenu

Przycisk **„AI: plan terenowy”** w karcie akcji (sekcja mapy taktycznej) liczy jednocześnie trzy rzeczy: trasy sił, plan ewakuacji oraz miejsce SD i PPS. Obserwator AI robi to samo sam, gdy zmienia się sytuacja: pożar lasu, zadysponowane siły, narysowana strefa, PPS lub zamknięcie albo hazmat. Przelicza nie częściej niż co 90 s.

Wynik ma dwie postacie:
* warstwy na mapie taktycznej;
* **propozycje** do decyzji dowodzącego: Przyjmij / Zmień / Odrzuć.

Po przyjęciu powstają zwykłe obiekty mapy (SD, PPS, miejsce zbiórki, droga ewakuacji, trasa) i wpis do dziennika. „AI” oznacza tu optymalizację na grafie dróg, model fizyczny i jawną ocenę wielokryterialną. Działa bez klucza, deterministycznie, a każdą liczbę da się wyjaśnić.

| Element | Metoda | Propozycja |
|---|---|---|
| **Graf dróg** | Węzły OSM (skrzyżowania, jednokierunkowe, `maxweight` / `maxheight`, mosty, brody, nawierzchnia, `access`), cała Polska: ok. 4,4 mln węzłów i 5,3 mln odcinków. A* dla pary punktów, Dijkstra wieloźródłowa dla wielu zastępów, 2 trasy alternatywne (kara ×1,6 na krawędzie poprzedniej) | — |
| **Profile pojazdów** | lekki 3,5 t / 2,8 m, średni 14 t / 3,2 m, ciężki 18 t / 3,4 m, drabina 16 t / 3,5 m, wóz dowodzenia 3,5 t / 2,9 m — **wartości typowe (założenie), do ustawienia w komendzie**. Limit z OSM poniżej profilu oznacza zakaz przejazdu | — |
| **Zamknięcia** | Strefa z mapy i „droga zamknięta”: zakaz. Zgłoszenia „droga zablokowana” z kolejki: kara czasu, dopóki dyżurny nie potwierdzi. Hazmat: okrąg zakaz, klin kara. Zasięg pożaru 1 h: zakaz, 3 h: kara. Zalew GFM: zakaz | — |
| **Dojazd sił** | Trasa każdego zastępu do zdarzenia, albo do PPS, jeśli jest wyznaczony. Przy pożarze i hazmacie **od nawietrznej**: kara ×3 w sektorze ±45° z wiatrem do 1,5 km. ETA uwzględnia wyjazd PSP 2 min, OSP 7 min | **zmiana trasy**, gdy na trasie jadącego zastępu pojawi się zamknięcie (z objazdem w minutach) |
| **Ewakuacja** | Ludność z budynków w strefie (Kontur). Miejsca zbiórki z OSM (szkoły, hale, domy kultury, remizy, kościoły, duże parkingi) poza strefą + 500 m. Przydział z pojemnością, korytarze z kierunkiem „od zagrożenia”, kolizje z trasami dojazdu sił | **plan ewakuacji** (miejsca zbiórki + drogi) |
| **Pożar na siatce 30 m** | Paliwo z ESA WorldCover (las C-3/M-1 wg BDL, trawy O-1b, woda i zabudowa niepalne), spadek z NMT, współczynnik FBP `SF = exp(3,533·(GS/100)^1,2)` pod górę. Czas dojścia z Dijkstry na komórkach, izochrony 1 / 3 / 6 h | **termin ewakuacji**: „decyzja najpóźniej za N min” = czas dojścia ognia − czas ewakuacji − zapas 30 min |
| **SD / wóz dowodzenia** | Kandydaci 200–1500 m od zdarzenia, poza strefą i sektorem z wiatrem. Ocena: linia wzroku po NMT (oczy 3 m, cel 2 m) ×3, przewaga wysokości ×1,5, miejsce postoju ×1,5, płaski teren ×1, dojazd ×1, odległość ×0,5 | **miejsce SD**: 3 warianty z uzasadnieniem, wybór wariantu w „Zmień” |
| **PPS** | 1–5 km, przy drodze ≥ secondary. Ocena: kierunek dojazdu sił ×2,5, droga główna ×2, postój ×2, nie na drodze ewakuacji ×2, dojazd ×1, płasko ×0,5 | **miejsce PPS** (przyjęcie zmienia cel tras) |

**Założenia ewakuacji** są jawne w panelu „Metoda i założenia”:
* powiadomienie i przygotowanie: 30 min;
* 2,5 os. na samochód;
* 2 m² na osobę w miejscu zbiórki, 100 os. dla obiektu bez obrysu;
* przepustowość pasa od 200 poj./h (droga leśna) do 1800 poj./h (autostrada) — to rząd wielkości, nie norma.

Wynik to przedział, np. „24–50 min”.

**Trasa A→B na mapie:** prawy klik → „Trasa stąd” / „Trasa tutaj”. Karta trasy pokazuje profil pojazdu, czas, długość, główne drogi, ostrzeżenia (bród, most z limitem, droga gruntowa) i alternatywy.
* Z serwerem liczy `GET /api/route` na grafie całej Polski.
* **W demo** liczy przeglądarka (Web Worker, A* w TypeScript) na wycinku grafu obszaru ćwiczeń (`data/routing/*.bin`, ok. 4 MB), z tymi samymi czasami co serwer.

**Ćwiczenia w demo:**
* „Wichura”: plan pożaru lasu z terminami ewakuacji wsi, wariantami SD i planem ewakuacji. Potem drzewo na drodze jadącego zastępu i propozycja objazdu.
* „Pożar budynku”: SD i PPS.
* „Wypadek autobusu”: PPS i SD przy dojeździe, a po hazmacie zamknięcia w trasowaniu.

**Dane i budowa:**
* `python -m pozoga.routing.graph build` buduje graf Polski (`data/derived/roads/graph.npz`, ok. 10–20 min z PBF Geofabrik).
* `… region NAZWA lon0 lat0 lon1 lat1` tworzy wycinek regionalny z POI.
* `python -m pozoga.export_static routing` tworzy wycinek dla przeglądarki.
* `python -m pozoga.demo_bundle terrain <checkout demo-ref>` dopisuje wycinki grafu, paliwo, kafle DEM i zabudowę obszaru ćwiczeń (dla ludności w planie ewakuacji) do paczki potoku demo.
* API: `GET /api/route`, `GET /api/route/profiles`, `GET|POST /api/live/incidents/{id}/terrain`, `GET /api/live/incidents/{id}/approach`.

Ograniczenia:
* **OSM nie zna wszystkich limitów mostów ani przejazdów.** Brak tagu oznacza brak ograniczenia, więc trasę ciężkiego wozu trzeba sprawdzić z wiedzą lokalną.
* Czasy przejazdu są bez sygnałów uprzywilejowania, korków i warunków (śnieg, wiatrołomy), z prędkości wg klasy drogi.
* **Model pożaru jest poglądowy:**
  * stały wiatr, bez kanałowania w dolinach;
  * bez działań gaśniczych, ognia wierzchołkowego i przerzutów;
  * paliwo z klasy pokrycia, a nie z mapy paliw.
* Termin ewakuacji to „najpóźniej”, a nie „bezpiecznie”.
* **Czas ewakuacji to szacunek** z założeń o powiadomieniu, liczbie aut i przepustowości. Nie uwzględnia osób bez samochodu ani ewakuacji obiektów (szpitale, DPS) — te wymagają osobnego planu.
* Linia wzroku SD liczona jest po rzeźbie terenu (NMT), **bez drzew i budynków**. Łączność radiowa nie jest modelowana; przewaga wysokości to tylko przesłanka.
* W demo trasa zaczyna się i kończy w najbliższym węźle grafu (do kilkudziesięciu metrów), a działa tylko w obszarze ćwiczeń.
* Przydział sił do wielu zdarzeń naraz (MILP) robi Optymalizator roju — zob. „Rój agentów AI”. Trasy i miejsca liczone są dla sił już zadysponowanych.

## Rój agentów AI: przedłużenie ręki dyżurnego SK i KDR

Jeden rój na serwerze, dwa widoki:
* **dyżurny SK** — sekcja „Rój agentów” w karcie zdarzenia: kto pracuje, co widzi, co zrobił sam i co proponuje;
* **KDR na miejscu** — przycisk „Widok KDR” w karcie zdarzenia: mapa taktyczna na cały ekran (tablet, telefon), dolny arkusz z 3 najważniejszymi propozycjami, wskaźniki (woda w cysternach, wiatr teraz → za 60 min, burza, rota najdłużej na miejscu, siły), czynności autopilota z „Cofnij” i szybki meldunek (dyktowanie głosowe tam, gdzie przeglądarka ma rozpoznawanie mowy).

**Takt roju** (co minutę, `coordinator.tick`; `POST /api/ai/observer/run` i `/api/swarm/incidents/{id}/tick` wymuszają takt):
1. percepcja: Prognosta, Zgłoszenia;
2. planiści: Dysponent, Teren, Woda, Hazmat, Medyk, Taktyka, Siły i odwody, Sytuacja, Optymalizator sił;
3. Krytyk na końcu.

Agenci dzielą się wiedzą przez **tablicę** (`swarm_fact`): fakt z terminem ważności, np. `wiatr_za_60`, `ogien_za_60`, `burza_eta` (Prognosta), `woda_min`, `potrzeby_woda` (Woda), `plan_sil` (Optymalizator). Każda propozycja ma podpis agenta, a każdy takt zostawia ślad (`swarm_trace`: czas, liczba czynności, błąd). Błąd jednego agenta nie zatrzymuje pozostałych.

| Agent | Co robi | Sam (autopilot) | Do decyzji człowieka |
|---|---|---|---|
| **Prognosta** | Wiatr teraz i za 60 min (prognoza godzinowa punktu zdarzenia albo prognoza ćwiczeniowa), komórka burzowa, zasięg ognia za 60 min z modelu na siatce z wiatrem prognozowanym | wpis „za ok. N min wiatr skręci…”, warstwa „ogień za 60 min” | — |
| **Woda** | Woda w cysternach zadysponowanych pojazdów i czas pracy na niej; punkty czerpania (hydranty i zbiorniki z OSM) po drogach; przetłaczanie albo dowóz | ostrzeżenie „woda na ok. N min” | **punkt wody**: do 3 wariantów z trasą, długością linii, odcinkami węża i pompami pośrednimi albo cyklem dowozu; przyjęcie rysuje punkt i linię na mapie |
| **Optymalizator sił** | MILP (HiGHS) na wielu zdarzeniach naraz: potrzeby z ramowych wytycznych, z prośby KDR w meldunku i cysterny od Wody; cel — pokrycie potrzeb ważone priorytetem zdarzenia, krótszy łączny dojazd, ≥ 1 gotowy zastęp PSP w każdej komendzie; porównanie z heurystyką „najbliższy wolny po kolei” | — | **plan sił**: tabela przydziałów z odznaczaniem wierszy; zastępuje oczekujące pojedyncze dysponowania tych samych potrzeb |
| **Krytyk** | SD / PPS / zbiórka w zasięgu ognia za 60 min albo w sektorze z wiatrem po zmianie (±45°, do 1,5 km; przy pożarach i hazmacie); ten sam zastęp w dwóch propozycjach; dysponowanie opróżniające komendę, gdy plan sił jest lepszy; ewakuacja po trasie dojazdu; propozycja liczona przy innym wietrze | wpis z uwagą | **korekta miejsca SD / PPS** (wariant z planu terenowego poza zagrożeniem); uwagi na kartach innych propozycji |
| Dysponent, Teren, Hazmat, Medyk, Taktyka, Siły i odwody, Zgłoszenia, Sytuacja | dotychczasowe moduły (obserwator, plan terenowy, hazmat, START, mapa taktyczna, pokrycie, kolejka, meldunki) — teraz jako agenci roju | wpisy, przypomnienia | jak dotąd |

**Autonomia** — poziomy, pakiet startowy przy zgłoszeniu, okno potwierdzenia i bezpieczniki opisuje sekcja „Autonomia AI” niżej. Dziennik jest niezmienialny, więc cofnięcie wpisu nie kasuje go: oznacza go jako wycofany (przekreślony, z godziną i osobą).

**Priorytety** — przy limicie oczekujących propozycji ważniejsza wypycha najmniej ważną (status „wygasła: ustąpiła ważniejszej”):
życie ludzi (termin ewakuacji, plan ewakuacji, plan sił, dysponowanie) > bezpieczeństwo ratowników (zmiana trasy, podmiana, korekta SD/PPS) > rozwój zdarzenia (punkt wody, SD, PPS) > logistyka > dokumentacja (wpisy, przypomnienia).

**Założenia** (jawne w treści propozycji; do zmiany w `POZOGA_SWARM_WATER` jako JSON):
* zbiornik: z oznaczenia w nazwie pojazdu (np. „GBA 2,5/16”), inaczej GCBA 5000 l, GBA 2500 l — **założenie, do ustawienia w komendzie**;
* prąd gaśniczy 200 l/min; liczba prądów z ewidencji zdarzenia, a bez niej 1 prąd na zastęp na miejscu — założenie;
* próg ostrzeżenia: woda na mniej niż 20 min;
* odcinek węża 20 m, pompa pośrednia co 400 m (zależy od terenu), przetłaczanie do 1,5 km, dalej dowóz; napełnienie cysterny 8 min; punkty wody w promieniu 3 km;
* istotna zmiana wiatru: ≥ 45° albo ≥ 15 km/h (`POZOGA_SWARM_WIND_DEG`, `POZOGA_SWARM_WIND_KMH`);
* waga priorytetu zdarzenia w planie sił: 3 / 2 / 1, ×1,5 przy osobach poszkodowanych.

**Ćwiczenia w demo** (odtwarzacz składa takty roju z nagrania; przełączniki poziomów i „Cofnij” działają lokalnie):
* „Pożar budynku”: prognoza ćwiczeniowa — wiatr się odwraca i niesie dym na stanowisko dowodzenia → Krytyk proponuje przeniesienie SD; po zgłoszeniu 4 prądów woda spada poniżej 20 min → Woda proponuje hydrant z przetłaczaniem.
* „Wichura”: front burzowy za ok. 40 min (Prognosta), nowe zdarzenie przy pożarze lasu → Optymalizator daje jeden plan dla dwóch zdarzeń i porównuje go z heurystyką „najbliższy wolny” (łączny dojazd, komendy bez gotowego zastępu PSP).
* „Wypadek autobusu”: po hazmacie i skręcie wiatru Krytyk przenosi SD; ćwiczenie cofa auto-wpis Prognosty i przełącza go na „tylko propozycje”.

API: `GET /api/swarm/agents`, `GET /api/swarm/incidents/{id}`, `GET /api/swarm/area?area_id=`, `POST /api/swarm/autonomy`, `POST /api/swarm/proposals/{id}/undo`, `POST /api/swarm/incidents/{id}/exercise-forecast` (prognoza ćwiczeniowa: wiatr, burza — oznaczona jako dane ćwiczeniowe).

Ograniczenia:
* **OSM nie zna wydajności większości hydrantów** — karta mówi „wydajność nieznana”; sprawność hydrantu trzeba sprawdzić na miejscu.
* Prognoza na 60 min to szacunek z prognozy godzinowej dla punktu (bez lokalnych efektów terenu); zasięg ognia — z poglądowego modelu na siatce, bez działań gaśniczych.
* Optymalizator widzi tylko **gotowe zastępy z rejestru** i czasy dojazdu z grafu dróg; nie zna obsady, stanu technicznego ani zadań spoza systemu.
* Agenci są regułowi i optymalizacyjni (offline, deterministyczni). Dostawca LLM, jeśli jest skonfigurowany na serwerze, może tylko przeredagować tekst — nie zmienia liczb ani decyzji.

## Autonomia AI: od zgłoszenia do potwierdzenia, na każdym szczeblu

AI pracuje samo **od chwili zgłoszenia**, ale wykonuje sama tylko to, co **da się w pełni cofnąć**. Każda taka czynność ma znacznik **„AI — do potwierdzenia”**, odliczanie okna, **„Potwierdź”** i **„Cofnij”**. Człowiek może w każdej chwili obniżyć poziom dla agenta, zdarzenia, komendy albo województwa.

**Pakiet startowy** (agent „Dowodzący wstępny”, uruchamiany od razu przy utworzeniu zdarzenia, bez czekania na takt):
1. **siły** — zestaw wg ramowych wytycznych dysponowania; gdy wytyczne nie obejmują zdarzenia bez doprecyzowania (np. pożar budynku bez kodu obiektu), N najbliższych zastępów (`sily_bez_wiersza` — założenie komendy);
2. **strefa wstępna** — okrąg z tabeli `data/pakiet_startowy.json`, przy substancji z opisu (UN, tablica ADR) z **klinem z wiatrem**; przy pożarze lasu — izochrona z modelu na siatce. To **rysunek „wstępna — do weryfikacji KDR”, a nie odległość normatywna**: promienie są założeniami do ustawienia w komendzie (wartości w repozytorium są ćwiczeniowe). Strefę hazmat KDR nadal wyznacza wyłącznie jego wpis;
3. **plan terenowy** — trasy dojazdu, SD i PPS (wariant 1 z 3), plan ewakuacji z miejscem zbiórki, gdy w strefie mieszkają ludzie;
4. **lista działań** dla rodzaju zdarzenia (przypomnienie).

**Pilne zgłoszenie** (zagrożenie życia albo priorytet 1) z kolejki staje się zdarzeniem od razu (agent Zgłoszenia), a to uruchamia pakiet. Rodzaj zdarzenia wynika z kategorii i treści — pożar, substancja albo czad w treści wygrywają z kategorią szkody wichurowej (reguła jawna, nie model).

| Poziom | Co AI robi samo | Co czeka na człowieka |
|---|---|---|
| **auto** (domyślnie) | czynności odwracalne: zadysponowanie (z rejestrem skutków), strefa wstępna, SD / PPS, trasy, plan ewakuacji jako plan, punkt wody, wpisy, meldunki zbiorcze | czynności nieodwracalne i wstrzymane bezpiecznikiem |
| **auto wpisy** | wpisy i przypomnienia | wszystkie czynności operacyjne |
| **propozycje** | nic | wszystko |
| **wył.** | agent nie pracuje | — |

**Zawsze czeka na człowieka** (niezależnie od poziomu): polecenie ewakuacji ludności i termin ewakuacji, komunikaty na zewnątrz, scalenie zgłoszeń, zakończenie zdarzenia, sprowadzenie sił spoza województwa.

**Cofnięcie** odwraca skutki z rejestru (`ai_proposal.effects`): zastęp odwołany (wpis „[odwołany]”, zdarzenie wraca do „zgłoszone”, gdy nie ma innych sił), obiekty mapy zdjęte, status przywrócony, przydział zgłoszenia zdjęty. **Okno potwierdzenia** — domyślnie 10 min (`POZOGA_AUTONOMY_CONFIRM_MIN`). Po oknie czynność **zostaje** (cofnięcie zadysponowania z opóźnieniem byłoby groźniejsze niż pozostawienie), a lista „Teraz” pokazuje „niepotwierdzone czynności AI”. Na mapie obiekty z czynności AI mają przerywany fioletowy kontur i etykietę, dopóki ktoś ich nie potwierdzi.

**Bezpieczniki** (czynność zostaje propozycją z powodem w treści):
* najwyżej 6 zastępów zadysponowanych przez AI na zdarzenie (`POZOGA_AUTONOMY_MAX_UNITS`);
* w komendzie macierzystej zostaje ≥ 1 gotowy zastęp PSP. Rezerwa liczona w samochodach gaśniczych: jednostka w rejestrze to cała JRG, a zadysponowanie zabiera z niej jeden zastęp (założenie modelu);
* zastęp spoza województwa zdarzenia — decyzja KW / KCKRiOL;
* zdarzenie bez lokalizacji w podziale administracyjnym albo bez ustalonego rodzaju — bez autonomicznych sił.

**Poziom dziedziczy się**: zdarzenie → gmina → KP → województwo → kraj → globalnie; „*” oznacza wszystkich agentów. W karcie zdarzenia (sekcja „Rój agentów”) są przełączniki dla agenta oraz dla **całej komendy** i **całego województwa** („jak wyżej” usuwa ustawienie). Domyślny poziom: `POZOGA_AUTONOMY_DEFAULT` (bazowy), `POZOGA_AUTONOMY_REAL` (tryb rzeczywisty); `POZOGA_AUTONOMY_ON_CREATE=0` wyłącza pakiet przy utworzeniu (powstaje w najbliższym takcie).

**Szczeble:**
| Szczebel | Agent | Samo (odwracalne) | Do decyzji |
|---|---|---|---|
| KDR (zdarzenie) | Dowodzący wstępny, Teren, Woda, Krytyk, Taktyka | strefa wstępna, SD / PPS, punkt wody, wpisy | ewakuacja ludności, zakończenie |
| SK KP | Dysponent, Zgłoszenia, Siły | pakiet startowy, zdarzenie z pilnego zgłoszenia, przydział z kolejki | siły spoza KP z innego województwa |
| SK KW | **Koordynator KW**, Optymalizator | plan sił MILP osobno dla każdej KP/województwa, **meldunek zbiorczy KW** co godzinę | — |
| KCKRiOL | **Koordynator krajowy** | **zadania dla SK KW** z rekomendacji 72 h (zagrożenie ≥ wysokie), dzienny raport krajowy | moduły krajowe, pomoc międzynarodowa |

API: `GET /api/swarm/autonomy?incident_id=&area_id=`, `POST /api/swarm/autonomy` (agent albo „*”, poziom albo „inherit”, zdarzenie albo obszar), `POST /api/swarm/proposals/{id}/confirm`, `POST /api/swarm/confirm-all`, `GET /api/swarm/unconfirmed?area_id=&overdue=`, `POST /api/swarm/proposals/{id}/undo`.

**Ćwiczenie w demo „Zgłoszenie od zera — AI samodzielnie”:** pilne zgłoszenie pożaru domu z ludźmi → zdarzenie i pakiet w tej samej chwili; cysterna z benzyną (tablica 33/1203) → strefa i klin, plan ewakuacji; trzecie zdarzenie → meldunek zbiorczy KW; cofnięcie dalekiego zastępu; przełączenie komendy na „propozycje” → czwarte zdarzenie dostaje tylko propozycje. W odtwarzaczu „Cofnij”, „Potwierdź” i przełączniki poziomów działają lokalnie. Istniejące trzy ćwiczenia pracują na poziomie „auto wpisy” (jak dotąd: decyzje podejmuje oglądający).

Ograniczenia: rejestr sił zna jednostki (JRG, OSP), a nie pojedyncze samochody — zadysponowanie zajmuje całą jednostkę w systemie. Promienie stref wstępnych i liczba zastępów bez wiersza wytycznych to założenia, nie normy. Zadania KCKRiOL wynikają z modelu zagrożeń 72 h i mają jego ograniczenia.

## Pogoda w miejscu zdarzenia, obiekty ważne dla PSP i AI tylko z danych

**Zasada:** AI nie sugeruje niczego bez podstawy w danych. Każda propozycja ma listę „Na podstawie”, czyli rekordy:
źródło, identyfikator, czas danych, wartość i metoda. Propozycja bez takich rekordów jest **odrzucana przy zapisie** i trafia
do dziennika `ai_rejected`. Wartości z ustawień komendy mają etykietę „założenie” i zmienną środowiskową.

### Pogoda: pomiar przed prognozą, prognoza ze zmierzonym błędem

* **Pomiar (0–1 h).** Najbliższe stacje z trzech źródeł, każda z odległością, wiekiem pomiaru i wysokością:
  * IMGW-PIB synop: co godzinę, ~60 stacji;
  * IMGW-PIB telemetria: co 10 min, ~790 posterunków; każde pole ma swój czas pomiaru, więc stary poryw nie udaje
    bieżącego;
  * DWD: obserwacje 10-min ze stacji niemieckich przy granicy zachodniej;
  * ČHMÚ: obserwacje 10-min ze stacji czeskich przy granicy południowej (Sudety, Śląsk, Beskidy; `ingest/chmi_obs.py`).

  Stacja dalej niż 25 km albo pomiar starszy niż 30 min (synop 70 min) daje etykietę „brak bliskiej obserwacji”, bez
  podstawiania wartości. Progi `POZOGA_OBS_KM` i `POZOGA_OBS_AGE_MIN` to założenia.
* **Prognoza (1–48 h).** ICON-D2 (2,2 km) pobierany wprost z DWD Open Data, w GRIB2, co 3 h.
  * Wschodnia część kraju leży poza obszarem ICON-D2 (≈ 20° E). Tam działa ICON-EU (6,5 km) z etykietą „model zgrubny”.
  * Pola: wiatr, kierunek, poryw, temperatura, wilgotność, opad.
  * Open-Meteo zostaje tylko jako zapas z etykietą „licencja niekomercyjna”.
* **Korekta błędu (prosty MOS).** Liczy się średnią różnicę prognoza − pomiar z 7 dni na stacjach do 50 km, osobno dla
  wyprzedzeń 0–6, 7–12, 13–24 i 25–48 h.
  * Korekta działa tylko przy ≥ 24 parach (`POZOGA_MOS_MIN_PAIRS`, promień `POZOGA_MOS_RADIUS_KM`). W przeciwnym razie pokazujemy surowy model z etykietą „bez korekty błędu”.
  * Surowa wartość zawsze zostaje obok skorygowanej.
* **Weryfikacja codzienna** (`wx_skill`): MAE i obciążenie per model, pole, stacja i wyprzedzenie. W karcie zdarzenia
  przy prognozie widać „zmierzony błąd z N dni”.
  * Pierwszy pomiar (5.12.2026, ICON-EU, 30 stacji, 0–6 h): temperatura ±0,6 °C, wiatr ±0,6 m/s, kierunek ±20°,
    wilgotność ±1,8 %.
  * To jedna doba, więc nie jest to jeszcze ocena modelu. Wiarygodna statystyka będzie po kilku tygodniach.
* **Pomiar co godzinę bez serwera** (`.github/workflows/wx-hourly.yml`, `weather/hourly.py`). Potok w GitHub Actions
  co godzinę:
  * pobiera obserwacje IMGW (synop, telemetria), DWD i ČHMÚ;
  * pobiera nowy bieg ICON-D2 / ICON-EU z 00/06/12/18 UTC;
  * zapisuje prognozę na stacjach i liczy `wx_skill` dla doby wczorajszej i bieżącej.

  Stan (obserwacje z 3 dni, prognozy, `wx_skill`) jest trzymany jako asset wydania `wx-skill`. Bezpiecznik: przebieg,
  po którym historia `wx_skill` jest krótsza niż przed nim, nie nadpisuje stanu.

  Codzienne demo pokazuje w karcie pogody tabelę „Zmierzony błąd prognozy (N dni)”. Do 30 dni ma etykietę
  „miara wstępna”.
* **Reguły parowania prognozy z pomiarem:**
  * wartości chwilowe (wiatr, kierunek, temperatura, wilgotność): pomiar najbliższy pełnej godzinie, najwyżej
    ±10 min (założenie `INST_TOL_MIN`);
  * poryw i opad: tylko godziny z ≥ 5 pomiarami 10-min.

  Telemetria IMGW odpytywana raz na godzinę daje więc tylko wartości chwilowe.
* **Niepewność.** Gdy ICON wychodzi poza przedział p10–p90 prognozy zespołowej ECMWF ENS, prognoza dostaje etykietę
  „prognoza niepewna”.
* **Nieaktualne źródła.** Przeterminowane źródło (`sources.py`: synop, telemetria, DWD, ICON-D2, ICON-EU) wyłącza autonomię.
  Propozycja oparta na takich danych zostaje propozycją z etykietą „dane nieaktualne” i nie wykonuje się sama.

**API:**
* `GET /api/wx/point?lat=&lon=&hours=`: pomiar, prognoza, etykiety, źródła;
* `GET /api/wx/skill?days=30`.

**Narzędzie asystenta:** `pogoda_w_punkcie`.

### Obiekty, o których straż musi wiedzieć

Katalog `backend/pozoga/data/obiekty_psp.json` ma 6 kategorii i ~55 rodzajów. Przy każdym rodzaju jest źródło, reguła
wyboru i ogólne „dlaczego”, bez wartości normatywnych.

| Kategoria | Przykłady rodzajów | Źródła |
|---|---|---|
| Ludzie: ewakuacja i ratowanie | szpitale, DPS, placówki opiekuńcze, szkoły, przedszkola, zakłady karne, budynki wysokie (≥ 10 kondygnacji) i wysokościowe (≥ 19), hotele, obiekty sakralne, kina i teatry, kluby, hale i stadiony, centra handlowe, uczelnie, muzea, dworce | OSM, BDOT10k, RSPO/SIO (szkoły, przedszkola, ośrodki z zakwaterowaniem, bursy) |
| Materiały niebezpieczne | zakłady Seveso (ZDR/ZZR), bazy paliw, stacje paliw / LPG / CNG / LNG, zbiorniki gazu i paliw, stacje gazowe, biogazownie, oczyszczalnie, składowiska odpadów, złomowiska | GIOŚ, OSM, BDOT10k |
| Pożar i wybuch | duże magazyny (≥ 2000 m², założenie), silosy, tartaki, farmy PV, magazyny energii, stacje ładowania, elektrownie, stacje WN | BDOT10k, OSM |
| Dziedzictwo | zabytki, drewniane obiekty sakralne | NID (rejestr zabytków nieruchomych), OSM |
| Infrastruktura krytyczna | SUW, zapory, węzły i maszty łączności, lotniska, porty, pogotowie, policja, kopalnie | OSM |
| Woda i dostęp | tunele, mosty (oraz hydranty, punkty czerpania i lądowiska w warstwach operacyjnych) | OSM |

**BDOT10k (GUGiK)** jest pobierany per powiat: tylko warstwa budynków, przez zakresy HTTP, bez całych paczek. Daje funkcję
budynku, liczbę kondygnacji, powierzchnię zabudowy i identyfikator EGiB. Wczytane jest **woj. pomorskie**: 20 powiatów,
12 740 budynków z katalogu. Ten sam kod uruchomiony z innym kodem TERYT obsługuje resztę kraju.

**Rejestry państwowe** (`ingest/rejestry.py`, `python -m pozoga.ingest.rejestry 22|all`):
* **NID**, rejestr zabytków nieruchomych: budynki z funkcją, materiałem, datowaniem i numerem rejestru. Drewniany
  kościół, kaplica albo cerkiew to „drewniany obiekt sakralny”.
* **RSPO/SIO**, wykaz szkół i placówek, stan 30.09.2025: szkoły, przedszkola, ośrodki z zakwaterowaniem i bursy, z
  liczbą uczniów. Placówki pod jednym adresem są jednym obiektem.

Rejestry nie mają współrzędnych, więc adres geokoduje GUGiK UUG. Wynik spoza powiatu albo gminy wpisu jest
odrzucany, bo nazwy miejscowości się powtarzają.

Na mapę trafia tylko trafienie do **numeru adresowego**. Wpisy z położeniem przybliżonym (ulica, miejscowość) nie są
rysowane w środku wsi. Są policzone w `registry_coverage` i pokazane w kompletności (`rejestry_poza_mapa`).

Woj. pomorskie:

| Rejestr | Wpisy | Na mapie | Tylko ulica / miejscowość | Brak |
|---|---|---|---|---|
| NID | 3134 | 2010 | 232 / 888 | 4 |
| SIO | 2166 | 2057 | 83 / 23 | 3 |

**Kontrola z OSM i BDOT10k:**
* kościoły NID: 254 z 267 leżą do 100 m od kościoła z OSM;
* szkoły SIO: 896 z 983 leżą do 150 m od szkoły z OSM, mediana 19 m;
* najdalsze szkoły SIO to szkoły wiejskie, których brak w OSM. Rejestr uzupełnia tu mapę.

**Kompletność jest jawna** (`GET /api/objects/psp/catalog?bbox=`). Dla każdego rodzaju:
* liczba z każdego źródła;
* liczba budynków BDOT10k z odpowiednikiem w OSM do 150 m;
* „rozbieżność — do weryfikacji”, gdy źródła różnią się o > 30 %;
* „brak danych w źródłach”, gdy nic nie ma.

BDOT10k liczy budynki, a OSM obiekty, więc liczby nie są wprost porównywalne. W UI i odpowiedziach asystenta zawsze stoi:
„OSM nie jest kompletny; brak obiektu na mapie ≠ brak obiektu w terenie”.

**Wpięcie w analitykę:**
* karta zdarzenia: obiekty w promieniu 1 km, kategoriami, ze źródłem i potwierdzeniem w drugim źródle;
* narzędzie asystenta `obiekty_w_poblizu`;
* **Krytyk (reguła 8):** strefa zagrożenia na mapie obejmuje obiekt z kategorii „ludzie” albo „materiały” → pozycja
  „Do decyzji” z nazwą obiektu, źródłem i identyfikatorem.

**API:** `GET /api/objects/psp?lat=&lon=&km=&categories=`.

### AI tylko z danych

* **Propozycje.** `proposals.create` składa podstawę (`ai/evidence.py`) z jawnych rekordów agenta i z parametrów, które same
  są danymi: czas dojazdu z grafu, zgłoszenie z kolejki, wiersz wytycznych.
  * Bez rekordów propozycja jest odrzucona.
  * Zewnętrzny agent (REST, rola `asystent`) musi podać `podstawa: [{zrodlo, rekord, czas, wartosc, metoda}]`.
  * Asystent w czacie może proponować dopiero po sprawdzeniu danych narzędziem.
* **Czat.** Po każdej odpowiedzi walidator sprawdza, czy każda liczba występuje w wynikach narzędzi z tej rozmowy (z
  dokładnością do zaokrąglenia). Liczba spoza danych dostaje uwagę „Nie potwierdzone danymi narzędzi” i wpis w dzienniku.
* **UI.** Przy każdej propozycji i pozycji AI w „Do decyzji” jest rozwijane „Na podstawie” z etykietami „ćwiczenie”,
  „założenie”, „dane nieaktualne” i „prognoza niepewna”.
  * Brak zapisanych danych źródłowych jest pokazany wprost.
  * Test e2e `sources-evidence` sprawdza to w ćwiczeniu demo.
* **Audyt stałych.** Progi Krytyka (sektor z wiatrem 45°, 1,5 km) i prędkość przejazdu bez grafu (50 km/h) to założenia.
  Ustawia się je zmiennymi `POZOGA_CRITIC_SECTOR_DEG`, `POZOGA_CRITIC_SECTOR_M` i `POZOGA_MOVE_SPEED_KMH`.

### Czego nie mamy i skąd to wziąć

| Brak | Dlaczego | Skąd |
|---|---|---|
| RPWDL: szpitale, DPS, ZOL z liczbą łóżek | rejestr nie ma otwartego wydania do pobrania (tylko wyszukiwarka) | wniosek o udostępnienie do CeZ albo dane z KW PSP / wojewody; do tego czasu OSM i BDOT10k |
| Obiekty z dokumentacją ratowniczą, operacyjne plany obiektów | dane PSP, nie są otwarte | SWD PSP / KM-KP PSP (import CSV z id, adresem, kategorią) |
| Rzeczywista sieć hydrantów z wydajnością | dane przedsiębiorstw wodociągowych | umowy z wodociągami; w demo hydranty z OSM z etykietą kompletności |
| Awarie sieci energetycznej Enea, Energa, Stoen; oficjalne API OSD | PGE i Tauron są już na mapie (usługi map wyłączeń, nieoficjalne — etap Y5); pozostali tylko wyszukiwarki | porozumienie z operatorem albo krajowy rejestr wyłączeń |
| Strefy obciążenia śniegiem per powiat | mapa stref PN-EN 1991-1-3 NA nie jest dostępna jako dane; przesiew dachów liczony względem strefy 1 (założenie) | strefy z norm (PKN, płatne) przypisane do gmin + wysokość z NMT |
| Obserwacje wyładowań (PERUN) | system IMGW nie jest publiczny | umowa z IMGW-PIB; dziś tylko prognoza LPI z ICON-D2 |
| Wykrycia ognia z satelity geostacjonarnego (MTG FCI, co 10 min) i wyładowania MTG Lightning Imager | dane EUMETSAT (CC BY 4.0) wymagają bezpłatnego konta i pary kluczy API; kluczy nie dodano (etap Y4 pominięty) | konto na eoportal.eumetsat.int, kolekcje `EO:EUM:DAT:0682` i `EO:EUM:DAT:0691`; klucze jako sekret środowiska i repozytorium, potem moduł `ingest/eumetsat.py` (wykrycia do potoku FIRMS, warstwa wyładowań) |
| Utrudnienia i zamknięcia dróg krajowych GDDKiA | DATEX II (KPD) wymaga umowy i certyfikatu; usługa Geoportalu bez opublikowanego adresu | umowa z KPD albo adres usługi „Utrudnienia drogowe GDDKiA” od GUGiK |
| Stacje słowackie, litewskie, białoruskie, ukraińskie przy granicy | brak otwartych strumieni 10-min o znanym formacie | SHMÚ (Słowacja) do sprawdzenia; wschód bez otwartych danych |

* ICON-D2 nie sięga wschodniej Polski; tam działa ICON-EU z etykietą „model zgrubny”.
* Korekta błędu i statystyka weryfikacji rosną z każdą godziną pracy potoku `wx-hourly`.
* **Siatka Delta i nowcast nadal korzystają z Open-Meteo** (licencja niekomercyjna). Przejście na ICON z DWD i ECMWF
  wymaga ponownej kalibracji progów na interwencjach KSRG, bo progi dobrano na danych Open-Meteo. Z tego powodu nie
  przełączyliśmy źródła bez kalibracji. To osobny krok.
* **Modele skutków dla podtopień i opadów śniegu** są wytrenowane, ale na teście 2025 przegrywają z progami (CSI):
  * podtopienia, poziom 3: 0,156 wobec 0,212;
  * śnieg, poziom 2: 0,235 wobec 0,281.

  Zgodnie z regułą zostają progi. Model jest używany tylko dla wichur.
* **Awaria obiektu nie jest prognozowana**, bo nie ma otwartych danych o awariach. Rekomendacja „Infrastruktura
  krytyczna w strefie” podaje prawdopodobieństwo **zagrożenia** w komórkach z obiektami (ECMWF ENS albo model skutków
  na ENS). Etykieta mówi wprost: „to nie jest prawdopodobieństwo awarii obiektu”.

## Gotowe plany: raport i mapa dla każdego zagrożenia; wyspa poleceń (tekst i głos)

### Plan reagowania dla zagrożenia z prognozy 72 h

Dla każdej pary **obszar × zagrożenie** z rekomendacjami w wydaniu Delta system składa jeden dokument
(`backend/pozoga/delta/response_plan.py`). Plan nie wymyśla niczego nowego. Zbiera to, co silnik już policzył.

| Sekcja | Co zawiera | Na podstawie |
|---|---|---|
| Sytuacja | poziom, okno czasowe i dzień szczytu, powody, szansa z prognozy zespołowej, świeżość źródeł | wydanie Delta, ECMWF ENS, stan źródeł |
| Skutki | ludność i budynki w strefie, obiekty PSP wg kategorii (przy powodzi najpierw te w strefie Q 1%), infrastruktura krytyczna | siatka H3, ISOK, OSM, BDOT10k, rejestry |
| Siły | jednostki PSP z czasem dojazdu do strefy, OSP KSRG w strefie i obok, bilans sprzętu, luki pokrycia, proponowane przesunięcia | rejestr sił (w demo: dane przykładowe), czasy dojazdu, MILP |
| Działania wg faz | teraz / przed szczytem / w trakcie — tylko działania z rekomendacji silnika, każde ze źródłem | rekomendacje Delta |
| Decyzje | lista rekomendacji z ich identyfikatorami; przyjęcie i odrzucenie przez obecne statusy | rekomendacje Delta |
| Ograniczenia danych | kompletność OSM, brak RPWDL, dane przykładowe, założenia | opis źródeł |

Na górze raportu są 3 zdania: co, gdzie i kiedy, oraz najważniejsza decyzja. Wartości normatywne, np. minimalny sprzęt
na zagrożenie czy 30 min dojazdu, mają etykietę **„założenie”**. Mapa planu pokazuje:
* komórki strefy z poziomem;
* luki pokrycia (fioletowa obwódka) i brak dojazdu przy zalanych drogach (ciemna obwódka);
* obiekty w kolorze kategorii i infrastrukturę;
* jednostki i linie przesunięć.

API: `GET /api/plans?scope=&scenario=` (lista) i `GET /api/plans/delta/{obszar}/{zagrożenie}`. Każdy plan powstaje
w ok. 0,1–0,2 s.

### Plan działań dla trwającego zdarzenia

`backend/pozoga/incident_plan.py` składa plan z karty zdarzenia i obrazu taktycznego:
* rozpoznanie (rodzaj, P/MZ/AF, klasa wielkości) i warunki (pogoda w punkcie z błędem prognozy);
* zagrożenia: strefy, rozprzestrzenianie z etykietą „założenie”, hazmat, Seveso;
* siły według ramowych wytycznych: wymagane, zadysponowane, brakujące;
* ludzie i obiekty w strefie, woda;
* dojazd, ewakuacja, SD/PPS, lista działań ze słownika PSP i otwarte propozycje AI.

API: `GET /api/plans/incident/{id}`. W demo nagrania ćwiczeń zapisują migawkę planu przy każdej zmianie obrazu
taktycznego, więc plan zmienia się razem z akcją.

**Gdzie w interfejsie:**
* karta rekomendacji: „Plan reagowania: raport i mapa →”;
* karta zdarzenia: „Plan działań: raport i mapa →”;
* zakładka **„Plany”** w prawym panelu mapy;
* polecenie na wyspie.

Raport ma „Pokaż na mapie” i „Drukuj / PDF” (A4 z mapą). Adres `#/mapa/{obszar}?plan={id}` otwiera plan z linku.

**W demo** pełna treść planów prognozy obejmuje zagrożenia ≥ wysokie: wszystkie z wydania dziennego i do 40 na
scenariusz. Pozostałe są na liście z dopiskiem, że pełna treść jest tylko na serwerze.

### Wyspa poleceń

Pole „Powiedz albo wpisz polecenie…” u dołu każdego ekranu. Na mapie leży nad osią czasu, na telefonie nad dolną belką.
**Ctrl+M**: krótkie naciśnięcie przechodzi do pola, przytrzymanie włącza mówienie. Polecenia rozpoznaje silnik reguł
w przeglądarce (`web/src/agent/intents.ts`). Rozumie odmianę („w Kartuzach”, „w powiecie kartuskim”, „Nowym Sączu”)
i literówki. Nazwy miejsc szuka tą samą wyszukiwarką co Ctrl+K, bez rozróżniania polskich znaków. Działa bez serwera
i bez klucza do modelu językowego.

| Grupa | Przykłady | Wykonanie |
|---|---|---|
| Widok | „otwórz sztab”, „pokaż powiat kartuski”, „co się dzieje w Gdańsku”, „przybliż” | od razu, z „Cofnij” |
| Warstwy i podkład | „włącz radar”, „wyłącz ostrzeżenia”, „widok powódź”, „ortofoto” | od razu, z „Cofnij” |
| Plany | „plan dla powodzi w Nowym Sączu”, „plan zdarzenia 12”, „drukuj plan”, „zamknij plan” | od razu: raport + warstwa planu |
| Pytania | „jaka pogoda przy dwunastce”, „ile szkół jest w strefie?” | do asystenta AI (odpowiedź z danych, z podstawą) |
| Działania | „zadysponuj najbliższy zastęp do zdarzenia 12”, „wyślij GBA do zdarzenia 4”, „zakończ zdarzenie 12” | **tylko propozycja** |

Zasady bezpieczeństwa:
* **Działanie nigdy nie wykonuje się samo.** Wyspa pokazuje kartę, a w niej dokładnie: którą jednostkę, do którego
  zdarzenia, czas dojazdu i skutek w dzienniku akcji.
* Wykonanie następuje dopiero po „Potwierdź” albo po poleceniu „potwierdzam”. „Anuluj” odrzuca propozycję.
* Nowa propozycja zastępuje poprzednią niepotwierdzoną, więc naraz czeka tylko jedna decyzja.
* Rozpoznany tekst jest zawsze pokazany dosłownie.
* Każde polecenie trafia do dziennika poleceń w przeglądarce (`pozoga.island.log`, ostatnie 200): tekst, źródło
  (tekst/głos), rodzaj i wynik. **Nagrania głosu nie są zapisywane.**
* Niezrozumiałe polecenie daje odpowiedź „Nie rozumiem” i 3 przykłady.
* W demo działania na zdarzeniach działają w ćwiczeniu na żywo, bo poza nim demo jest tylko do odczytu.

**Głos lokalnie, nie w chmurze.** Rozpoznawanie mowy to Whisper base, wielojęzyczny i skwantowany (77 MB). Działa
w przeglądarce przez transformers.js (ONNX, WASM) w osobnym wątku (`web/src/agent/voice.ts`, `whisper.worker.ts`).
* Nagranie trwa najwyżej 15 s, jest przetwarzane w pamięci karty i nie wychodzi z urządzenia.
* Z sieci pobierany jest tylko model, jednorazowo. Przy budowie trafia do `/models/` na tej samej domenie
  (`web/scripts/fetch-whisper.mjs`: przypięta rewizja, sprawdzenie sha256). Zapasowo pobiera się z Hugging Face.
  Potem leży w pamięci przeglądarki.
* Opcjonalna odpowiedź głosem używa `speechSynthesis` tylko z głosem zainstalowanym lokalnie (`localService`).

Pomiar w teście `e2e/island-voice.cjs`: Chrome z fałszywym mikrofonem i polskimi nagraniami z syntezy Piper
(głos `pl_PL-gosia-medium`).
* Rozpoznanie trwa ok. 3,5–4,5 s na CPU kontenera testowego.
* W 4 przebiegach intencja była trafna w 6–7 z 8 poleceń, a pełny efekt (właściwe miejsce lub widok) w 5–7 z 8.
  Wynik zmienia się między przebiegami, bo rozpoznanie mowy nie jest deterministyczne. Test ma próg 60% trafnych intencji.
* Typowe błędy: „Pokaż pobiet kartuski”, „Odwórz stup”, „Pokażę wydańsko”. Silnik poprawia zniekształcone czasowniki
  („Płącz radar” → włącz radar, „Podwierdziam” → potwierdzam) i formy „powiat”. Nie zgaduje nazw zniekształconych bardziej.
* **Uczciwie:** syntetyczny głos to nie dyżurny w hałasie. Whisper base po polsku myli nazwy własne. Dokładność na
  prawdziwych nagraniach trzeba sprawdzić ręcznie (lista w `docs/testy_reczne.md`, sekcja H). Lepszą dokładność da
  większy model (Whisper small, ok. 250 MB) kosztem czasu pobrania.
* Działania i tak nie wykonają się z samego rozpoznania mowy: zawsze czekają na potwierdzenie.

## Obiekty ważne dla PSP w całej Polsce

Mapa pokazuje obiekty z katalogu PSP (6 kategorii, ok. 55 rodzajów) w każdym powiecie. Nie pokazuje każdego z ok.
15 mln budynków: tylko te, o których dyżurny i KDR muszą wiedzieć.

**Stan na 6.12.2026: 350 355 obiektów, w tym 89 648 potwierdzonych w ≥ 2 niezależnych źródłach.**

| Kategoria | Obiekty | Potwierdzone |
|---|---|---|
| Ludzie: ewakuacja i ratowanie | 178 475 | 64 497 |
| Zabytki | 53 204 | 10 065 |
| Pożar i wybuch | 51 777 | 704 |
| Infrastruktura krytyczna | 26 988 | 8 292 |
| Materiały niebezpieczne | 23 663 | 6 090 |
| Woda i dostęp | 16 248 | 0 |

Liczba obiektów z każdym źródłem: BDOT10k 204 035, OSM 175 168, NID 43 301, RSPO/SIO 29 551, GIOŚ 494. Jeden obiekt
może mieć kilka źródeł.

### Skąd są dane

* **BDOT10k (GUGiK), cały kraj:** 380 powiatów, wszystkie wczytane bez błędu (`bdot_coverage`). Pobierane są tylko
  potrzebne warstwy z paczek powiatowych, przez zakresy HTTP.
  * `OT_BUBD`: budynki z urzędową funkcją, liczbą kondygnacji, powierzchnią i identyfikatorem EGiB.
  * `OT_BUZT` / `OT_BUWT`: budowle — silosy, wieże ciśnień, maszty telekomunikacyjne i zbiorniki.
    * Rodzaj zbiornika (chemiczny, gaz, paliwo, przeciwpożarowy) nadajemy tylko wtedy, gdy wskazuje go opis
      w BDOT10k.
    * Zbiorniki bez opisu nie trafiają na mapę; ich liczba jest w logu wczytania.
* **Kategoria wysokości** wg § 8 WT (N ≤ 4, SW 5–9, W 10–18, WW ≥ 19 kondygnacji) jest liczona z liczby kondygnacji.
  BDOT10k nie podaje wysokości w metrach, więc dla budynków niemieszkalnych to przybliżenie; karta mówi o tym wprost.
* **Rejestry NID (zabytki) i RSPO/SIO (szkoły z liczbą uczniów), cały kraj.** Adresy są geokodowane najpierw lokalnie,
  w punktach adresowych PRG (GUGiK, 8,65 mln punktów, `ingest/prg_adresy.py`).
  * Trafienie musi być jednoznaczne, do numeru, w obrębie gminy lub powiatu z rejestru.
  * Adresy nieznalezione w PRG idą do usługi UUG GUGiK.
  * Na mapę trafia tylko położenie do numeru adresowego. Położenia przybliżone (ulica, miejscowość) są liczone
    w kompletności powiatu.

| Rejestr | Wpisy | Na mapie | Przez PRG | Przez UUG | Tylko ulica / miejscowość | Nie znaleziono |
|---|---|---|---|---|---|---|
| NID | 62 188 | 43 301 | 42 545 | 756 | 2 709 / 16 006 | 172 |
| SIO | 34 676 | 29 551 | 29 002 | 549 | 710 / 355 | 4 060 |

* **OSM**, GIOŚ (Seveso), hydranty OSM (405 tys.) i punkty czerpania wody — jak dotąd.

### Jeden obiekt, wiele źródeł

`objects_merge.py` łączy wpisy tego samego rodzaju (albo rodziny, np. kościół i drewniany kościół) w promieniu 150 m.
Ta odległość to założenie, nie norma. Zasady łączenia:

* najbliższe pary są łączone najpierw;
* w grupie jest najwyżej jeden wpis z każdego źródła.

Położenie obiektu bierzemy w kolejności: BDOT10k (obrys budynku), rejestr (adres PRG), GIOŚ, OSM. Nazwę bierzemy
najpierw z rejestru.

Karta obiektu pokazuje tylko dane ze źródeł; brak danych to „brak w źródłach”. Pola karty:

* kondygnacje i kategoria wysokości;
* powierzchnia zabudowy i funkcja wg EGiB;
* liczba uczniów (SIO, zapisanych, nie obecnych w danej chwili);
* „drewniany” i datowanie (NID);
* strefa ISOK;
* dojazd najbliższej JRG PSP (model dojazdu);
* najbliższy hydrant i liczba hydrantów do 200 m (OSM);
* najbliższy punkt czerpania wody;
* „Na podstawie”: każde źródło z identyfikatorem i datą pobrania.

**Uwaga:** BDOT10k liczy **budynki**. Szpital z 12 budynkami to 12 punktów „szpital” — w kraju 5 918 budynków
szpitalnych, nie 5 918 szpitali.

### Kompletność per powiat

Karta → „Kompletność danych w powiecie” (`GET /api/objects/pl/coverage/{teryt}`) pokazuje:

* dla każdego rodzaju liczbę obiektów i potwierdzonych, w podziale na źródła;
* stan BDOT10k dla powiatu;
* wpisy rejestrów, które są poza mapą, bo mają tylko przybliżone położenie;
* jawną listę braków: RPWDL, dokumentacja SWD PSP, pełna sieć hydrantów.

1 173 obiekty (0,3 %) leżą poza granicami powiatów PRG, np. na morzu lub tuż za granicą. Nie trafiają do plików
województw.

### Mapa i demo

Grupa warstw „Obiekty PSP (cała Polska)” ma 6 kategorii i dwa filtry: „tylko potwierdzone” i „krytyczność 3”.
Preset „Obiekty PSP” i wyspa („włącz obiekty PSP”, „pokaż szkoły”) włączają warstwy.

* Przybliżenie < 8: heksagony H3 (ok. 250 km²) z liczbą obiektów.
* Od przybliżenia 8: obiekty województw w kadrze, dociągane per kategoria.
  * Kolor oznacza kategorię.
  * Obiekt z obrysem jest rysowany jako obszar (wypełnienie w kolorze kategorii i obwódka), tak jak „Duże obiekty
    (obrysy)”, gdy na tym przybliżeniu obrys ma ≥ 6 px; wcześniej jako punkt. Szczegóły w „Obrysy zamiast punktów”.
  * Biała obwódka punktu i grubsza linia obrysu oznaczają obiekt potwierdzony.
* Od przybliżenia 13: nazwy obiektów.
* Wyszukiwarka (Ctrl+K) zna też nazwane zakłady Seveso, zakłady karne, kopalnie, placówki opiekuńcze i drewniane
  kościoły.

### Obrysy zamiast punktów

Obiekt, który zajmuje przestrzeń, jest na mapie obszarem, nie kropką: budynek szpitala, szkoły czy hali, teren
zakładu, elektrowni, oczyszczalni, kampus. Obrys bierzemy z pierwszego dostępnego źródła (`objects_merge.shapes`):

1. teren z OSM ≥ 2 ha (jak dotąd w „Duże obiekty”); zakład Seveso: teren przemysłowy OSM, w którym leży punkt
   z wykazu GIOŚ (obrys przybliżony, opisany na karcie);
2. obrys budynku lub budowli z BDOT10k (`bdot_shape`, 183 844 obrysy z całego kraju);
3. mniejszy obrys z OSM, < 2 ha (`osm_shape`, 107 876: budynek albo działka obiektu; `python -m pozoga.ingest.infra
   small-shapes`).

**Stan na 6.12.2026: 250 851 z 350 355 obiektów (72 %) ma obrys** — BDOT10k 181 352, OSM 69 496, teren zakładu
Seveso (przybliżony) 193. Punktami zostają:

* zabytki z rejestru NID bez obrysu w innym źródle (ok. 51 tys.) — rejestr podaje tylko adres;
* obiekty z natury punktowe albo liniowe: maszty (19,9 tys.), mosty (15,2 tys.), stacje LPG i ładowania;
* obiekty OSM zmapowane jako punkt (część stacji paliw, policji, hoteli).

Obrys jest rysowany od przybliżenia, przy którym ma ≥ 6 px (`z = log2(78271,5·cos φ·6 / √pole)`; próg czytelności
to założenie). Obrysy terenów (z < 13) przychodzą razem z punktami województwa, obrysy budynków (z ≥ 13) — od
przybliżenia 12,5. Rysowane są tylko obrysy w kadrze z zapasem. Obszar > 10 ha (zespół zabytkowy, kampus) ma lekkie
wypełnienie, żeby nie zasłaniał budynków w środku; mniejsze obrysy leżą na wierzchu. Karta i dymek podają źródło obrysu,
powierzchnię i przybliżenie, od którego obrys jest widoczny.

**Demo.** Dane zmieniają się rzadko, więc nie wchodzą do codziennej paczki. Leżą jako jeden plik tar.gz na osobnej
gałęzi danych `obiekty-pl-data`: 288 plików województwo × kategoria (punkty i obrysy w dwóch progach), gęstość,
kompletność 380 powiatów.

Build Vercel dokłada je według wskaźnika `web/objects-pl.json` po sprawdzeniu sha256. Odświeżenie:

```bash
python -m pozoga.ingest.bdot fetch && python -c "from pozoga.ingest import bdot; bdot.load('all')"
python -m pozoga.ingest.rejestry all
python -m pozoga.ingest.infra small-shapes
python -c "from pozoga import objects_merge as M; M.build()"
python -m pozoga.export_static objects_pl /tmp/obj && python -m pozoga.demo_bundle objects-pack /tmp/obj /tmp/obj-pack
# plik z /tmp/obj-pack na gałąź obiekty-pl-data (jeden commit z samym plikiem), potem commit web/objects-pl.json
```

## Wody: wszystkie rzeki, strumienie, jeziora i stawy

Warstwa „Wody: rzeki, strumienie, jeziora, stawy” (grupa „Teren i ewidencja”, preset „Powódź”, wyspa: „włącz rzeki
i jeziora”) pokazuje całą sieć wodną Polski z BDOT10k, nie tylko to, co rysuje podkład. Źródło: warstwy hydrografii
z paczek powiatowych BDOT10k (380 powiatów, wszystkie bez błędu), pobierane zakresami HTTP jak budynki
(`python -m pozoga.ingest.bdot fetch-hydro`):

| Warstwa BDOT10k | Co zawiera | W kraju |
|---|---|---|
| `OT_SWRS_L` | rzeki i strumienie (nazwa, szerokość, identyfikator MPHP) | rzeki 48 346 km (76 834 odcinki), strumienie, potoki i strugi 190 597 km |
| `OT_SWKN_L` | kanały | 8 399 km |
| `OT_PTWP_A` | wody powierzchniowe: stojące (jeziora, zbiorniki, stawy), płynące (koryta rzek), morskie wewnętrzne | 590 077 wód stojących (713 699 ha), 8 042 koryt (99 606 ha), 53 zalewów i zatok |

Jezior i zbiorników ≥ 1 ha: 28 483, ≥ 100 ha: 653. Nazwanych cieków: 178 201, nazwanych wód: 15 898.

* **Łączenie kawałków.** BDOT10k dzieli niektóre jeziora na części (Śniardwy, Mikołajskie). Stykające się kawałki
  o tej samej nazwie i rodzaju łączymy w jeden wielokąt: jedna nazwa i brak linii w poprzek jeziora.
* **Morze terytorialne** („Morze Bałtyckie”) pomijamy: morze rysuje podkład, a granica 12 Mm to nie brzeg.
  Zalewy Wiślany, Szczeciński i Kamieński zostają.
* **Kafle wektorowe (MVT)** generuje własny koder (`ingest/hydro.py`, specyfikacja MVT 2.1, bez zewnętrznych narzędzi):
  `python -m pozoga.ingest.hydro build && python -m pozoga.ingest.hydro tiles web/public/data/hydro`.
  * Przybliżenia 5–11, 3 191 kafli, 89 MB; od 12 mapa powiększa kafle z11. Dokładność na z11 ok. 3 m w terenie
    (siatka kafla i uproszczenie o pół piksela).
  * Co od którego przybliżenia (założenie: czytelność): duże rzeki (≥ 40 m) i wody ≥ 300 ha od 5; rzeki ≥ 15 m
    i wody ≥ 100 ha od 6; rzeki ≥ 5 m lub ≥ 5 km i wody ≥ 10 ha od 8; pozostałe rzeki i kanały od 9; strumienie
    i wody ≥ 1 ha od 10; najmniejsze stawy od 11.
* **Na mapie:** wody powierzchniowe nad liniami cieków (linia przepływu rzeki nie przecina jeziora), nazwy rzek od
  przybliżenia 9, nazwy jezior wg wielkości, dymek z nazwą, rodzajem, szerokością lub powierzchnią i źródłem.
  „Co widzisz” mówi, co jest ukryte na danym przybliżeniu.
* **Demo:** paczka `wody-pl-DATA.tar.gz` (52,7 MB, w dwóch częściach < 50 MB) na gałęzi `obiekty-pl-data`; build
  Vercel skleja części, sprawdza sha256 (wskaźnik `web/wody-pl.json`) i rozpakowuje do `public/data/hydro`.
  `python -m pozoga.demo_bundle hydro-pack web/public/data/hydro /tmp/wody-pack`.

## Karta wyjazdowa: pierwsze 60 sekund

Jedna strona dla miejsca zdarzenia, złożona z danych, które system już ma. Przedtem były rozsiane po karcie zdarzenia,
karcie obiektu, Delcie i warstwie wód. Działa dla dowolnego punktu w Polsce, także w demo statycznym i bez klucza AI.

**Jak otworzyć:**
* prawy klik na mapie → „Co tu jest?” → **Karta wyjazdowa**;
* karta zdarzenia → **Karta wyjazdowa →**, a także widok KDR;
* wyspa poleceń: „karta wyjazdowa” (przy otwartym zdarzeniu), „karta wyjazdowa dla zdarzenia 12”, „karta na wyjazd
  do Kartuz”;
* link `#/mapa/pl?wyjazd=52.587,19.652` (opcjonalnie `&wa=adres`) albo `?wyjazd=inc:12`. Przycisk „Link na tablet”
  kopiuje go do wysłania na tablet w wozie.

**Sekcje (w kolejności, w jakiej czyta się je w kabinie):**

| # | Sekcja | Skąd |
|---|---|---|
| 1 | Gdzie: adres, gmina, powiat, województwo, działka, KP PSP, WGS84 i PUWG 1992, linki do nawigacji (Google, `geo:`, OSM) | ULDK (GUGiK) w punkcie; bez ULDK gmina z komórki H3 (~36 km², z dopiskiem „przy granicy sprawdź”) |
| 2 | Obiekt w miejscu: rodzaj, nazwa, kategoria wysokości, kondygnacje, ludzie (uczniowie SIO), drewniany zabytek, ISOK, źródła | obiekty PSP; obiekt, w którego obrysie leży punkt, albo do 15 m od krawędzi obrysu, a bez obrysu najbliższy do 50 m (założenie) |
| 3 | W promieniu 300 m: niebezpieczne (Seveso ZDR/ZZR, stacje paliw i LPG, zbiorniki, stacje WN, magazyny energii, silosy, składowiska…) i z ludźmi (szpital, DPS, szkoła, przedszkole, hotel…) z odległością od krawędzi obrysu i kierunkiem, np. „30 m NW” | obiekty PSP; promień 300 m to założenie; najpierw krytyczność, potem niebezpieczne, potem odległość; numery jak na mapie |
| 4 | Woda: najbliższy hydrant i liczba w 200 m, zbiornik ppoż. do 2 km, najbliższa woda powierzchniowa (nazwa, odległość, kierunek), w zdarzeniu także punkty z obrazu taktycznego | hydranty z OSM (bez wydajności i stanu); wody z kafli BDOT10k z11 liczone w przeglądarce |
| 5 | Dojazd i siły: zastępy zdarzenia z czasem albo model: najbliższa JRG PSP i OSP, liczba JRG w 20 min, dwie najbliższe jednostki; **trasa z najbliższej JRG** dla wozu ciężkiego (długość, czas, brody, drogi gruntowe, mosty z limitem; na mapie linia przerywana); **pomoc medyczna**: dwa najbliższe SOR i dwie bazy LPR z czasem lotu i dyżurem teraz | dysponowanie zdarzenia; model sieci drogowej Delty; trasa: graf OSM województwa (+15 km, bez dróg leśnych i wewnętrznych) liczony w przeglądarce, z serwerem `/api/route`; SOR: OSM `emergency=yes` (lista niepełna); LPR: lista baz MZ (gov.pl), czas lotu — założenie 220 km/h + 5 min |
| 6 | Wiatr: prędkość, porywy, skąd wieje i dokąd idzie dym lub gaz, teraz i za ok. 1 h | obraz taktyczny zdarzenia; dla punktu Open-Meteo z przeglądarki. Kierunek dymu to opis, nie model dyspersji |
| 7 | Zagrożenia i ostrzeżenia na 72 h w komórce: poziom, dzień, powody | Delta (prognoza i ostrzeżenia IMGW) |
| 8 | Co tu się zwykle dzieje: interwencje KSRG w gminie średnio na rok 2021–2025 (pożary, MZ, drogowe, pożary lasu, od urządzeń grzewczych, czad, wichury, wody, śnieg…) i miesiąc szczytu | meldunki KSRG (KG PSP, dane.gov.pl), gmina z TERYT działki ULDK |
| 9 | Czego karta nie wie | zawsze widoczna lista (niżej) |

Każda sekcja ma „Na podstawie” (źródło, rekord, metoda) i etykiety „założenie” przy progach. Brak danych to
„brak w źródłach”, nigdy wartość domyślna.

**Dane do trasy i historii w demo:** paczka `ref-pl` (graf dróg 16 województw, ok. 105 MB, i historia KSRG 2516 gmin)
na gałęzi danych `obiekty-pl-data`, wskaźnik `web/ref-pl.json`; build Vercel dokłada ją do `public/data/ref`
(`web/scripts/fetch-demo-data.mjs`, sprawdzenie sha256). Budowa lokalnie z pełnej bazy:
`python -m pozoga.export_static ref_pl <katalog>` i `python -m pozoga.demo_bundle ref-pack <katalog>/ref <wyjście>`.
Graf województwa (8–14 MB) pobiera się tylko przy pierwszej trasie w tym województwie.

**Na mapie:** punkt, przerywany okrąg 300 m, linia trasy z JRG, obrys obiektu w miejscu, numerowane obiekty sąsiedztwa (fioletowe:
niebezpieczne, czerwone: ludzie) i woda. Kadr omija panel karty.

**Kopiuj tekst** daje 5–8 linii do radia lub SMS, np.:

```
Miejsce wskazane na mapie (50.15040, 19.93260)
Obiekt: Szkoła Podstawowa … (szkoła), N, 3 kond., 301 uczniów
Ludzie 300 m: Przedszkole … 30 m NW
Woda: hydrant 80 m; Białucha (rzeka) 2,8 km W
Dojazd JRG PSP ok. 5 min, OSP ok. 8 min (model)
```

**Druk / PDF:** układ A4 z mapą i wszystkimi sekcjami. Na telefonie (390 px) karta zajmuje dolne 72% ekranu.

**Czego karta nie wie** (i skąd by to było):
* dokumentacja operacyjna obiektu (plany, drogi pożarowe, przyłącza): jest w komendzie, nie w otwartych danych.
  W ćwiczeniu z kartą obiektu ta pozycja znika;
* ilu ludzi jest w obiekcie teraz: liczba uczniów i miejsc to stan z rejestru, nie obecność;
* sprawność i wydajność hydrantów: OSM ma tylko położenie;
* rzeczywiste położenie zastępów (AVL): demo zna tylko czasy z modelu i statusy z dysponowania;
* treść zgłoszenia z CPR / SWD PSP: system nie jest połączony z SWD PSP.

**Dane w demo.** Szczegóły komórki Delty (`delta/cell`) eksportujemy tylko dla komórek z zagrożeniem. Dla
pozostałych karta czyta nowy eksport `delta/reach/{H3 r3}.json`: dojazd PSP/OSP, JRG w 20 min, hydranty i dwie
najbliższe jednostki dla każdej komórki r6 w Polsce (9 727 komórek, 44 pliki, ok. 570 KB). Poziomy zagrożeń bierze
wtedy z map dziennych, bez powodów.

**Prywatność.** Prognoza wiatru dla punktu idzie z przeglądarki do Open-Meteo ze współrzędnymi zaokrąglonymi do
0,01° (ok. 1 km). Działka idzie do ULDK GUGiK, tak jak w karcie miejsca. Bez danych osobowych. Gdy Open-Meteo nie
odpowiada (np. limit), karta pisze „prognoza wiatru niedostępna”.

**Kod:** `web/src/wyjazd/` (`core.ts`: czyste funkcje geometrii, wyboru obiektów, dekoder kafli MVT i tekst radiowy;
`card.ts`: składanie karty; `DepartureCard.tsx`; `layer.ts`). Eksport: `export_reach` w
`backend/pozoga/export_static.py`. Testy:
* `node web/e2e/departure-unit.cjs` (22 sprawdzenia na danych demo);
* `node web/e2e/departure.cjs URL` (24 kroki: szkoła pod Krakowem, Seveso w Płocku, telefon, ćwiczenie, wyspa);
* `tests/test_export_reach.py`.

### Praca offline w wozie i tryb kabiny

Aplikację można zainstalować na tablecie lub telefonie (PWA: `manifest.webmanifest`, ikony, własny service worker
`web/public/sw.js` bez dodatkowych bibliotek). Po pierwszym otwarciu skorupa aplikacji (22 pliki, ok. 3,6 MB, lista
`precache.json` z builda) jest w pamięci urządzenia.

**„Pobierz okolicę do pracy offline”** (w karcie wyjazdowej) zapisuje komendę powiatową PSP wokół punktu:
* obiekty PSP województwa z obrysami;
* komórki Delty, obszary i dojazd z modelu w obwiedni powiatu;
* listę SOR;
* graf dróg województwa i historię KSRG (paczka `ref-pl`);
* kafle wód z11;
* podkład OpenFreeMap: z10–14 w obwiedni, z15–16 w 3 km od punktu.

Przed pobraniem karta pokazuje liczbę plików i szacowany rozmiar; limit to ok. 150 MB (założenie). Przykład: KP PSP
w Krakowie to 2177 plików, ok. 99 MB, pobrane w ok. 40 s. Okolicę można odświeżyć albo usunąć.

**Bez sieci** karta działa z pamięci i pokazuje etykietę „Offline — karta z pamięci urządzenia (okolica zapisana …)”.
Działają obiekt w miejscu, sąsiedztwo, woda z kafli, dojazd z modelu, trasa z JRG na grafie z pamięci i historia KSRG.
Nie działają (karta mówi to wprost): wiatr z Open-Meteo, działka z ULDK, ortofoto i podkład CARTO; mapa przełącza
się na podkład „Szczegółowa” z pamięci.

**Tryb kabiny** (przycisk w karcie): czcionka 17 px, przyciski 48 px, wysoki kontrast, opcjonalny tryb nocny
(przyciemniona mapa). **„Przeczytaj kartę”** używa tylko lokalnych głosów polskich (`speechSynthesis`, `localService`),
więc tekst nie wychodzi do sieci; bez lokalnego głosu pojawia się jawny komunikat „brak głosu”.

**Kod:** `web/src/offline/` (`pack.ts`: plan i pobranie; `register.ts`; `cabin.tsx`; `OfflineBox.tsx`),
`web/public/sw.js`, plugin `pozoga-precache` w `web/vite.config.ts`. Test: `node web/e2e/offline.cjs URL`
(17 kroków: service worker, pobranie powiatu, `setOffline(true)`, karta bez sieci, tryb kabiny i nocny, czytanie).
Parametr `?nosw` wyłącza service worker.

### Powietrze i lotnictwo (etap Y3)

Nowa grupa warstw mapy **„Powietrze i lotnictwo”** i dwie linie w karcie wyjazdowej.

**Jakość powietrza GIOŚ** (`backend/pozoga/ingest/airq.py`, `/api/osint/airq`):
* indeks ogólny 0–5 i indeksy wskaźników PM10, PM2,5, NO₂, SO₂, O₃ na ok. 290 stacjach Państwowego Monitoringu
  Środowiska (w danej godzinie indeks ma zwykle ok. 210 stacji);
* API `api.gios.gov.pl/pjp-api/v1/rest` jest otwarte i bez klucza, ale nie pozwala na odczyt z przeglądarki z innej
  domeny, więc dane idą przez serwer (harmonogram co godzinę, minuta 25) albo przez eksport demo
  (`export_static osint` w `demo-daily`);
* w demo to **kopia z eksportu dziennego**: mapa i karta zawsze pokazują godzinę danych, a przy danych starszych niż 3 h
  piszą to wprost;
* karta wyjazdowa (sekcja „Wiatr”) pokazuje najbliższą stację do 30 km z kategorią, wskaźnikami, odległością,
  kierunkiem i godziną, z dopiskiem „odczyt stacji, nie pomiar w miejscu — przy dymie i zdarzeniu chemicznym tylko tło”.

**Statki powietrzne (ADS-B):**
* warstwa włączana ręcznie: zapytanie wokół środka kadru, promień ≤ 40 mil morskich (ok. 74 km), od przybliżenia 7,
  odświeżanie co 60 s i po przesunięciu mapy, tylko gdy warstwa jest włączona;
* wyróżnione:
  * LPR (rejestracja SP-HX…, flota EC135 LPR, albo znak wywoławczy LPR…);
  * śmigłowce (kategoria ADS-B A7);
  * typy używane do gaszenia (M-18 Dromader, Air Tractor, Canadair) — **założenie**, bo te typy latają też rolniczo;
* karta wyjazdowa (sekcja „Dojazd i siły”): „statki powietrzne w 10 km” z odległością i wysokością.

Źródło to **ADSB.lol** (dane ODbL, bez klucza). OpenSky Network, planowany pierwotnie, nie odpowiadał z naszej
infrastruktury (połączenie zrywane), a ADSB.lol nie pozwala na zapytania z przeglądarki (CORS). Dlatego zapytania idą
przez pośrednika:
* serwer: `/api/osint/aircraft` w `backend/pozoga/api/osint.py`, pamięć 30 s;
* demo: funkcja Vercel `web/api/osint/aircraft.js`, ten sam adres i kształt odpowiedzi, odpowiedź w CDN 30 s;
* dzienny limit ADSB.lol to ok. 500 zapytań na adres IP — przy wielu użytkownikach demo może chwilowo pisać
  „niedostępne”.

Ograniczenia: brak statku na mapie nie znaczy, że go nie ma — nisko lecące śmigłowce bywają poza zasięgiem
odbiorników, a część statków nie nadaje ADS-B. Bez sieci karta pisze „niedostępne”.

**Utrudnienia GDDKiA — brak otwartego strumienia:**
* Krajowy Punkt Dostępowy (DATEX II) wymaga umowy i certyfikatu;
* stary plik `utrdane.xml` przekierowuje na stronę główną GDDKiA;
* serwis `drogi.gddkia.gov.pl` blokuje zapytania automatyczne;
* warstwa „Utrudnienia drogowe GDDKiA” w Geoportalu (od 29.10.2026) nie ma opublikowanego adresu usługi WMS/WFS.

Warstwy nie dodajemy. Do sprawdzenia, gdy GUGiK opublikuje adres usługi.

**Testy:** `node web/e2e/osint.cjs URL` (11 kroków; lokalnie odpowiedź pośrednika ADS-B jest składana w teście
z prawdziwego zapytania do ADSB.lol), `tests/test_osint.py`.

### Prąd i śnieg na dachach (etap Y5)

Dwie nowe warstwy w grupie „Powietrze, lotnictwo, prąd, śnieg” i dwie linie w sekcji 7 karty wyjazdowej.

**Wyłączenia prądu (OSD) — źródło nieoficjalne.** Żaden operator nie publikuje oficjalnego API. Korzystamy z publicznych
usług JSON, z których czytają mapy wyłączeń na stronach operatorów:

| Operator | Usługa | Co daje | Stan |
|---|---|---|---|
| PGE Dystrybucja | `power-outage.gkpge.pl/api/power-outage` | awarie i planowane, obszar (wielokąt), adresy z TERYT | działa |
| Tauron Dystrybucja | `tauron-dystrybucja.pl/waapi/outages` | awarie i planowane, obszar stacji SN/nN albo punkt, opis adresów | działa |
| Enea, Energa, Stoen | — | tylko wyszukiwarki adresów / strona z błędnym certyfikatem | brak otwartego źródła — w UI „bez danych” |

* Okno: trwające teraz i zaczynające się w ciągu 48 h; ok. 600 pozycji, z tego kilkanaście awarii.
* Uwaga na kody: u PGE `type` 1 = awaria, 2 = planowane; u Tauronu `TypeId` odwrotnie (sprawdzone po dacie modyfikacji
  względem początku wyłączenia).
* **Nie zapisujemy numerów punktów poboru (`PpeNumbers`) ani identyfikatorów adresów** — to dane odbiorców. Test to sprawdza.
* Mapa: awarie na czerwono, planowane na żółto, jaśniej — te, które jeszcze nie trwają. Przy włączonej warstwie „Obiekty
  PSP” (ludzie albo infrastruktura krytyczna) szpitale, DPS, placówki opiekuńcze i SUW w obszarze wyłączenia są
  obwiedzione, a podpowiedź i „Co widzisz” je wymieniają (tylko obiekty wczytane w kadrze).
* Karta: punkt w obszarze wyłączenia albo najbliższe do 2 km (założenie), z godzinami i opisem operatora.
* Serwer: `ingest/outages.py` co 15 min (`/api/osint/outages`). Demo: funkcja Vercel `web/api/osint/outages.js` —
  ten sam kształt odpowiedzi, odpowiedź w CDN 15 min, więc dane są świeże także w demo.

**Śnieg na dachach — przesiew, nie ocena nośności.** Prognoza ECMWF IFS (open data 0,25°, CC BY 4.0) podaje ekwiwalent
wodny pokrywy śnieżnej `sd` [m]. Obciążenie gruntu s = sd × 9,81 kN/m² (1 m wody = 9,81 kN/m²), teraz i maksimum
z kroków 0–72 h co 6 h.

* Porównanie z s_k strefy 1 wg PN-EN 1991-1-3 (załącznik krajowy) = 0,7 kN/m². **Założenie:** to najniższa wartość
  w Polsce, więc przesiew jest ostrożny; w strefach 2–5 i w górach s_k jest wyższe (w Tatrach przesiew pokazuje > 100%,
  choć budynki projektuje się tam na kilka razy więcej). Dach płaski: μ₁ = 0,8 po obu stronach porównania.
* Pominięte: zaspy i worki śnieżne przy attykach, uskokach i świetlikach (lokalnie nawet 2×), stan konstrukcji, budynki
  sprzed norm. Model daje średnią komórki ok. 25 km.
* Mapa: komórki ≥ 25% s_k (niebieskie), ≥ 50% (pomarańczowe), ≥ 80% (czerwone). Hale z katalogu obiektów PSP
  (centrum handlowe, duży magazyn, hala / stadion) ≥ 50% s_k są wyróżnione, gdy warstwa Obiekty PSP (ludzie lub pożar
  i wybuch) jest włączona — „kontrola dachów”, z powierzchnią zabudowy.
* Karta: śnieg na gruncie w punkcie; jeśli w miejscu jest hala i przesiew ≥ 50% — „rozważ kontrolę dachu przed wejściem”.
* Serwer: `ingest/snow_load.py` o 8:15 i 20:15 UTC (po biegach 00/12, krok 72 h); demo: `export_static osint`
  zapisuje `osint/snow.json` przy eksporcie dziennym.
* Nie zrobione: tabela stref śniegowych per powiat (mapa stref z załącznika krajowego nie jest dostępna jako dane;
  przypisanie ręczne 380 powiatów bez źródła byłoby zgadywaniem) i rekomendacja Delty „kontrola dachów” — przesiew jest
  na mapie i w karcie.

**Testy:** `tests/test_outages.py` (parsery PGE i Tauron, okno czasowe, brak danych odbiorców, przeliczenie śniegu),
`node web/e2e/osint.cjs URL` (21 kroków; lokalnie odpowiedź `/api/osint/outages` składa w teście funkcja Vercel).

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
| GIOŚ (api.gios.gov.pl, PMŚ) | indeks jakości powietrza na stacjach | dane publiczne; „Źródło: GIOŚ” |
| ADSB.lol | pozycje statków powietrznych (ADS-B) | ODbL; tylko w trybie niekomercyjnym, z umiarem (limit na IP) |
| PGE Dystrybucja, Tauron Dystrybucja (mapy wyłączeń) | awarie i wyłączenia planowane z obszarem | publiczne usługi stron operatorów, **nieoficjalne**; bez danych odbiorców; z umiarem (co 15 min) |
| ECMWF IFS open data (`data.ecmwf.int`) | ekwiwalent wodny pokrywy śnieżnej `sd` (obciążenie śniegiem) | CC BY 4.0, © ECMWF |
| CARTO basemap | podkład mapy | © CARTO, © OpenStreetMap |
| GUGiK — ortofotomapa (WMS ORTO Standard/HighResolution) | podkład Ortofoto | zasób otwarty, art. 40a Prawa geodezyjnego i kartograficznego; „Ortofotomapa © GUGiK” |
| GUGiK — NMT 1 m przez Mapterhorn (`tiles.mapterhorn.com`) | rzeźba, 3D, warstwice, wysokość i profil | NMT: zasób otwarty GUGiK; kafle Mapterhorn z przypisaniem źródeł (poza PL Copernicus GLO-30) |
| GUGiK — KIEG (działki, budynki ewidencji), PRG punkty adresowe (WMS), ULDK | nakładki ewidencyjne, działka w karcie miejsca i gmina w karcie wyjazdowej | zasób otwarty GUGiK; bez danych osobowych |
| OpenFreeMap (`tiles.openfreemap.org`) | podkład Szczegółowa, etykiety na ortofoto, budynki 3D | ODbL, © współtwórcy OpenStreetMap; OpenMapTiles |
| GUS, Bank Danych Lokalnych (API) | pożary lasów, upraw i nieużytków wg województw i przyczyn (dane PSP i LP) | otwarte dane publiczne, „Źródło: GUS” |
| Lasy Państwowe, Bank Danych o Lasach (WMS) | gatunek panujący, wiek, typ siedliskowy drzewostanów (próbka punktów) | dane publiczne BDL; pobierane z umiarem |
| NASA POWER (MERRA-2) | wilgotność gleby, opad, temperatura (siatka 0,5° × 0,625°) | NASA, bez ograniczeń; wymagane przypisanie |
| MODIS MOD13A1 przez Microsoft Planetary Computer | NDVI (16 dni, 500 m) | domena publiczna NASA LP DAAC |
| Sentinel-2 L2A (Element 84 Earth Search, AWS Open Data) | sceny do dNBR (B08, B12, SCL) | Copernicus Sentinel data, licencja otwarta ESA |
| Open-Meteo Previous Runs API | archiwalne prognozy pogody do oceny wyprzedzenia | CC BY 4.0, dane modeli NWP |
| Open-Meteo Forecast API | prognoza 4-dniowa (porywy, opad, śnieg, temperatura, kod pogody) dla 168 węzłów siatki (Delta) | CC BY 4.0, dane modeli NWP |
| IMGW-PIB: hydro, ostrzeżenia meteo i hydro | stany wód ~900 wodowskazów ze stanami ostrzegawczymi i alarmowymi; ostrzeżenia dla powiatów i województw (Delta) | jak wyżej, „Źródłem pochodzenia danych jest IMGW-PIB” |
| Wody Polskie / KZGW — ISOK, mapy zagrożenia powodziowego (INSPIRE `NZ.Fluvial`, WMS) | zasięg wód Q 10% / 1% / 0,2% (Delta: budynki w strefach, warstwa w UI) | dane publiczne, „Źródło: Państwowe Gospodarstwo Wodne Wody Polskie, ISOK” |
| IMGW-PIB: archiwum dobowe hydro (`codz_*.zip`) | stany wód do odtworzenia powodzi IX 2024 | jak wyżej |
| Open-Meteo Forecast API, `icon_seamless` (DWD ICON-D2 / ICON-EU) | godzinowy nowcast 0–12 h: porywy, opad, CAPE, potencjał wyładowań, kod pogody | CC BY 4.0 (dane DWD); darmowe API tylko niekomercyjnie |
| Open-Meteo Historical (ERA5) | reanaliza do backtestu progów Delta | CC BY 4.0, Copernicus ERA5 |
| OpenStreetMap (Infrastruktura) | energetyka, paliwa i gaz, woda (SUW, oczyszczalnie, zapory, jazy, wały, zbiorniki), drogi, kolej, lotniska, porty, szpitale, DPS, szkoły, łączność | ODbL, © współtwórcy OpenStreetMap |
| OpenStreetMap (Delta) | graf drogowy do czasów dojazdu, hydranty, punkty czerpania wody, lądowiska | ODbL, © współtwórcy OpenStreetMap |
| KG PSP przez dane.gov.pl — informacja o zdarzeniach (meldunki KSRG) 2021–2025 | interwencje wg gminy, doby i rodzaju (kalibracja progów Delty, rzetelność klas ryzyka pożarowego) | otwarte dane publiczne, dane.gov.pl |
| Kontur Population (H3, 2023) | ludność w komórkach siatki, skalowana do GUS | CC BY 4.0, © Kontur |
| GIOŚ — rejestr zakładów o zwiększonym i dużym ryzyku (Seveso) | wykaz ZDR i ZZR z adresami | otwarte dane publiczne, dane.gov.pl |
| GUGiK — Usługa Geokodowania (UUG) | współrzędne adresów zakładów Seveso oraz zabytków NID i placówek SIO nieznalezionych w PRG | usługa publiczna GUGiK |
| GUGiK — BDOT10k, hydrografia (`OT_SWRS_L`, `OT_SWKN_L`, `OT_PTWP_A`, paczki powiatowe) | rzeki, strumienie, kanały, jeziora, zbiorniki i stawy całej Polski (warstwa „Wody”) | zasób otwarty GUGiK, art. 40a Prawa geodezyjnego i kartograficznego; „Sieć wodna: BDOT10k © GUGiK” |
| GUGiK — PRG, punkty adresowe całej Polski (`opendata.geoportal.gov.pl/prg/adresy/PunktyAdresowe/POLSKA.zip`) | lokalne geokodowanie rejestrów NID i SIO do numeru adresowego (8,65 mln punktów) | zasób otwarty GUGiK, art. 40a Prawa geodezyjnego i kartograficznego |
| Open-Meteo Flood API (GloFAS v4, Copernicus EMS) | prognoza i historia przepływu dobowego w wodowskazach | CC BY 4.0; dane Copernicus Emergency Management Service |
| IMGW-PIB — radar POLRAD, kompozyt COMPO_CMAX | odbiciowość co 5 min, 1 km (komórki burzowe) | „Źródłem pochodzenia danych jest IMGW-PIB”; dane przetworzone |
| ECMWF Open Data — IFS ENS 0,25° | prognoza zespołowa 50 członków na 4 dni (prawdopodobieństwa na siatce, model skutków) | CC BY 4.0, © ECMWF |
| Open-Meteo Ensemble API — ECMWF IFS ENS 0,25° | zapasowe źródło prognozy zespołowej (węzły) | CC BY 4.0; dane ECMWF (CC BY 4.0); darmowe API tylko niekomercyjnie |
| IMGW-PIB — dane dobowe posterunków opadowych | opad dobowy 2020–2025, trening podtopień, kalibracja radaru | Źródło: Instytut Meteorologii i Gospodarki Wodnej – Państwowy Instytut Badawczy (warunki IMGW-PIB) |
| IMGW-PIB — automatyczne posterunki telemetryczne (`api/data/meteo/`) | opad 10-min i poryw 10-min ~790 posterunków (kalibracja radaru, doba 0) | „Źródłem pochodzenia danych jest IMGW-PIB”; dane przetworzone |
| Copernicus EMS — Global Flood Monitoring (`observed_flood_extent`, WMS) | zasięg zalewu obserwowanego z Sentinel-1 (zalewy w silniku, zamknięcia dróg, warstwa mapy) | © European Union, Copernicus Emergency Management Service; dane Copernicus Sentinel |
| DWD Open Data — ICON-D2 (2,2 km) i ICON-EU (6,5 km), `opendata.dwd.de/weather/nwp/v1/` | prognoza punktowa 0–48 h dla zdarzeń: wiatr, poryw, temperatura, wilgotność, opad | Deutscher Wetterdienst, dane otwarte (CC BY 4.0 / GeoNutzV); „Quelle: Deutscher Wetterdienst” |
| DWD Open Data — obserwacje 10-min (`climate_environment/CDC/observations_germany/climate/10_minutes/`) | pomiary stacji przy granicy zachodniej (wiatr, poryw, temperatura, wilgotność), weryfikacja prognozy | jak wyżej |
| GUGiK — BDOT10k (`opendata.geoportal.gov.pl/bdot10k/`), warstwy OT_BUBD (budynki), OT_BUZT i OT_BUWT (budowle) | funkcja budynku, kondygnacje, powierzchnia, EGiB; zbiorniki, silosy, maszty — obiekty ważne dla PSP (cała Polska, 380 powiatów) | zasób otwarty GUGiK, art. 40a Prawa geodezyjnego i kartograficznego |
| ČHMÚ Open Data — obserwacje 10-min (`opendata.chmi.cz/meteorology/climate/now/`) | pomiary stacji czeskich przy granicy (wiatr, poryw, kierunek, temperatura, wilgotność, opad 10 min), weryfikacja prognozy | dane otwarte ČHMÚ; „Zdroj: ČHMÚ” |
| NID — rejestr zabytków nieruchomych (dane.gov.pl, CSV) | zabytki i drewniane obiekty sakralne z funkcją, materiałem, datowaniem i numerem rejestru | CC BY 4.0, Narodowy Instytut Dziedzictwa |
| MEN — wykaz szkół i placówek oświatowych, stan SIO 30.09.2025 (dane.gov.pl, XLSX) | szkoły, przedszkola, ośrodki z zakwaterowaniem i bursy z liczbą uczniów | CC BY 4.0, Ministerstwo Edukacji |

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
* **Scenariusz rozprzestrzeniania** jest poglądowy, nie operacyjny. Bez danych terenowych to elipsa FBP: jednorodne paliwo, stały wiatr, brak topografii. Z danymi (obszary z wycinkiem paliwa i NMT) to siatka 30 m z rzeźbą i paliwem, nadal bez działań gaśniczych (patrz „AI w terenie”).
* **Spektrum PSP to narzędzie pomocnicze, nie SWD PSP.**
  * Pola IzZ są zgodne z „Zasadami ewidencjonowania” (2024), ale **nie ma integracji z SWD-ST**. IzZ trzeba przenieść
    do systemu ewidencji.
  * Tabela dysponowania to wzorzec ramowych wytycznych przepisany ręcznie i nie zastępuje planów komendy.
  * Odległości izolacji dla substancji nie są wpisane do systemu — **strefy ustala KDR**.
  * Pojazdy, obsada, SGR i część kart obiektów w demo to **dane przykładowe**.
  * Zestawienie dobowe w demo pochodzi z ćwiczeń.
  * Klasyfikacja i START podpowiadają, a decyzję podejmuje KDR lub dyżurny.
* **Delta: siły i środki to dane przykładowe.** Bilans sprzętu i propozycje przesunięć są poglądowe, dopóki rejestr nie zostanie zasilony danymi KW/KM PSP (import CSV lub integracja z systemem SWD PSP).
* **Delta: progi zagrożeń** porywów, opadu i śniegu (umiarkowane, wysokie) są skalibrowane na interwencjach PSP 2021–2025, ale skuteczność zostaje umiarkowana (CSI 0,14–0,27, FAR 0,6–0,75): pomiar w jednym punkcie stacji nie oddaje skutków w regionie, a meldunki zależą też od gęstości zabudowy i drzewostanu. Po kalibracji sygnałów jest więcej niż przy progach eksperckich. Upał i „bardzo wysokie” zostają eksperckie. Zima jest oceniana na skutkach w skali województwa, a jej skuteczność jest niska (CSI 0,05–0,17): mróz i gołoledź zwiększają liczbę wyjazdów o kilkadziesiąt procent, ale to wciąż kilka zdarzeń na województwo dziennie. Kategorie „czad” i „ogrzewanie” wynikają z naszego odczytu kodów, bo zbiór nie ma takiego słownika. Gołoledź w depeszy to zjawisko punktowe, a skutki liczymy dla całego województwa. Przed użyciem operacyjnym progi trzeba uzgodnić z PSP i IMGW. Prognoza pogody dla Delty jest grubsza (168 węzłów, ok. 50 km) niż siatka H3.
* **Delta: czasy dojazdu** liczone są z prędkości wg klasy drogi, bez korków, pory dnia i warunków (śnieg, wiatrołomy), w rozdzielczości ok. 1 km. Zasięg wodowskazu to jego komórka i sąsiednie (~10 km), a nie model hydrauliczny; stan bieżący jest utrzymany w całym horyzoncie. Zasięg wodowskazu wyznaczają strefy ISOK do ~20 km, a nie model hydrauliczny.
* **Delta: odtworzenie i backtest.** Odtworzenie działa bez archiwalnych ostrzeżeń IMGW (rzeczywisty system miałby je wcześniej) i z dzisiejszymi stanami ostrzegawczymi i alarmowymi. Średnie dobowe stany wód wygładzają kulminacje. Komendy bez wodowskazów z ustalonymi stanami są nieweryfikowalne (np. Głuchołazy). Backtest sprawdza prognozę względem ERA5, a nie szkody.
* **Opad obserwowany i doba 0.** Kalibracja mean-field bias poprawia błąd systematyczny radaru, nie jego rozkład przestrzenny (np. zaniżenie w cieniu wiązki daleko od radaru); korekta przy posterunkach działa tylko w ich pobliżu (~10 km). Telemetria IMGW to dane operacyjne bez kontroli jakości (pojedyncze przekłamania); progi doby 0 są eksperckie (kryteria IMGW), a ich skuteczności na interwencjach PSP jeszcze nie znamy.
* **Praca zespołowa: jeden proces API.** Obecność („kto ma otwartą aplikację”) liczona jest w pamięci procesu API — przy kilku procesach lub instancjach każdy widzi tylko swoich użytkowników. Strumień zdarzeń odpytuje bazę co 2 s (opóźnienie do ~2 s); przy dużej liczbie użytkowników trzeba przejść na LISTEN/NOTIFY lub brokera.
* **Demo odświeżane codziennie, ale nie całe.** Pożary (ryzyko z modelu, FIRMS, incydenty) zostają ze zrzutu referencyjnego, radar w demo jest niekalibrowany, a aktywność zespołu to ten sam scenariusz kont demo odtwarzany na każdym wydaniu. Jeśli potok zawiedzie, demo zostaje na poprzednim dniu ze znacznikiem „demo nieaktualne”.
* **Asystent AI: bez weryfikacji na prawdziwym modelu w tym repozytorium.** Pętla Claude jest przetestowana na atrapie
  klienta (narzędzia, odmowa, limit tokenów), ale nie na żywym API — jakość odpowiedzi z kluczem trzeba ocenić na
  ćwiczeniach przed użyciem operacyjnym. Tryb `offline` rozumie tylko typowe sformułowania; meldunek nietypowy
  zostaje surowym wpisem bez propozycji. Dziennik akcji nie jest systemem SWD PSP i nie zastępuje go — to warstwa
  współpracy i analizy; integracja z SWD to osobny etap.
* **Ćwiczenie w demo jest nagrane.** Rozgałęzienia obejmują tylko decyzje przewidziane w scenariuszu, a asystent
  odpowiada tylko na podpowiadane pytania.
* **Konta: brak SSO i 2FA.** Logowanie hasłem z limitem prób; integracja z katalogiem PSP (LDAP / OIDC) i drugi składnik to osobny etap. Obszar konta ogranicza zapisy, a nie odczyt — każde konto widzi cały kraj. Łańcuch dziennika wykrywa manipulację, ale bez zewnętrznego zapisu skrótów nie chroni przed administratorem bazy.
* **Pulpit gminy dziedziczy rozdzielczość siatki ~36 km².** Zagrożenia i obiekty liczone są w komórkach H3, których środek leży w gminie; mała gmina (zwykle miejska) bez takiej komórki dostaje komórkę obejmującą jej środek i oznaczenie „wynik przybliżony”. Rekomendacje powstają na poziomie komendy i województwa — gmina widzi ich wycinek, nie osobne rekomendacje gminne.
* **„Co się zmieniło”** ma dwa warianty: „od poprzedniego wydania” (z archiwum, jednakowy dla wszystkich) i „od mojej wizyty” (w przeglądarce, od ostatniego „Oznacz jako przejrzane” na tym urządzeniu; bez kont). Ćwiczenia i odtworzenia nie są archiwizowane.
* **Archiwum wydań zaczyna się 2 XII 2026.** Dla wcześniejszych dni oś czasu pokazuje tylko pożary (incydenty, wykrycia, ryzyko), wyjątkiem jest odtworzenie powodzi IX 2024. Pierwsza miesięczna ocena trafności pojawi się po pełnym miesiącu archiwum.
* **GloFAS** to model globalny (~5 km): na małych rzekach i w górach systematycznie myli się co do wielkości przepływu, dlatego używamy go tylko dla stacji z przepływem ≥ 5 m³/s, a progi Q2/Q5/Q20 liczymy z jego własnej historii (nie z pomiarów IMGW). Zamknięcia dróg to strefa Q 1% w promieniu ~20 km od wodowskazu przy stanie alarmowym — przybliżenie, nie zasięg rzeczywistego zalania.
* **Ludność** to model (Kontur, 2023) przeskalowany do GUS; w małych komórkach i dla powodzi (udział budynków w strefie) to szacunek rzędu wielkości. Prognoza ryzyka pożaru na +24…+72 h w demo jest wyeksportowana na dzień wydania Delty.
* **Model skutków uczy się na pomiarach stacji, a działa na prognozie.** Przeniesienie prognozy na skalę stacji (kwantyle) wyrównuje rozkłady, ale nie poprawia błędu prognozy w danym dniu. Liczby interwencji to średnie oczekiwane z meldunków 2021–2024: zmiana sposobu meldowania, nowe drzewostany lub inna gęstość OSP przesuwają skalę. Model przyjęto tylko dla wichur.
* **Prawdopodobieństwa z prognozy zespołowej nie są jeszcze skalibrowane.** ENS bywa zbyt pewny dla porywów (za mały rozrzut członków przy lokalnych zjawiskach), a archiwum prawdopodobieństw dopiero powstaje; wynik Briera pojawi się w ocenie miesięcznej. Gdy bieg ECMWF Open Data jest niedostępny, a limit Open-Meteo wyczerpany, silnik wraca do prognozy deterministycznej.
* **Zalew z satelity** widzi wodę tylko w czasie przelotu Sentinel-1 (co 1–3 dni), nie widzi jej w gęstej zabudowie, lesie ani w cieniu radarowym (maska wykluczeń GFM), a mokry śnieg i zamarznięta gleba dają fałszywe sygnały. Dlatego bez potwierdzenia wodowskazem lub ostrzeżeniem obserwacja nie podnosi poziomu powyżej „do weryfikacji”. Okno 4 dni oznacza, że część wody mogła już opaść.
* **Obiekty wrażliwe pochodzą z OpenStreetMap** — kompletność zależy od kategorii (szkoły i szpitale dobrze, DPS i przedszkola gorzej); to nie urzędowy wykaz. Flaga „strefa Q 1%” dotyczy tylko zagrożenia powodzią, flaga „zagrożenie ≥ wysokie” — komórki ~36 km², w której obiekt leży.
