# Pożary przyrodnicze w Polsce — raport analityczny platformy Pożoga
_Wygenerowano 2026-12-01 z danych otwartych: NASA FIRMS (VIIRS/MODIS), IMGW-PIB, ESA WorldCover, GUGiK PRG, OpenStreetMap, IBL. Wszystkie liczby wylicza `pozoga.report` bezpośrednio z bazy._

## Najważniejsze wnioski

1. **80% wykryć satelitarnych „pożarów” nad Polską to nie pożary**, tylko źródła statyczne (elektrownie, huty, koksownie, pochodnie). Sam FIRMS oznacza 72% jako `type=2`; nasza maska (670 komórek H3 ~0,7 km²) usuwa dodatkowo 13 621 wykryć, które FIRMS uznał za roślinność. Bez tego filtra każda mapa „pożarów” Polski jest mapą przemysłu.
2. **Sezon ma dwa szczyty i oba są rolnicze**: marzec–kwiecień (46% wykryć roślinnych — wypalanie traw) oraz sierpień (15% — ścierniska po żniwach). Pożary lasów to mniejszość incydentów widocznych z orbity.
3. **Wypalanie traw maleje, pożary pól rosną.** Trend 2012–2025: łąki/nieużytki -10,3 incydentu/rok, uprawy/mozaika rolna +5,2/rok, las -2,8/rok. Kampanie przeciw wypalaniu traw działają; problem przesuwa się na ścierniska i resztki pożniwne.
4. **Pogoda działa jak mnożnik.** W marcu–wrześniu FWI ≥ 21,3 (klasa „wysoka” EFFIS) występuje w 12% dni, ale w takie dni zaczyna się 28% pożarów lasów i 28% pożarów upraw. Torfowiska palą się przy niższym FWI (tylko 10% startów przy FWI ≥ 21,3), bo decyduje o nich wiosenna sucha trawa i stan wód, a nie upał.
5. **Efekt weekendu jest słaby.** Weekendy to 28,6% dni, a startuje w nich 30,7% incydentów rolniczych i 29,9% leśnych. Hipoteza „Polacy palą trawy w sobotę” potwierdza się tylko w niewielkim stopniu.
6. **Mało jest pożarów „w dziczy”.** 88% incydentów ma ≥ 200 budynków w promieniu 2 km; mediana odległości do najbliższej remizy (PSP/OSP) to 2,1 km (90. percentyl 4,7 km). W Polsce problemem jest raczej styk pożaru z zabudową (WUI) niż czas dojazdu.
7. **Typowy incydent widziany z orbity jest mały.** Mediana śladu to 11 ha; tylko 203 z 17 709 incydentów (1,1%) przekracza 200 ha i odpowiadają one za 10% łącznej powierzchni śladu. Polska nie ma (jeszcze) reżimu megapożarów: ryzyko to wiele małych, powtarzalnych zdarzeń.
8. **Model ryzyka bije sam FWI.** Na latach 2024–2025 (niewidzianych w treningu) ROC-AUC 0,869 vs 0,751. W 10% komórko-dni o najwyższym wyniku mieści się 60% pożarów (sam FWI: 28%). Najsilniejsze cechy to wilgotność powietrza, historia pożarów komórki w danym sezonie i FFMC: **pożary w Polsce wracają w te same miejsca**.

![Sezonowość](fig/sezonowosc.png)

_Źródła statyczne też mają letni szczyt, bo latem jest mniej chmur i satelita częściej widzi te same kominy. Nie mają jednak szczytu marcowo-kwietniowego, a pożary roślinności mają: to sygnatura wypalania traw._

![Incydenty wg lat](fig/incydenty_lata.png)

## Studium przypadku: Biebrza, kwiecień 2020

Platforma odtwarza pożar Biebrzańskiego Parku Narodowego jako **jeden incydent**: od 19.04 23:36 UTC do 23.04 11:50 UTC, 420 wykryć, ślad 4 824 ha (oficjalnie spłonęło ok. 5,5 tys. ha), Σ FRP 12 742 MW, klasa terenu: **torfowisko/mokradło**. FWI w dniu startu: 18,9; model przypisał komórce 0,16% szans na pożar w tym dniu (~9× średnia). Najbliższa remiza: 7,0 km.

## Regiony

