# Wdrożenie Pożogi na własnym serwerze (praca na żywo z asystentem AI)

Ta instrukcja prowadzi od czystego serwera do działającej instancji z kontami, dziennikiem akcji na żywo i asystentem AI.
Wersja demonstracyjna na Vercel jest statyczna: nie ma kont, a „ćwiczenie na żywo” to tam nagrany przebieg. Praca
kilku dyżurnych naraz wymaga serwera opisanego niżej.

## 1. Serwer

* Linux z Dockerem i Compose (np. Ubuntu 24.04: `apt install docker.io docker-compose-v2`).
* Zasoby: 4 vCPU, 16 GB RAM i 100 GB dysku wystarczą dla bazy z pełnym zasileniem. Pierwsze zasilenie pobiera ok. 4 GB.
* Ruch: porty 80 i 443 (z Caddy) albo tylko 5173 w sieci wewnętrznej.

```bash
git clone https://github.com/szymonl-oss/Firement.git pozoga
```

```bash
cd pozoga && cp .env.example .env
```

## 2. Plik `.env`

Plik `.env` zostaje na serwerze i nie trafia do repozytorium (jest w `.gitignore`). Najważniejsze wpisy:

| zmienna | wartość |
|---|---|
| `POSTGRES_PASSWORD` | długie losowe hasło bazy |
| `POZOGA_PUBLIC_URL` | adres, pod którym użytkownicy otwierają aplikację, np. `https://pozoga.example.pl` |
| `POZOGA_DOMAIN` | domena dla HTTPS (Caddy), np. `pozoga.example.pl` |
| `POZOGA_AI_PROVIDER` | `offline` (domyślnie, bez modelu) albo `anthropic` (Claude) |
| `POZOGA_AI_MODEL` | model Claude, domyślnie `claude-opus-5-5` |
| `POZOGA_AI_DAILY_LIMIT` | limit wywołań modelu na dobę (domyślnie 300); po przekroczeniu asystent przechodzi na `offline` z komunikatem |
| `ANTHROPIC_API_KEY` | klucz Claude API; tylko przy `POZOGA_AI_PROVIDER=anthropic` |
| `SMTP_*` | opcjonalnie: alerty e-mail |

Progi obserwatora (rzadko zmieniane): `POZOGA_AI_NO_DISPATCH_MIN` (3, zgłoszenie bez zastępu), `POZOGA_AI_QUIET_MIN`
(20, brak meldunku z akcji), `POZOGA_AI_GAP_MIN` (15, luka pokrycia po zadysponowaniu). Szacunek kosztu w dzienniku
wywołań liczony jest z `POZOGA_AI_PRICE_IN` i `POZOGA_AI_PRICE_OUT` (USD za milion tokenów).

## 3. Start

```bash
make up
```

Polecenie buduje i uruchamia bazę PostGIS, API, worker z harmonogramem (zasilanie danych i obserwator akcji co minutę)
i frontend (nginx). Bez domeny aplikacja jest pod `http://SERWER:5173`.

HTTPS z automatycznym certyfikatem Let's Encrypt (wymaga `POZOGA_DOMAIN` wskazującego na serwer):

```bash
docker compose --profile https up -d
```

Caddy (`deploy/Caddyfile`) przekazuje ruch do nginx, a nginx (`web/nginx.conf`) do API. Strumienie Server-Sent Events
(`/api/team/stream` — praca zespołu na żywo, `/api/ai/chat` — odpowiedzi asystenta) idą bez buforowania. Za HTTPS
ciasteczka sesji dostają flagę `Secure`. Przy innym serwerze proxy wyłącz buforowanie tych dwóch ścieżek
(nginx: `proxy_buffering off`) i ustaw `X-Forwarded-Proto`.

## 4. Pierwsze zasilenie danych

```bash
docker compose run --rm worker python -m pozoga.ingest.prg
```

Pełna lista kroków jest w README („Uruchomienie”, `make backfill`). Jeśli serwer ma Pythona z `uv`, wygodniej jest
uruchomić `make setup` i `make backfill` lokalnie z `DATABASE_URL` wskazującym na bazę z kontenera
(port `DB_PORT` z `.env`).

## 5. Konta

Kont nie zakłada się samemu — robi to administrator:

```bash
docker compose exec api python -m pozoga.auth add-user admin --role admin --name "Administrator" --area pl
```

```bash
docker compose exec api python -m pozoga.auth add-user dyz.gdansk --role dyzurny --name "st. kpt. Anna Kowalska" --unit "SK KW PSP Gdańsk" --area woj:22
```

Hasło pada w prompcie (≥ 10 znaków); `python -m pozoga.auth passwd LOGIN` je zmienia. Role: `admin`, `dyzurny`
(zgłoszenia, meldunki, dysponowanie i decyzje o propozycjach AI w obszarze konta), `analityk`, `obserwator`.
Konto `asystent.ai` (rola `asystent`) zakłada system przy pierwszej odpowiedzi AI; ta rola może tylko proponować
i komentować, niczego nie zatwierdza.

## 6. Włączenie Claude

Bez klucza asystent działa w trybie `offline`: rozpoznaje typowe pytania, odczytuje meldunki regułami i tworzy te same
propozycje co obserwator. Odpowiedzi są oznaczone „bez modelu”.

Żeby odpowiadał Claude:

1. Zaloguj się w [Claude Console](https://platform.claude.com/) i utwórz klucz API (Settings → API keys). Ustaw limit
   wydatków organizacji w Console.
2. W `.env` na serwerze:
   ```
   POZOGA_AI_PROVIDER=anthropic
   ANTHROPIC_API_KEY=…
   ```
3. Przeładuj API i worker:
   ```bash
   docker compose up -d api worker
   ```
4. Sprawdź: `GET /api/ai/meta` zwraca `"provider": "anthropic"`, a w panelu asystenta pojawia się znacznik „Claude”.

Co trafia do Claude API: pytanie dyżurnego, rola i obszar konta, treść meldunków (jako dane, nie polecenia) i wyniki
narzędzi tylko do odczytu (zdarzenia, dojazdy, zagrożenia, ostrzeżenia, wodowskazy, infrastruktura). Nie wysyłamy
nazwisk ani loginów. Każde wywołanie trafia do tabeli `ai_call` (model, tokeny, czas, koszt szacunkowy).
Przy błędzie API, odmowie lub przekroczeniu limitu dobowego asystent przechodzi na `offline` i mówi to w odpowiedzi.

## 7. Kopie zapasowe

Baza:

```bash
docker compose exec -T db pg_dump -U pozoga -Fc pozoga > pozoga-$(date +%F).dump
```

Odtworzenie do pustej bazy:

```bash
docker compose exec -T db pg_restore -U pozoga -d pozoga --clean --if-exists < pozoga-RRRR-MM-DD.dump
```

Katalog `./data` (modele, pobrane pliki) kopiuj razem z bazą. Dziennik zmian ma łańcuch skrótów sha256 —
po odtworzeniu sprawdź go poleceniem `docker compose exec api python -m pozoga.auth verify-audit`. Żeby łańcuch chronił
też przed administratorem bazy, zapisuj codziennie ostatni skrót poza serwerem.

## 8. Aktualizacja

```bash
git pull && make up
```

Tabele dziennika akcji i AI powstają same przy starcie (`CREATE TABLE IF NOT EXISTS`). Przed aktualizacją zrób kopię bazy.
