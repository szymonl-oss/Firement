"""Trasowanie po drogach (graf węzłowy z OSM): dojazd sił, zamknięcia, ewakuacja, miejsce dowodzenia.

* `graph`       — budowa grafu z pliku PBF i jego wycinki regionalne (format .npz);
* `route`       — `Router`: dociąganie punktu do drogi, najkrótsza trasa, trasy alternatywne;
* `profiles`    — profile pojazdów (masa, wysokość, mnożnik czasu) — wartości typowe, do ustawienia;
* `closures`    — zamknięcia dynamiczne (powódź, strefy, zgłoszenia, ręczne) jako maska / kary krawędzi;
* `approach`    — trasy dojazdu sił do zdarzenia (od nawietrznej) i propozycje zmiany trasy;
* `evacuation`  — miejsca zbiórki, korytarze ewakuacji, szacunek czasu, kolizje z dojazdem;
* `command_site` — propozycje miejsca stanowiska dowodzenia / wozu dowodzenia i PPS.
"""
