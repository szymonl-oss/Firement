# Pożary przyrodnicze w Polsce — raport analityczny platformy Pożoga
_Wygenerowano 2026-12-02 z danych otwartych: NASA FIRMS (VIIRS/MODIS), IMGW-PIB, ESA WorldCover, GUGiK PRG, OpenStreetMap, IBL. Wszystkie liczby wylicza `pozoga.report` bezpośrednio z bazy._

## Najważniejsze wnioski

1. **80% wykryć satelitarnych „pożarów” nad Polską to nie pożary**, tylko źródła statyczne (elektrownie, huty, koksownie, pochodnie). Sam FIRMS oznacza 72% jako `type=2`; nasza maska (670 komórek H3 ~0,7 km²) usuwa dodatkowo 13 621 wykryć, które FIRMS uznał za roślinność. Bez tego filtra każda mapa „pożarów” Polski jest mapą przemysłu.
2. **Sezon ma dwa szczyty i oba są rolnicze**: marzec–kwiecień (46% wykryć roślinnych — wypalanie traw) oraz sierpień (15% — ścierniska po żniwach). Pożary lasów to mniejszość incydentów widocznych z orbity.
3. **Wypalanie traw maleje, pożary pól rosną.** Trend 2012–2025: łąki/nieużytki -10,3 incydentu/rok, uprawy/mozaika rolna +5,2/rok, las -2,8/rok. Kampanie przeciw wypalaniu traw działają; problem przesuwa się na ścierniska i resztki pożniwne.
4. **Pogoda działa jak mnożnik.** W marcu–wrześniu FWI ≥ 21,3 (klasa „wysoka” EFFIS) występuje w 12% dni, ale w takie dni zaczyna się 28% pożarów lasów i 28% pożarów upraw. Torfowiska palą się przy niższym FWI (tylko 10% startów przy FWI ≥ 21,3), bo decyduje o nich wiosenna sucha trawa i stan wód, a nie upał.
5. **Efekt weekendu jest słaby.** Weekendy to 28,6% dni, a startuje w nich 30,7% incydentów rolniczych i 29,9% leśnych. Hipoteza „Polacy palą trawy w sobotę” potwierdza się tylko w niewielkim stopniu.
6. **Mało jest pożarów „w dziczy”.** 88% incydentów ma ≥ 200 budynków w promieniu 2 km; mediana odległości do najbliższej remizy (PSP/OSP) to 2,1 km (90. percentyl 4,7 km). W Polsce problemem jest raczej styk pożaru z zabudową (WUI) niż czas dojazdu.
7. **Typowy incydent widziany z orbity jest mały.** Mediana śladu to 11 ha; tylko 203 z 17 709 incydentów (1,1%) przekracza 200 ha i odpowiadają one za 10% łącznej powierzchni śladu. Polska nie ma (jeszcze) reżimu megapożarów: ryzyko to wiele małych, powtarzalnych zdarzeń.
8. **Model ryzyka bije sam FWI.** Na latach 2024–2025 (niewidzianych w treningu) ROC-AUC 0,865 vs 0,753. W 10% komórko-dni o najwyższym wyniku mieści się 60% pożarów (sam FWI: 28%). Najsilniejsze cechy to wilgotność powietrza, historia pożarów komórki w danym sezonie i FFMC: **pożary w Polsce wracają w te same miejsca**.
9. **Satelita widzi ułamek pożarów, ale dobrze oddaje lata.** Wobec statystyki GUS (dane PSP i LP, 2012–2025) z orbity widać 4,1% pożarów lasów i 3,6% pożarów upraw, łąk i nieużytków. Korelacja rang lat to jednak 0,80 (lasy) i 0,79 (tereny otwarte): lata złe według PSP są złe także z orbity. Według GUS wyładowania odpowiadają za 0,7% pożarów lasów, a podpalenia za 36%.

![Sezonowość](fig/sezonowosc.png)

_Źródła statyczne też mają letni szczyt, bo latem jest mniej chmur i satelita częściej widzi te same kominy. Nie mają jednak szczytu marcowo-kwietniowego, a pożary roślinności mają: to sygnatura wypalania traw._

![Incydenty wg lat](fig/incydenty_lata.png)

## Studium przypadku: Biebrza, kwiecień 2020

Platforma odtwarza pożar Biebrzańskiego Parku Narodowego jako **jeden incydent**: od 19.04 23:36 UTC do 23.04 11:50 UTC, 420 wykryć, ślad 4 824 ha (oficjalnie spłonęło ok. 5,5 tys. ha), Σ FRP 12 742 MW, klasa terenu: **torfowisko/mokradło**. FWI w dniu startu: 18,9; model przypisał komórce 0,34% szans na pożar w tym dniu (~20× średnia). Najbliższa remiza: 7,0 km.

