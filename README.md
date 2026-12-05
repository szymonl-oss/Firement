# Pożoga — dane referencyjne potoku demo

Gałąź tylko z danymi (bez kodu), czytana przez `.github/workflows/demo-daily.yml`.
Tworzy ją `python -m pozoga.demo_bundle ref` z pełnej instancji: szczupły zrzut bazy (PostGIS 16, bez danych
służących wyłącznie do trenowania modeli, bez kont i dziennika zmian), ostatnie 30 dni ryzyka pożarowego
i pliki modeli. Części < 50 MB, sumy sha256 w `manifest.json`.
Źródła danych: IMGW-PIB, ECMWF, Open-Meteo, Copernicus (GloFAS, GFM), ISOK (Wody Polskie), OpenStreetMap, GUGiK PRG, NASA FIRMS, KG PSP.
`terrain.tar.gz` (`python -m pozoga.demo_bundle terrain`): wycinki grafu drogowego OSM z POI, paliwo do siatki pożaru
(ESA WorldCover), kafle DEM (Mapterhorn) i komórki zabudowy (`building_cell`, wczytywane przy odtworzeniu, gdy tabela
pusta) dla obszaru ćwiczeń — plan terenowy AI (w tym ewakuacja) w nagraniach ćwiczeń.