| Województwo | incydenty 2012+ | na 100 km² | ślad [ha] |
|---|---:|---:|---:|
| śląskie | 1 107 | 8,98 | 41 891 |
| dolnośląskie | 1 739 | 8,72 | 60 666 |
| świętokrzyskie | 1 018 | 8,69 | 33 010 |
| podkarpackie | 1 285 | 7,20 | 44 563 |
| lubelskie | 1 780 | 7,09 | 60 612 |
| opolskie | 593 | 6,30 | 20 639 |
| małopolskie | 956 | 6,30 | 32 490 |
| mazowieckie | 2 137 | 6,01 | 65 897 |
| wielkopolskie | 1 683 | 5,64 | 60 342 |
| lubuskie | 743 | 5,31 | 28 854 |
| zachodniopomorskie | 1 122 | 4,90 | 42 217 |
| warmińsko-mazurskie | 1 159 | 4,79 | 49 221 |
| łódzkie | 738 | 4,05 | 24 719 |
| kujawsko-pomorskie | 662 | 3,68 | 20 753 |
| pomorskie | 599 | 3,06 | 20 693 |
| podlaskie | 388 | 1,92 | 17 040 |

**Nadleśnictwa z największą liczbą incydentów w lesie (2012+):** Chojnów (108), Drewnica (66), Grójec (59), Siewierz (57), Staszów (49), Krzeszowice (49), Skarżysko (47), Myślenice (45), Katowice (43), Radom (41)

### Miejsca powtarzalne (komórki ~36 km² z incydentami w największej liczbie lat 2012–2025)

| Nadleśnictwo | Gmina | lat z pożarem | incydenty | ślad [ha] | dominujący teren |
|---|---|---:|---:|---:|---|
| Nadl. Oleśnica Śląska | Twardogóra | 14 | 70 | 2 509 | zabudowa |
| Nadl. Bartoszyce | Sępopol | 14 | 32 | 1 433 | łąki/nieużytki |
| Nadl. Kalisz | Żelazków | 14 | 42 | 1 303 | uprawy |
| Nadl. Chojnów | Góra Kalwaria | 14 | 32 | 975 | las |
| Nadl. Jarocin | Koźmin Wielkopolski | 14 | 49 | 672 | zabudowa |
| Nadl. Górowo Iławeckie | Górowo Iławeckie | 13 | 49 | 5 499 | łąki/nieużytki |
| Nadl. Borki | Węgorzewo | 13 | 51 | 3 589 | łąki/nieużytki |
| Nadl. Srokowo | Barciany | 13 | 47 | 2 638 | łąki/nieużytki |
| Nadl. Celestynów | Sobienie-Jeziory | 13 | 26 | 1 204 | łąki/nieużytki |
| Nadl. Lubartów | Niemce | 13 | 28 | 1 149 | zabudowa |

Komórki z klasą „zabudowa” i pożarami co roku to kandydaci do ręcznej weryfikacji (np. niezamaskowane zakłady, składowiska, poligony), czyli naturalne zadanie dla analityka w pętli.

## Model ryzyka

![Model](fig/model.png)

| Model | ROC-AUC | PR-AUC | pożary w top 5% | w top 10% |
|---|---:|---:|---:|---:|
| LightGBM (pogoda + teren + historia) | 0,869 | 0,0102 | 44,3% | 59,9% |
| Sam FWI | 0,751 | 0,0013 | 15,5% | 27,7% |
| FWI × historia komórki | 0,803 | 0,0045 | 32,7% | 46,7% |
| Sama historia komórki (sezonowa) | 0,772 | 0,0010 | 26,8% | 40,0% |

Etykieta: ≥ 1 wykrycie roślinne VIIRS-SNPP w komórce H3 (~36 km²) danego dnia. Trening 2012–2023, walidacja 2024–2025. Kalibracja: średnia prognoza na walidacji 3,70 vs obserwowana częstość 1,72 na 10 tys. komórko-dni. Model zawyża poziom, bo lata walidacyjne były spokojniejsze niż średnia treningowa; ranking (który komórki są groźniejsze) jest stabilny.

## Ograniczenia

* Satelity widzą pożary od ok. 0,1–1 ha w pogodny dzień; większości z kilku tysięcy rocznych pożarów lasów notowanych przez PSP (zwykle < 1 ha) nie widać z orbity. Ślad incydentu to suma pikseli wykryć, a nie zmierzone pogorzelisko.
* Archiwum FIRMS za 2026 r. nie jest jeszcze opublikowane; bieżący rok zasila tylko strumień NRT (ostatnie 7 dni). Lukę uzupełnia klucz `FIRMS_MAP_KEY`.
* Pogoda pochodzi z ~57 stacji synoptycznych IMGW (komórka → najbliższa stacja). Archiwum terminowe IMGW kończy się na ostatnim opublikowanym miesiącu; dalej działa prognoza met.no.
* „Las” w WorldCover to każde zadrzewienie (także poza lasami), dlatego udziały są wyższe niż oficjalna lesistość.
* Scenariusz rozprzestrzeniania (elipsa FBP) ma charakter poglądowy, nie operacyjny.