## Wiarygodność: satelita a statystyka oficjalna (GUS)

![Walidacja](fig/walidacja_gus.png)

| Grupa | pożary GUS | incydenty satelitarne | wykrywalność | korelacja rang lat | korelacja w województwach (lata) | między województwami |
|---|---:|---:|---:|---:|---:|---:|
| lasy | 92 436 | 3 776 | 4,1% | 0,80 | 0,62 | 0,39 |
| uprawy, łąki, rżyska i nieużytki | 356 117 | 12 942 | 3,6% | 0,79 | 0,60 | 0,68 |

Wykrywalność pożarów lasów jest najwyższa w województwach małopolskie, warmińsko-mazurskie, podkarpackie (duże, szybkie pożary borów), a najniższa w pomorskie, łódzkie, kujawsko-pomorskie. Ślad satelitarny jest 3,1× większy od powierzchni z GUS, bo piksel VIIRS (375 m) zawyża mały pożar. Wniosek: platforma nie zastępuje ewidencji PSP, ale jest wiarygodnym wskaźnikiem *zmienności* zagrożenia i wykrywa duże zdarzenia w czasie bliskim rzeczywistemu.

## Spalona powierzchnia z Sentinel-2 (dNBR)

Dla 519 incydentów ≥ 100 ha od 2017 r. platforma liczy różnicowy wskaźnik spalenizny (dNBR) z mozaik bezchmurnych scen Sentinel-2 przed i po pożarze. Wynik wiarygodny: 289; niepewny, bo na terenie rolniczym (żniwa i orka też obniżają NBR): 207; bez wystarczająco bezchmurnych scen: 23.

| Teren | incydenty | ślad VIIRS [ha] | spalone dNBR ≥ 0,10 [ha] | stosunek |
|---|---:|---:|---:|---:|
| las | 81 | 13 232 | 8 643 | 0,65 |
| las/mozaika | 26 | 4 133 | 2 970 | 0,72 |
| torfowisko/mokradło | 4 | 5 450 | 4 237 | 0,78 |
| łąki/nieużytki | 178 | 34 500 | 27 921 | 0,81 |

Na Biebrzy (IV 2020) dNBR daje ok. 4 tys. ha spalenizny (2,3 tys. ha o ciężkości co najmniej umiarkowanej) przy oficjalnych ~5,5 tys. ha: część pożaru torfowiskowego pod wodą i trzciną daje słaby sygnał NBR.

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
| LightGBM v2 (+ las BDL, gleba MERRA-2, NDVI, czas od pożaru), skalibrowany | 0,865 | 0,0027 | 46,7% | 59,8% |
| LightGBM v2 bez kalibracji | 0,865 | 0,0027 | 46,7% | 59,8% |
| LightGBM v1 (pogoda + teren + historia), skalibrowany | 0,866 | 0,0031 | 43,2% | 58,3% |
| LightGBM v1 bez kalibracji (poprzednia wersja) | 0,866 | 0,0031 | 43,2% | 58,3% |
| Sam FWI | 0,753 | 0,0005 | 15,7% | 27,7% |
| FWI × historia komórki | 0,804 | 0,0011 | 32,7% | 47,1% |
| Sama historia komórki (sezonowa) | 0,772 | 0,0034 | 25,7% | 40,0% |

Etykieta: ≥ 1 wykrycie roślinne VIIRS-SNPP w komórce H3 (~36 km²) danego dnia. Trening 2012–2021, kalibracja izotoniczna 2022–2023, test 2024–2025. Model v2 dodaje strukturę drzewostanów z Banku Danych o Lasach, wilgotność gleby i opad z reanalizy MERRA-2 (NASA POWER), NDVI z MODIS oraz czas od ostatniego pożaru w komórce. Wszystkie te cechy są brane z opóźnieniem ≥ 8 dni, więc nadają się do prognozy na tydzień naprzód.

**Kalibracja.** Średnia prognoza na teście: 1,79 wobec obserwowanej częstości 1,72 na 10 tys. komórko-dni (przed kalibracją 4,35, czyli 2,5× za dużo: lata testowe były spokojniejsze niż średnia treningowa).

**Co dały nowe cechy?** Niewiele w ROC-AUC (ranking v1 i v2 jest podobny), więcej w najwyższym przedziale ryzyka (top 5% komórko-dni). Najważniejszy zysk v2 to poprawnie skalibrowane prawdopodobieństwa i cechy znane z wyprzedzeniem.

