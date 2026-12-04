# Generator backend/pozoga/data/dysponowanie.json z ręcznie spisanych tabel 1 i 2 ramowych wytycznych (pdftotext, sprawdzone sumy ratowników).
# Uruchomienie: python backend/pozoga/data/src/gen_dysponowanie.py backend/pozoga/data/dysponowanie.json
import json, sys
DACH = {"poj": {"GCBA": 1, "SD/SH": 1}}
def r(tab, nr, grupa, obiekt, war, poj, rat, dod=None, total=None, kody=(), floors=None, ha=None, persons=None, przyp=(), kinds=(), osp=None, sgr=None):
    row = {"id": f"{tab}-{nr}" + (f"-{war_key(war)}" if war_key(war) else ""), "tab": tab, "nr": nr, "grupa": grupa, "obiekt": obiekt,
           "warunek": war, "pojazdy": poj, "ratownicy": rat, "dodatkowo": dod or {}, "kody": list(kody), "rodzaje": list(kinds),
           "przypisy": list(przyp)}
    if floors: row["kondygnacje"] = floors
    if ha: row["ha"] = ha
    if persons: row["osoby"] = persons
    if osp is not None: row["osp"] = osp
    if sgr: row["sgr"] = sgr
    s = rat + sum(v.get("rat", 0) for v in row["dodatkowo"].values())
    if total is not None and s != total:
        sys.exit(f"suma ratowników {row['id']}: {s} != {total}")
    row["ratownicy_max"] = s
    return row
KEYS = {"do 2 kondygnacji": "do2", "od 3 kondygnacji": "od3", "jednokondygnacyjne": "1k", "pozostałe": "poz", "do 1 ha": "do1ha",
        "powyżej 1 ha": "pow1ha", "tradycyjne": "trad", "wielkoprodukcyjne": "wielko", "na wodzie": "woda", "na lądzie": "lad",
        "przy brzegu": "brzeg", "hale widowiskowe": "hale", "teatry, opery": "teatry", "kina": "kina", "domy kultury": "dk",
        "kluby, dyskoteki": "kluby", "inne, np. tymczasowe": "inne"}
def war_key(w): return KEYS.get(w, "")
D = lambda rat, **kw: {**({"poj": kw["poj"]} if "poj" in kw else {}), **({"sgr": kw["sgr"]} if "sgr" in kw else {}),
                       **({"zestaw": kw["zestaw"]} if "zestaw" in kw else {}), **({"uwaga": kw["uwaga"]} if "uwaga" in kw else {}), "rat": rat}
