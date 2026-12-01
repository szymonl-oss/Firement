"""Generator raportu analitycznego „Pożary przyrodnicze w Polsce” (Markdown + wykresy PNG).

Wszystkie liczby w raporcie są wyliczane z bazy przy każdym uruchomieniu.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from . import db  # noqa: E402

OUT = Path(__file__).resolve().parents[2] / "reports"
FIG = OUT / "fig"

# paleta (tryb jasny) — sloty kategoryczne i tusze wykresów
C = {"las": "#008a17", "trawy": "#f2a600", "uprawy": "#f47230", "torf": "#00b894", "static": "#6a4ce2",
     "blue": "#257de0", "ink": "#191919", "ink2": "#666666", "grid": "#e7e7e7", "axis": "#c2c2c2"}


def _style(ax, title: str, ylabel: str = ""):
    ax.set_title(title, loc="left", fontsize=11, color=C["ink"], fontweight="bold")
    ax.set_ylabel(ylabel, color=C["ink2"], fontsize=9)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(C["axis"])
    ax.tick_params(colors=C["ink2"], labelsize=8, length=0)
    ax.grid(axis="y", color=C["grid"], linewidth=0.8)
    ax.set_axisbelow(True)


def q(sql: str, params=None) -> pd.DataFrame:
    return db.query_df(sql, params)


def build() -> Path:
    FIG.mkdir(parents=True, exist_ok=True)
    f = {}

    # 1. Udział źródeł statycznych
    s = q("""SELECT count(*) n, count(*) FILTER (WHERE is_static) st,
                    count(*) FILTER (WHERE firms_type = 2) t2
             FROM hotspot WHERE source='VIIRS_SNPP' AND firms_type IS NOT NULL""").iloc[0]
    f["static_share"] = s.st / s.n
    f["firms_t2_share"] = s.t2 / s.n
    f["n_static_cells"] = int(q("SELECT count(*) n FROM static_source")["n"].iloc[0])
    f["own_mask_veg"] = int(q("SELECT count(*) n FROM hotspot WHERE is_static AND firms_type = 0")["n"].iloc[0])

    # 2. Sezonowość
    season = q("""SELECT extract(month FROM acq_date)::int m,
                         count(*) FILTER (WHERE NOT is_static) / 14.0 veg, count(*) FILTER (WHERE is_static) / 14.0 st
                  FROM hotspot WHERE source='VIIRS_SNPP' AND acq_date BETWEEN '2012-01-01' AND '2025-12-31'
                  GROUP BY 1 ORDER BY 1""")
    f["spring_share"] = season[season.m.isin([3, 4])].veg.sum() / season.veg.sum()
    f["aug_share"] = season[season.m.isin([8])].veg.sum() / season.veg.sum()
    fig, ax = plt.subplots(figsize=(7, 3))
    months = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"]
    ax.plot(months, season.veg, color=C["uprawy"], lw=2, label="pożary roślinności")
    ax.plot(months, season.st, color=C["static"], lw=2, label="źródła statyczne (odfiltrowane)")
    _style(ax, "Wykrycia VIIRS-SNPP nad Polską — średnio na rok, 2012–2025", "wykrycia / rok")
    ax.legend(frameon=False, fontsize=8, labelcolor=C["ink2"])
    fig.tight_layout()
    fig.savefig(FIG / "sezonowosc.png", dpi=160)
    plt.close(fig)

    # 3. Incydenty wg lat i terenu + trendy
    yearly = q("""SELECT extract(year FROM start_ts)::int y,
                    count(*) FILTER (WHERE landcover LIKE 'las%%') las,
                    count(*) FILTER (WHERE landcover = 'łąki/nieużytki') trawy,
                    count(*) FILTER (WHERE landcover IN ('uprawy','mozaika rolna')) uprawy,
                    count(*) FILTER (WHERE landcover = 'torfowisko/mokradło') torf,
                    count(*) n, round(sum(area_ha)) ha
                  FROM incident WHERE start_ts BETWEEN '2012-01-01' AND '2025-12-31' GROUP BY 1 ORDER BY 1""")
    fig, ax = plt.subplots(figsize=(7, 3.2))
    bottom = pd.Series(0, index=yearly.index, dtype=float)
    for col, color, label in (("las", C["las"], "las"), ("trawy", C["trawy"], "łąki/nieużytki"),
                              ("uprawy", C["uprawy"], "uprawy/mozaika rolna"), ("torf", C["torf"], "torfowiska")):
        ax.bar(yearly.y, yearly[col], bottom=bottom, color=color, width=0.7, label=label, edgecolor="white", linewidth=1)
        bottom += yearly[col]
    _style(ax, "Incydenty pożarowe wg rodzaju terenu (satelity, po filtrze przemysłu)", "incydenty / rok")
    ax.set_xticks(yearly.y)
    ax.legend(frameon=False, fontsize=8, ncol=4, labelcolor=C["ink2"], loc="upper left", bbox_to_anchor=(0, -0.1))
    fig.tight_layout()
    fig.savefig(FIG / "incydenty_lata.png", dpi=160)
    plt.close(fig)
    trend = {}
    for col in ("las", "trawy", "uprawy", "torf"):
        x = yearly.y - yearly.y.mean()
        trend[col] = float((x * (yearly[col] - yearly[col].mean())).sum() / (x ** 2).sum())
    f["trend"] = trend
    f["yearly"] = yearly

    # 4. Dzień tygodnia
    wd = q("""SELECT (landcover IN ('łąki/nieużytki','uprawy','mozaika rolna')) agri,
                     avg((extract(isodow FROM start_ts) IN (6,7))::int) weekend, count(*) n
              FROM incident WHERE start_ts >= '2012-01-01' AND landcover <> 'zabudowa' GROUP BY 1""")
    f["weekend"] = {("rolnicze" if r.agri else "leśne/inne"): float(r.weekend) for r in wd.itertuples()}

    # 5. FWI w dniu startu vs klimatologia
    fw = q("""SELECT landcover, avg((fwi_at_start >= 21.3)::int) high, count(*) n FROM incident
              WHERE fwi_at_start IS NOT NULL AND start_ts >= '2012-01-01' GROUP BY 1""")
    base = float(q("""SELECT avg((fwi >= 21.3)::int) b FROM weather_daily
                      WHERE extract(month FROM date) BETWEEN 3 AND 9 AND date BETWEEN '2012-01-01' AND '2025-12-31'""")["b"].iloc[0])
    f["fwi_base"] = base
    f["fwi_high"] = {r.landcover: float(r.high) for r in fw.itertuples()}

    # 6. Rozmiar, ekspozycja, dostępność
    sz = q("""SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY area_ha) med,
                     sum(area_ha) FILTER (WHERE area_ha >= 200) / sum(area_ha) big_share,
                     count(*) FILTER (WHERE area_ha >= 200) n_big, count(*) n,
                     percentile_cont(0.5) WITHIN GROUP (ORDER BY station_km) st_med,
                     percentile_cont(0.9) WITHIN GROUP (ORDER BY station_km) st_p90,
                     avg((buildings_2km >= 200)::int) near_build
              FROM incident WHERE start_ts >= '2012-01-01'""").iloc[0]
    f["size"] = sz

    # 7. Regiony
    reg = q("""SELECT a.name, count(*) n, round(sum(i.area_ha)) ha,
                      count(*) / (ST_Area(a.geom::geography) / 1e8) per100
               FROM incident i JOIN admin_unit a ON a.id = i.woj_id
               WHERE i.start_ts >= '2012-01-01' GROUP BY a.name, a.geom ORDER BY per100 DESC""")
    nadl = q("""SELECT a.name, count(*) FILTER (WHERE i.landcover LIKE 'las%%') forest, count(*) n
                FROM incident i JOIN admin_unit a ON a.id = i.nadl_id WHERE i.start_ts >= '2012-01-01'
                GROUP BY a.name ORDER BY forest DESC LIMIT 10""")
    hot = q("""SELECT n.name nadl, gm.name gmina, count(DISTINCT extract(year FROM i.start_ts)) yrs, count(*) n,
                      round(sum(i.area_ha)) ha, mode() WITHIN GROUP (ORDER BY i.landcover) lc
               FROM incident i JOIN grid_cell g ON g.h3 = i.h3_r6
               LEFT JOIN admin_unit n ON n.id = g.nadl_id LEFT JOIN admin_unit gm ON gm.id = g.gmi_id
               WHERE i.start_ts BETWEEN '2012-01-01' AND '2025-12-31'
               GROUP BY g.h3, n.name, gm.name ORDER BY yrs DESC, ha DESC LIMIT 10""")

    # 8. Biebrza 2020
    bb = q("""SELECT start_ts, end_ts, n_hotspots, round(area_ha) ha, round(sum_frp) frp, landcover, fwi_at_start,
                     risk_at_start, station_km
              FROM incident WHERE start_ts BETWEEN '2020-04-15' AND '2020-04-25'
                AND ST_DWithin(centroid, ST_SetSRID(ST_MakePoint(22.8, 53.55), 4326), 0.3)
              ORDER BY area_ha DESC LIMIT 1""")

    # 9. Model
    model = json.loads((OUT / "model_metrics.json").read_text()) if (OUT / "model_metrics.json").exists() else None
    if model:
        m = pd.DataFrame(model["metrics"])
        fig, ax = plt.subplots(figsize=(7, 2.6))
        ax.barh(m.model[::-1], m.capture_top10pct[::-1] * 100, color=C["blue"], height=0.55)
        for i, v in enumerate(m.capture_top10pct[::-1] * 100):
            ax.text(v + 1, i, f"{v:.0f}%", va="center", fontsize=8, color=C["ink"])
        _style(ax, f"Odsetek pożarów w 10% komórko-dni o najwyższym wyniku (walidacja {model['valid_years'][0]}–{model['valid_years'][1]})")
        ax.grid(axis="x", color=C["grid"])
        ax.grid(axis="y", visible=False)
        ax.set_xlim(0, 100)
        fig.tight_layout()
        fig.savefig(FIG / "model.png", dpi=160)
        plt.close(fig)

    # ---------------------------------------------------------------- Markdown
    P = lambda v, d=0: f"{v * 100:.{d}f}%".replace(".", ",")  # noqa: E731
    N = lambda v, d=0: f"{v:,.{d}f}".replace(",", " ").replace(".", ",")  # noqa: E731
    t = f["trend"]
    lines = [
        "# Pożary przyrodnicze w Polsce — raport analityczny platformy Pożoga",
        f"_Wygenerowano {date.today().isoformat()} z danych otwartych: NASA FIRMS (VIIRS/MODIS), IMGW-PIB, ESA WorldCover, "
        "GUGiK PRG, OpenStreetMap, IBL. Wszystkie liczby wylicza `pozoga.report` bezpośrednio z bazy._",
        "",
        "## Najważniejsze wnioski",
        "",
        f"1. **{P(f['static_share'])} wykryć satelitarnych „pożarów” nad Polską to nie pożary**, tylko źródła statyczne "
        f"(elektrownie, huty, koksownie, pochodnie). Sam FIRMS oznacza {P(f['firms_t2_share'])} jako `type=2`; nasza maska "
        f"({N(f['n_static_cells'])} komórek H3 ~0,7 km²) usuwa dodatkowo {N(f['own_mask_veg'])} wykryć, które FIRMS uznał za roślinność. "
        "Bez tego filtra każda mapa „pożarów” Polski jest mapą przemysłu.",
        f"2. **Sezon ma dwa szczyty i oba są rolnicze**: marzec–kwiecień ({P(f['spring_share'])} wykryć roślinnych — wypalanie traw) "
        f"oraz sierpień ({P(f['aug_share'])} — ścierniska po żniwach). Pożary lasów to mniejszość incydentów widocznych z orbity.",
        f"3. **Wypalanie traw maleje, pożary pól rosną.** Trend 2012–2025: łąki/nieużytki {N(t['trawy'], 1)} incydentu/rok, "
        f"uprawy/mozaika rolna {('+' if t['uprawy'] > 0 else '')}{N(t['uprawy'], 1)}/rok, las {N(t['las'], 1)}/rok. "
        "Kampanie przeciw wypalaniu traw działają; problem przesuwa się na ścierniska i resztki pożniwne.",
        f"4. **Pogoda działa jak mnożnik.** W marcu–wrześniu FWI ≥ 21,3 (klasa „wysoka” EFFIS) występuje w {P(f['fwi_base'])} dni, "
        f"ale w takie dni zaczyna się {P(f['fwi_high'].get('las', 0))} pożarów lasów i {P(f['fwi_high'].get('uprawy', 0))} pożarów upraw. "
        f"Torfowiska palą się przy niższym FWI (tylko {P(f['fwi_high'].get('torfowisko/mokradło', 0))} startów przy FWI ≥ 21,3), "
        "bo decyduje o nich wiosenna sucha trawa i stan wód, a nie upał.",
        f"5. **Efekt weekendu jest słaby.** Weekendy to {P(2/7, 1)} dni, a startuje w nich {P(f['weekend'].get('rolnicze', 0), 1)} "
        f"incydentów rolniczych i {P(f['weekend'].get('leśne/inne', 0), 1)} leśnych. Hipoteza „Polacy palą trawy w sobotę” "
        "potwierdza się tylko w niewielkim stopniu.",
        f"6. **Mało jest pożarów „w dziczy”.** {P(f['size'].near_build)} incydentów ma ≥ 200 budynków w promieniu 2 km; mediana "
        f"odległości do najbliższej remizy (PSP/OSP) to {N(f['size'].st_med, 1)} km (90. percentyl {N(f['size'].st_p90, 1)} km). "
        "W Polsce problemem jest raczej styk pożaru z zabudową (WUI) niż czas dojazdu.",
        f"7. **Typowy incydent widziany z orbity jest mały.** Mediana śladu to {N(f['size'].med)} ha; tylko {N(f['size'].n_big)} "
        f"z {N(f['size'].n)} incydentów ({P(f['size'].n_big / f['size'].n, 1)}) przekracza 200 ha i odpowiadają one za "
        f"{P(f['size'].big_share)} łącznej powierzchni śladu. Polska nie ma (jeszcze) reżimu megapożarów: ryzyko to wiele małych, "
        "powtarzalnych zdarzeń.",
    ]
    if model:
        mm = {m["model"]: m for m in model["metrics"]}
        lg = model["metrics"][0]
        fwi = mm.get("Sam FWI")
        lines.append(
            f"8. **Model ryzyka bije sam FWI.** Na latach {model['valid_years'][0]}–{model['valid_years'][1]} (niewidzianych w treningu) "
            f"ROC-AUC {N(lg['roc_auc'], 3)} vs {N(fwi['roc_auc'], 3)}. W 10% komórko-dni o najwyższym wyniku mieści się "
            f"{P(lg['capture_top10pct'])} pożarów (sam FWI: {P(fwi['capture_top10pct'])}). Najsilniejsze cechy to wilgotność powietrza, "
            "historia pożarów komórki w danym sezonie i FFMC: **pożary w Polsce wracają w te same miejsca**.")
    lines += ["", "![Sezonowość](fig/sezonowosc.png)", "",
              "_Źródła statyczne też mają letni szczyt, bo latem jest mniej chmur i satelita częściej widzi te same kominy. "
              "Nie mają jednak szczytu marcowo-kwietniowego, a pożary roślinności mają: to sygnatura wypalania traw._", "", "![Incydenty wg lat](fig/incydenty_lata.png)", ""]

    if not bb.empty:
        b = bb.iloc[0]
        lines += [
            "## Studium przypadku: Biebrza, kwiecień 2020",
            "",
            f"Platforma odtwarza pożar Biebrzańskiego Parku Narodowego jako **jeden incydent**: od {b.start_ts:%d.%m %H:%M} UTC do "
            f"{b.end_ts:%d.%m %H:%M} UTC, {N(b.n_hotspots)} wykryć, ślad {N(b.ha)} ha (oficjalnie spłonęło ok. 5,5 tys. ha), "
            f"Σ FRP {N(b.frp)} MW, klasa terenu: **{b.landcover}**. FWI w dniu startu: {N(b.fwi_at_start or 0, 1)}"
            + (f"; model przypisał komórce {N((b.risk_at_start or 0) * 100, 2)}% szans na pożar w tym dniu "
               f"(~{N((b.risk_at_start or 0) / 0.000172, 0)}× średnia)." if b.risk_at_start else ".")
            + f" Najbliższa remiza: {N(b.station_km, 1)} km.",
            "",
        ]

    lines += ["## Regiony", "", "| Województwo | incydenty 2012+ | na 100 km² | ślad [ha] |", "|---|---:|---:|---:|"]
    lines += [f"| {r.name} | {N(r.n)} | {N(r.per100, 2)} | {N(r.ha)} |" for r in reg.itertuples()]
    lines += ["", "**Nadleśnictwa z największą liczbą incydentów w lesie (2012+):** "
              + ", ".join(f"{r.name.replace('Nadl. ', '')} ({r.forest})" for r in nadl.itertuples()), ""]
    lines += ["### Miejsca powtarzalne (komórki ~36 km² z incydentami w największej liczbie lat 2012–2025)", "",
              "| Nadleśnictwo | Gmina | lat z pożarem | incydenty | ślad [ha] | dominujący teren |", "|---|---|---:|---:|---:|---|"]
    lines += [f"| {r.nadl} | {r.gmina} | {r.yrs} | {r.n} | {N(r.ha)} | {r.lc} |" for r in hot.itertuples()]
    lines += ["", "Komórki z klasą „zabudowa” i pożarami co roku to kandydaci do ręcznej weryfikacji (np. niezamaskowane "
              "zakłady, składowiska, poligony), czyli naturalne zadanie dla analityka w pętli.", ""]

    if model:
        lines += ["## Model ryzyka", "", "![Model](fig/model.png)", "",
                  "| Model | ROC-AUC | PR-AUC | pożary w top 5% | w top 10% |", "|---|---:|---:|---:|---:|"]
        lines += [f"| {m['model']} | {N(m['roc_auc'], 3)} | {N(m['pr_auc'], 4)} | {P(m['capture_top5pct'], 1)} | {P(m['capture_top10pct'], 1)} |"
                  for m in model["metrics"]]
        lines += ["",
                  f"Etykieta: ≥ 1 wykrycie roślinne VIIRS-SNPP w komórce H3 (~36 km²) danego dnia. Trening {model['train_years'][0]}–"
                  f"{model['train_years'][1]}, walidacja {model['valid_years'][0]}–{model['valid_years'][1]}. "
                  f"Kalibracja: średnia prognoza na walidacji {N(model.get('mean_predicted_valid', 0) * 1e4, 2)} vs obserwowana częstość "
                  f"{N(model.get('observed_rate_valid', 0) * 1e4, 2)} na 10 tys. komórko-dni. Model zawyża poziom, bo lata walidacyjne "
                  "były spokojniejsze niż średnia treningowa; ranking (który komórki są groźniejsze) jest stabilny.", ""]

    lines += [
        "## Ograniczenia",
        "",
        "* Satelity widzą pożary od ok. 0,1–1 ha w pogodny dzień; większości z kilku tysięcy rocznych pożarów lasów "
        "notowanych przez PSP (zwykle < 1 ha) nie widać z orbity. Ślad incydentu to suma pikseli wykryć, a nie zmierzone pogorzelisko.",
        "* Archiwum FIRMS za 2026 r. nie jest jeszcze opublikowane; bieżący rok zasila tylko strumień NRT (ostatnie 7 dni). "
        "Lukę uzupełnia klucz `FIRMS_MAP_KEY`.",
        "* Pogoda pochodzi z ~57 stacji synoptycznych IMGW (komórka → najbliższa stacja). Archiwum terminowe IMGW kończy się "
        "na ostatnim opublikowanym miesiącu; dalej działa prognoza met.no.",
        "* „Las” w WorldCover to każde zadrzewienie (także poza lasami), dlatego udziały są wyższe niż oficjalna lesistość.",
        "* Scenariusz rozprzestrzeniania (elipsa FBP) ma charakter poglądowy, nie operacyjny.",
    ]
    out = OUT / "raport_polska.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


if __name__ == "__main__":
    print(build())