### Prognoza na 1–7 dni

![Wyprzedzenie](fig/prognoza_wyprzedzenie.png)

Ten sam model, ta sama pogoda wolnozmienna; zmienia się tylko pogoda dnia docelowego: obserwowana (górna granica), z archiwalnych przebiegów prognoz Open-Meteo albo z dnia wydania (persystencja, dolna granica).

Z prawdziwą prognozą pogody model łapie 46% pożarów w top 10% przy wyprzedzeniu 1 dnia i 39% przy 7 dniach (te same dni z pogodą obserwowaną: 58%). Archiwum prognoz obejmuje wiosnę 2024–2025 (pokrycie 2% wierszy testowych sezonu III–X, 69 dni z pożarem). **To wstępna ocena na małej próbie**: darmowy limit Open-Meteo pozwolił pobrać tylko część punktów; pełną ocenę daje `make skill`.

Persystencja pogody traci szybko: 46% przy 1 dniu, 26% przy 7 dniach.

## Delta: czy ostrzegłaby z wyprzedzeniem? Powódź IX 2024

Silnik Delta policzono dzień po dniu (wydania 9–20 IX 2024) tak, jak działałby rano w każdym dniu: prognozy z archiwum przebiegów modeli (Open-Meteo Previous Runs), stany wód z dnia poprzedniego (średnie dobowe IMGW), strefy zalewowe ISOK, **bez ostrzeżeń IMGW** (archiwum nie jest otwarte). Ocena per komenda powiatowa PSP: sygnał = pierwszy dzień wydania z poziomem powodziowym ≥ wysokie w horyzoncie 72 h; obserwacja = pierwszy dzień, gdy średni dobowy stan któregokolwiek wodowskazu z ustalonymi stanami przekroczył stan alarmowy (pomocniczo ostrzegawczy).

* Komendy z przekroczeniem stanu alarmowego: **52**; sygnał nie później niż przekroczenie: **51**.
* Wszystkie weryfikowalne komendy: 121 — trafienia 64, spóźnienia 6, chybienia 2, fałszywe alarmy 49.
* Mediana wyprzedzenia przy trafieniu: **3 dni**.

Fałszywe alarmy to głównie południowo-wschodnia Polska (Małopolska, Podkarpacie, Świętokrzyskie): prognozy niżu Boris dawały tam ulewy, ale średnie dobowe stany wodowskazów nie przekroczyły stanu ostrzegawczego. Część z nich mogła być lokalnymi podtopieniami, których wodowskazy nie widzą.

Backtest progów (prognoza z wyprzedzeniem vs reanaliza ERA5, IX 2024 – II 2025, próg „wysokie”):

| zjawisko | wyprzedzenie | zdarzeń | POD | FAR | CSI |
|---|---|---|---|---|---|
| porywy | 1 d | 16 | 0.12 | 0.78 | 0.09 |
| porywy | 3 d | 16 | 0.00 | 1.00 | 0.00 |
| opad dobowy | 1 d | 8 | 0.62 | 0.38 | 0.45 |
| opad dobowy | 3 d | 8 | 0.38 | 0.25 | 0.33 |

ERA5 (~30 km) wygładza porywy i opady konwekcyjne, więc FAR dla porywów jest zawyżony; to ocena prognozy i progów zjawisk, nie skutków (otwartych danych o interwencjach PSP brak).

## Ograniczenia

* Satelity widzą pożary od ok. 0,1–1 ha w pogodny dzień; większości z kilku tysięcy rocznych pożarów lasów notowanych przez PSP (zwykle < 1 ha) nie widać z orbity. Ślad incydentu to suma pikseli wykryć, a nie zmierzone pogorzelisko.
* Archiwum FIRMS za 2026 r. nie jest jeszcze opublikowane; bieżący rok zasila tylko strumień NRT (ostatnie 7 dni). Lukę uzupełnia klucz `FIRMS_MAP_KEY`.
* Pogoda pochodzi z ~57 stacji synoptycznych IMGW (komórka → najbliższa stacja). Archiwum terminowe IMGW kończy się na ostatnim opublikowanym miesiącu; dalej działa prognoza met.no.
* „Las” w WorldCover to każde zadrzewienie (także poza lasami), dlatego udziały są wyższe niż oficjalna lesistość.
* Scenariusz rozprzestrzeniania (elipsa FBP) ma charakter poglądowy, nie operacyjny.