dach = lambda rat: D(rat, poj={"GCBA": 1, "SD/SH": 1})
POM = "co najmniej jeden zastęp z przyrządami pomiarowymi (przypis 9)"
rows = []
UP = "Obiekty użyteczności publicznej"
F2, F3 = [None, 2], [3, None]
rows += [
 r("P", "1.1", UP, "Administracyjno-biurowe, socjalne (szatnie, stołówki, łaźnie)", "do 2 kondygnacji", {"GBA": 1, "GCBA": 1}, 7, {"dach": dach(5)}, 12, ["101", "303", "306"], F2),
 r("P", "1.1", UP, "Administracyjno-biurowe, socjalne (szatnie, stołówki, łaźnie)", "od 3 kondygnacji", {"GBA": 2, "GCBA": 1, "SD/SH": 1}, 10, {"dach": dach(4)}, 14, ["101", "303", "306"], F3),
 r("P", "1.2", UP, "Oświaty i nauki (szkoły, przedszkola)", "do 2 kondygnacji", {"GBA": 1, "GCBA": 1}, 7, {"dach": dach(5)}, 12, ["102"], F2),
 r("P", "1.2", UP, "Oświaty i nauki (szkoły, przedszkola)", "od 3 kondygnacji", {"GBA": 2, "GCBA": 1, "SD/SH": 1}, 10, {"dach": dach(4)}, 14, ["102"], F3),
 r("P", "1.3", UP, "Szpitale, DPS, żłobki, szkolnictwo specjalne, noclegownie", "jednokondygnacyjne", {"GBA": 1, "GCBA": 1}, 10, {"dach": dach(4)}, 14, ["103"], [None, 1]),
 r("P", "1.3", UP, "Szpitale, DPS, żłobki, szkolnictwo specjalne, noclegownie", "pozostałe", {"GBA": 2, "GCBA": 1, "SD/SH": 1}, 12, {"dach": dach(4)}, 16, ["103"], [2, None]),
 r("P", "1.4", UP, "Przychodnie lekarskie", "do 2 kondygnacji", {"GBA": 1, "GCBA": 1}, 7, {"dach": dach(5)}, 12, [], F2),
 r("P", "1.4", UP, "Przychodnie lekarskie", "od 3 kondygnacji", {"GBA": 1, "GCBA": 1, "SD/SH": 1}, 10, {"dach": dach(4)}, 14, [], F3),
 r("P", "1.5", UP, "Wielkopowierzchniowe, domy towarowe, centra handlowe (strefa pożarowa > 1000 m²)", "", {"GBA": 2, "GCBA": 1, "SD/SH": 1}, 12,
   {"dach": D(6, poj={"GCBA": 1, "SD/SH": 1}, uwaga="działka wodno-pianowe ≥ 2400 l/min (przypis 3)")}, 18, []),
 r("P", "1.6", UP, "Inne obiekty handlowe lub usługowe", "do 2 kondygnacji", {"GBA": 1, "GCBA": 1}, 7, {"dach": dach(5)}, 12, ["104"], F2),
 r("P", "1.6", UP, "Inne obiekty handlowe lub usługowe", "od 3 kondygnacji", {"GBA": 1, "GCBA": 1, "SD/SH": 1}, 10, {"dach": dach(4)}, 14, ["104"], F3),
 r("P", "1.7", UP, "Widowiskowo-sportowe, rozrywkowe", "hale widowiskowe", {"GBA": 1, "GCBA": 1}, 7, {"dach": dach(5)}, 12, ["106"]),
 r("P", "1.7", UP, "Widowiskowo-sportowe, rozrywkowe", "teatry, opery", {"GBA": 2, "GCBA": 1, "SD/SH": 1}, 14, {"dach": dach(4)}, 18, []),
 r("P", "1.7", UP, "Widowiskowo-sportowe, rozrywkowe", "kina", {"GBA": 1, "GCBA": 1}, 10, {"dach": dach(4)}, 14, []),
 r("P", "1.7", UP, "Widowiskowo-sportowe, rozrywkowe", "domy kultury", {"GBA": 1, "GCBA": 1}, 10, {"dach": dach(4)}, 14, []),
 r("P", "1.7", UP, "Widowiskowo-sportowe, rozrywkowe", "kluby, dyskoteki", {"GBA": 2, "GCBA": 1}, 10, {"dach": dach(4)}, 14, []),
 r("P", "1.7", UP, "Widowiskowo-sportowe, rozrywkowe", "inne, np. tymczasowe", {"GBA": 2, "GCBA": 1}, 10, {"dach": dach(4)}, 14, []),
 r("P", "1.8", UP, "Zabytkowe, sakralne, muzea, galerie, skanseny", "", {"GBA": 2, "GCBA": 1, "SD/SH": 1}, 12, {"dach": dach(4)}, 16, ["107", "108", "808"]),
 r("P", "1.9", UP, "Archiwa, biblioteki", "", {"GBA": 2, "GCBA": 1, "GPr": 1}, 10, {"dach": dach(4)}, 14, ["109"]),
 r("P", "1.10", UP, "Pozostałe obiekty użyteczności publicznej", "do 2 kondygnacji", {"GBA": 1, "GCBA": 1}, 7, {"dach": dach(5)}, 12, ["105", "110", "111"], F2),
 r("P", "1.10", UP, "Pozostałe obiekty użyteczności publicznej", "od 3 kondygnacji", {"GBA": 1, "GCBA": 1, "SD/SH": 1}, 10, {"dach": dach(4)}, 14, ["105", "110", "111"], F3),
]
M = "Obiekty mieszkalne"
rows += [
 r("P", "2.1", M, "Hotele, internaty itp.", "do 2 kondygnacji", {"GBA": 1, "GCBA": 1}, 10, {"dach": dach(4)}, 14, ["201", "203", "204", "206", "207"], F2),
 r("P", "2.1", M, "Hotele, internaty itp.", "od 3 kondygnacji", {"GBA": 1, "GCBA": 2, "SD/SH": 1}, 12, {"dach": dach(4)}, 16, ["201", "203", "204", "206", "207"], F3),
 r("P", "2.2", M, "Domy dziecka, domy emerytów", "jednokondygnacyjne", {"GBA": 1, "GCBA": 2}, 10, {"dach": dach(4)}, 14, ["202", "205"], [None, 1]),
 r("P", "2.2", M, "Domy dziecka, domy emerytów", "pozostałe", {"GBA": 2, "GCBA": 1, "SD/SH": 1}, 12, {"dach": dach(4)}, 16, ["202", "205"], [2, None]),
 r("P", "2.3", M, "Budynki jednorodzinne", "", {"GBA": 1, "GCBA": 1}, 7, {"dach": D(2, poj={"SD/SH": 1})}, 9, ["208", "210"]),
 r("P", "2.4", M, "Budynki wielorodzinne", "do 2 kondygnacji", {"GBA": 1, "GCBA": 1}, 10, {"dach": dach(4)}, 14, ["209"], F2),
 r("P", "2.4", M, "Budynki wielorodzinne", "od 3 kondygnacji", {"GBA": 1, "GCBA": 1, "SD/SH": 1}, 12, {"dach": dach(4)}, 16, ["209"], F3),
 r("P", "2.5", M, "Inne mieszkalne (tymczasowe, baraki, altany)", "", {"GBA": 1, "GCBA": 1}, 6, {"dach": dach(4)}, 10, ["211"]),
]
MG = "Obiekty magazynowe"
FN3 = "działka wodno-pianowe ≥ 2400 l/min (przypis 3)"
rows += [
 r("P", "3.1", MG, "Otwarte: place składowe, wiaty, zaplecza budowy", "", {"GBA": 1, "GCBA": 1}, 7, {"subst": D(5, zestaw="POM")}, 12, ["404", "405"], przyp=[FN3]),
 r("P", "3.2", MG, "Stacje i zbiorniki składowe cieczy i gazów palnych (grupa B i C)", "", {"GBA": 1, "GCBA": 2, "GPr": 1}, 10,
   {"dach": dach(4), "subst": D(3, zestaw="POM")}, 17, ["406", "407", "408"], przyp=[FN3]),
 r("P", "3.3", MG, "Zbiorniki materiałów stałych palnych: trociny, mąka, cukier (grupa A)", "", {"GBA": 1, "GCBA": 2, "SD/SH": 1}, 12, {"dach": dach(4)}, 16, []),
 r("P", "3.4", MG, "Zbiorniki metali lekkich i pyłów metali (grupa D)", "", {"GBA": 1, "GPr": 1}, 7,
   {"dach": D(4, poj={"GPr": 1}), "subst": D(3, zestaw="POM")}, 14, []),
 r("P", "3.5", MG, "Budynki magazynowe jednokondygnacyjne", "", {"GBA": 1, "GCBA": 2, "SRt": 1}, 12, {"dach": dach(4), "subst": D(3, zestaw="POM")}, 19,
   ["401", "402", "403"], [None, 1], przyp=[FN3, "SRt zbędny, gdy pierwszy pojazd ma zestaw hydrauliczny (przypis 10)"]),
 r("P", "3.6", MG, "Budynki magazynowe wielokondygnacyjne", "", {"GBA": 1, "GCBA": 2, "SD/SH": 1, "SRt": 1}, 12, {"dach": dach(4), "subst": D(3, zestaw="POM")}, 19,
   ["401", "402", "403"], [2, None], przyp=[FN3]),
 r("P", "3.7", MG, "Magazyny wysokiego składowania", "", {"GBA": 1, "GCBA": 2, "SD/SH": 1, "SRt": 1}, 12, {"dach": dach(4), "subst": D(3, zestaw="POM")}, 19, [], przyp=[FN3]),
]
PR = "Obiekty przemysłowe"
rows += [
 r("P", "4.1", PR, "Hale produkcyjne", "", {"GBA": 1, "GCBA": 1}, 7, {"dach": dach(4), "subst": D(3, zestaw="POM")}, 14, ["301", "302", "304", "305"]),
 r("P", "4.2", PR, "Rurociągi gazowe, stacje redukcyjne w zakładach", "", {"GBA": 1, "GCBA": 1}, 7, {"dach": dach(5)}, 12, []),
 r("P", "4.3", PR, "Rurociągi z cieczami palnymi w zakładach", "", {"GBA": 1, "GCBA": 2}, 10, {"dach": dach(4)}, 14, []),
 r("P", "4.4", PR, "Taśmociągi", "", {"GBA": 1, "GCBA": 2}, 8, {"dach": dach(2)}, 10, []),
 r("P", "4.5", PR, "Tunele kablowe", "", {"GBA": 1, "GCBA": 2}, 10, {}, 10, [], przyp=["dodatkowo GPL lub APL (przypis 5)"]),
 r("P", "4.6", PR, "Stacje transformatorowe, rozdzielnie elektryczne", "", {"GBA": 1, "GCBA": 1, "GPr": 1}, 10, {}, 10, []),
 r("P", "5.1", "Rurociągi", "Rurociągi gazowe, stacje redukcyjne", "", {"GBA": 1, "GCBA": 1, "GPr": 1}, 10, {}, 10, ["307"]),
 r("P", "5.2", "Rurociągi", "Rurociągi z cieczami palnymi, pompownie", "", {"GBA": 1, "GCBA": 2, "GPr": 1}, 10, {}, 10, []),
]
LAS = "jeżeli ze zgłoszenia nie wynika powierzchnia — przyjąć powyżej 1 ha; nie dotyczy lasów z „Sposobami postępowania na wypadek pożaru lasu” (przypis 6)"
rows += [
 r("P", "6.1", "Lasy", "Lasy", "do 1 ha", {"GBA": 1, "GCBA": 1}, 10, {"lasy": D(2, poj={"GCBA": 1})}, 12, ["601", "602", "603", "604", "605", "606"], ha=[None, 1], przyp=[LAS]),
 r("P", "6.1", "Lasy", "Lasy", "powyżej 1 ha", {"GBA": 2, "GCBA": 1}, 12, {"lasy": D(6, poj={"GBA": 1, "GCBA": 1}, uwaga="GBA co najmniej kategorii 2 — uterenowiony (przypis 7)")}, 18,
   ["601", "602", "603", "604", "605", "606"], ha=[1, None], przyp=[LAS]),
 r("P", "7.1", "Rolnictwo", "Uprawy rolne, ścierniska", "do 1 ha", {"GBA": 1, "GCBA": 1}, 7, {}, 7, ["701", "702"], ha=[None, 1]),
 r("P", "7.1", "Rolnictwo", "Uprawy rolne, ścierniska", "powyżej 1 ha", {"GBA": 2, "GCBA": 1}, 12, {}, 12, ["701", "702"], ha=[1, None]),
 r("P", "7.2", "Rolnictwo", "Budynki inwentarskie", "tradycyjne", {"GBA": 1, "GCBA": 2}, 10, {"dach": D(4, poj={"GCBA": 1})}, 14, ["706"]),
 r("P", "7.2", "Rolnictwo", "Budynki inwentarskie", "wielkoprodukcyjne", {"GBA": 2, "GCBA": 2}, 14, {"dach": D(4, poj={"GCBA": 1})}, 18, []),
 r("P", "7.3", "Rolnictwo", "Inne obiekty rolnicze: sterty, stogi, szopy, komórki", "", {"GBA": 1, "GCBA": 1}, 6, {}, 6, ["703", "704", "705", "707"]),
 r("P", "7.4", "Rolnictwo", "Trawy na małym obszarze, torfowiska", "do 1 ha", {"GBA": 1}, 4, {}, 4, ["817"], ha=[None, 1]),
 r("P", "7.5", "Rolnictwo", "Trawy na dużym obszarze, torfowiska", "powyżej 1 ha", {"GBA": 1, "GCBA": 1}, 7, {}, 7, ["817"], ha=[1, None]),
]
TR = "Środki transportu"
SLRT = "SLRt zbędny, gdy pojazd ratowniczo-gaśniczy ma ratowniczy zestaw hydrauliczny (przypis 10)"
rows += [
 r("P", "8.1", TR, "Jeden samochód osobowy, jednoślady", "", {"GBA": 1}, 4, {"osoby": D(2, poj={"SLRt": 1})}, 6, ["501", "504"], przyp=[SLRT]),
 r("P", "8.2", TR, "Więcej niż jeden samochód osobowy, ciężarowe, komunikacja masowa (busy)", "", {"GBA": 1, "GCBA": 1}, 6,
   {"osoby": D(3, poj={"SLRt": 1}), "subst": D(2, zestaw="POM")}, 11, ["502", "503"], przyp=[SLRT]),
 r("P", "8.3", TR, "Środki transportu kolejowego", "", {"GBA": 1, "GCBA": 2}, 10, {"osoby": D(3, poj={"SRt": 1}), "subst": D(3, zestaw="POM")}, 16,
   ["505", "506", "516", "517", "518"], przyp=[SLRT]),
 r("P", "8.4", TR, "Środki transportu lotniczego (awionetki, szybowce, śmigłowce)", "", {"GBA": 1, "GCBA": 1, "SRt": 1, "GPr": 1}, 14, {}, 14, ["507", "508", "509"]),
 r("P", "8.5", TR, "Środki transportu wodnego (statki, promy, barki)", "na wodzie", {"GBA": 1, "GCBA": 1}, 12, {"osoby": D(3, poj={"SLRt": 1}), "subst": D(6, zestaw="POM")}, 21,
   ["510", "511", "512", "513", "514", "515"], przyp=["środek do transportu wodnego sprzętu pożarniczego (przypis 8)", SLRT]),
 r("P", "8.5", TR, "Środki transportu wodnego (statki, promy, barki)", "na lądzie", {"GBA": 1, "GCBA": 1, "SD/SH": 1}, 12, {"osoby": D(3, poj={"SLRt": 1}), "subst": D(6, zestaw="POM")}, 21, [], przyp=[SLRT]),
 r("P", "8.5", TR, "Środki transportu wodnego (statki, promy, barki)", "przy brzegu", {"GBA": 1, "GCBA": 1, "SD/SH": 1}, 12, {"osoby": D(3, poj={"SLRt": 1}), "subst": D(6, zestaw="POM")}, 21, [],
   przyp=["środek do transportu wodnego sprzętu pożarniczego (przypis 8)", SLRT]),
 r("P", "9.1", "Pozostałe", "Śmietniki", "", {"GBA": 1}, 4, {}, 4, ["801", "802"]),
 r("P", "9.2", "Pozostałe", "Wysypiska", "", {"GBA": 1}, 6, {}, 6, [], przyp=["w tabeli: GBA + GCBA (1+1)"]) if False else
 r("P", "9.2", "Pozostałe", "Wysypiska", "", {"GBA": 1, "GCBA": 1}, 6, {}, 6, []),
]
# ---- Tabela 2: miejscowe zagrożenia
SGR_ALL = "w zależności od potrzeb SGPR, SGRW, SGRT, SGRW-N, SGRChem (*)"
P2 = "co najmniej jeden zastęp z przyrządami kontrolno-pomiarowymi i sprzętem chem-eko poziomu podstawowego (przypis 2)"
M8 = "mobilna baza sprzętu medycznego (przypis 8)"
B = "Budowlane"
rows += [
 r("MZ", "1.1", B, "Zagrożenie tylko zwierząt lub mienia", "", {"GBA": 1}, 4,
   {"zewn": D(2, poj={"SD/SH": 1}), "rt": D(2, poj={"SLRt": 1}), "subst": D(2, zestaw="POM")}, 10, kinds=["budowlane"], persons=[0, 0], przyp=[SGR_ALL, P2]),
 r("MZ", "1.2", B, "Zagrożenie pojedynczych osób (do 2)", "", {"GBA": 1, "SRt": 1}, 7,
   {"zewn": D(4, poj={"GBA": 1, "SD/SH": 1}, uwaga="+GBA albo GCBA"), "katastrofa": D(2, sgr="SGPR"), "subst": D(2, zestaw="POM")}, 15,
   kinds=["budowlane"], persons=[1, 2], przyp=[SGR_ALL, "zastęp gotowy do działań poszukiwawczo-ratowniczych na poziomie podstawowym (przypis 3)", P2]),
 r("MZ", "1.3", B, "Zagrożenie większej liczby osób (od 3)", "", {"GBA": 2, "SRt": 1}, 10,
   {"zewn": D(2, poj={"SD/SH": 1}), "katastrofa": D(2, sgr="SGPR"), "subst": D(2, zestaw="POM")}, 16,
   kinds=["budowlane"], persons=[3, None], przyp=[SGR_ALL, "przypis 3 (poszukiwawczo-ratownicze)", P2, M8]),
]
K = "W komunikacji lotniczej, drogowej, kolejowej, wodnej"
rows += [
 r("MZ", "2.1", K, "Zagrożenie tylko zwierząt, mienia lub środowiska", "", {"GBA": 1}, 4,
   {"rt": D(2, poj={"SLRt": 1}), "woda": D(2, uwaga="sprzęt pływający"), "subst": D(2, zestaw="POM")}, 10, kinds=["mz_drogowe"], persons=[0, 0], przyp=[SGR_ALL, P2]),
 r("MZ", "2.2", K, "Zagrożenie pojedynczych osób (do 2)", "", {"GBA": 1, "SRt": 1}, 7,
   {"woda": D(3, sgr="SGRW-N"), "subst": D(2, zestaw="POM")}, 12, kinds=["mz_drogowe"], persons=[1, 2],
   przyp=[SGR_ALL, "zastęp gotowy do ratownictwa wodnego na poziomie podstawowym (przypis 4)", P2]),
 r("MZ", "2.3", K, "Zagrożenie większej liczby osób (od 3)", "", {"GBA": 2, "SRt": 1}, 10,
   {"woda": D(3, sgr="SGRW-N"), "subst": D(2, zestaw="POM")}, 15, kinds=["mz_drogowe"], persons=[3, None], przyp=[SGR_ALL, "przypis 4", P2, M8]),
]
C = "Chemiczne (awaria, emisja)"
rows += [
 r("MZ", "3.1", C, "Zagrożenie tylko zwierząt lub mienia", "", {"GBA": 1}, 6,
   {"zewn": D(2, poj={"SD/SH": 1}), "rt": D(2, poj={"SLRt": 1})}, 10, kinds=["chemiczne", "co_gaz"], persons=[0, 0], przyp=[SGR_ALL, P2]),
 r("MZ", "3.2", C, "Zagrożenie pojedynczych osób (do 2)", "", {"GBA": 1, "GCBA": 1, "SRt": 1}, 12, {"zewn": D(2, poj={"SD/SH": 1})}, 14,
   kinds=["chemiczne", "co_gaz"], persons=[1, 2], przyp=[SGR_ALL, P2]),
 r("MZ", "3.3", C, "Zagrożenie większej liczby osób (od 3)", "", {"GBA": 2, "GCBA": 1, "SRt": 1}, 16, {"zewn": D(2, poj={"SD/SH": 1})}, 18,
   kinds=["chemiczne", "co_gaz"], persons=[3, None], przyp=[SGR_ALL, P2, M8]),
]
NOOSP = "nie dysponować OSP (***)"
T = "Współpraca podczas zdarzeń o charakterze terrorystycznym"
rows += [
 r("MZ", "4.1", "Radiacyjne", "Zdarzenia radiacyjne", "", {"GBA": 1}, 3, {}, 3, kinds=["cbrne"], osp=False, sgr="SGRChem", przyp=[NOOSP, P2]),
 r("MZ", "5.1", T, "Podejrzenie zagrożenia czynnikiem CBRNE", "", {"GBA": 1}, 6, {"subst": D(6, sgr="SGRChem")}, 12, kinds=["cbrne"], osp=False,
   przyp=[NOOSP, "w razie potrzeby robot, GC/MS, zdalna detekcja, ubranie przeciwodłamkowe, RTG z obsługą (przypis 6)", M8]),
 r("MZ", "5.2", T, "Niezidentyfikowana przesyłka", "", {"GBA": 1}, 6, {"subst": D(6, sgr="SGRChem")}, 12, kinds=["cbrne"],
   przyp=["przypis 6", "transport do laboratorium (przypis 7)"]),
 r("MZ", "5.3", T, "Podejrzenie podłożenia ładunku wybuchowego", "", {"GBA": 1}, 4, {}, 4, kinds=["cbrne"], przyp=["GBA z modułem technicznym (przypis 5)"]),
 r("MZ", "5.4", T, "Zdarzenia powybuchowe", "", {"GBA": 1}, 6, {}, 6, kinds=["cbrne"], sgr="SGRChem", przyp=[M8]),
 r("MZ", "5.5", T, "Zabezpieczenie działań kontrterrorystycznych", "", {"GBA": 1}, 4, {}, 4, kinds=["cbrne"], przyp=["GBA z modułem technicznym (przypis 5)", M8]),
 r("MZ", "6.1", "Zagrożenia czynnikiem biologicznym", "Podejrzenie czynnika biologicznego — odzwierzęcego", "", {"GBA": 1}, 6, {}, 6, kinds=["cbrne"]),
 r("MZ", "6.2", "Zagrożenia czynnikiem biologicznym", "Podejrzenie czynnika biologicznego — odludzkiego („Biohazard”)", "", {"GBA": 1}, 6, {}, 6, kinds=["cbrne"],
   przyp=["SGRChem zależnie od czynnika i zakresu czynności (przypis 10)"]),
 r("MZ", "7.1", "Izolowane zdarzenia ratownictwa medycznego", "IZRM", "", {"GBA": 1}, 3, {}, 3, kinds=["medyczne"], osp="KPP",
   przyp=["dowolny zastęp z zestawem R1 i AED (przypis 9)", "OSP tylko z 2 strażakami z ważnym tytułem ratownika KPP (**)"]),
]
I = "Inne MZ: silne wiatry, przybory wód, intensywne opady, obszary wodne"
rows += [
 r("MZ", "8.1", I, "Zagrożenie tylko zwierząt lub mienia", "", {"GBA": 1}, 3,
   {"zewn": D(2, poj={"SD/SH": 1}), "rt": D(3, poj={"SLRt": 1}), "woda": D(2, uwaga="sprzęt pływający"), "subst": D(0, zestaw="POM")}, 10,
   kinds=["wichura", "podtopienie", "woda_lod"], persons=[0, 0], przyp=[SGR_ALL, P2]),
 r("MZ", "8.2", I, "Zagrożenie pojedynczych osób (do 2)", "", {"GBA": 1, "SRt": 1}, 6,
   {"zewn": D(2, poj={"SD/SH": 1}), "woda": D(2, sgr="SGRW-N"), "subst": D(0, zestaw="POM")}, 10, kinds=["wichura", "podtopienie", "woda_lod"], persons=[1, 2], przyp=[SGR_ALL, P2]),
 r("MZ", "8.3", I, "Zagrożenie większej liczby osób (od 3)", "", {"GBA": 2, "SRt": 1}, 10,
   {"zewn": D(2, poj={"SD/SH": 1}), "woda": D(2, sgr="SGRW-N"), "subst": D(0, zestaw="POM")}, 14, kinds=["wichura", "podtopienie", "woda_lod"], persons=[3, None],
   przyp=[SGR_ALL, P2, M8]),
]
ids = [x["id"] for x in rows]
assert len(ids) == len(set(ids)), [i for i in ids if ids.count(i) > 1]
out = {
  "zrodlo": "Ramowe wytyczne dysponowania — Tabela nr 1 (Pożary) i Tabela nr 2 (Miejscowe zagrożenia), załączniki opublikowane na gov.pl; przepisane ręcznie. Wzorzec — komenda może dostosować ten plik.",
  "pojazdy": {"GBA": "średni samochód ratowniczo-gaśniczy (grupa GBA)", "GCBA": "ciężki samochód ratowniczo-gaśniczy (grupa GCBA)",
              "SD/SH": "samochód z drabiną mechaniczną lub podnośnikiem", "SRt": "średni samochód ratownictwa technicznego",
              "SLRt": "lekki samochód ratownictwa technicznego", "GPr": "samochód proszkowy (zamiennie gaśnica przewoźna proszkowa)"},
  "zestawy": {"POM": "przyrządy kontrolno-pomiarowe (chem.)", "R1": "zestaw ratownictwa medycznego R1 + AED", "HYD": "ratowniczy zestaw hydrauliczny"},
  "grupy": {"SGRChem": "SGR chemiczno-ekologiczna", "SGRW-N": "SGR wodno-nurkowa", "SGRWys": "SGR wysokościowa", "SGRT": "SGR techniczna",
            "SGPR": "SGR poszukiwawczo-ratownicza", "SGS": "SGR z psami ratowniczymi"},
  "okolicznosci": {
    "P": {"dach": "potwierdzony pożar dachu, poddasza, zewnętrzny lub na wysokości", "lasy": "II–III stopień zagrożenia pożarowego lasów",
          "osoby": "osoby zagrożone, uwięzione lub zagrożenie w komunikacji", "subst": "potwierdzone zagrożenie od substancji niebezpiecznych"},
    "MZ": {"zewn": "działania z zewnątrz obiektu od 3 kondygnacji nadziemnej", "rt": "konieczne użycie sprzętu ratownictwa technicznego",
           "katastrofa": "katastrofa budowlana", "woda": "działania na wodzie / sprzęt pływający", "subst": "potwierdzone zagrożenie od substancji niebezpiecznych"}},
  "uwagi": ["GBA oznacza grupę pojazdów ratowniczo-gaśniczych klasy średniej, GCBA — klasy ciężkiej (uwaga do tabeli 1).",
            "Pożar dachu / na wysokości: działania powyżej jednej kondygnacji nadziemnej poza obrębem bryły obiektu."],
  "wiersze": rows,
}
json.dump(out, open(sys.argv[1], "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(len(rows), "wierszy")
