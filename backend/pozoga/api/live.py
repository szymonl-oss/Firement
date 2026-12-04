"""API dziennika akcji na żywo: zgłoszenia, meldunki, dysponowanie, najbliższe jednostki.
Zmiany rozchodzą się strumieniem zespołu (`/api/team/stream`). Zapis tylko przy kontach (POZOGA_AUTH=1)."""
from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from .. import auth, forces_live, live, tactical
from . import area as area_api
from .auth import require_area
from .ops import _guard_write

router = APIRouter(prefix="/api/live")
HOOKS: list = []          # wywołania po nowym meldunku (asystent AI: odczyt meldunku → propozycja), fn(iid, log_id)


def _write(perm: str = "live") -> dict:
    u = _guard_write(perm)
    if u is None:
        raise HTTPException(403, "Dziennik akcji wymaga kont (POZOGA_AUTH=1)")
    return u


def _inc(iid: int, u: dict | None = None, write: bool = False) -> dict:
    try:
        inc = live.get(iid)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    cur = u if u is not None else auth.current()
    if cur is not None and not auth.in_area(cur["area_id"], inc["area_id"], area_api.ancestors):
        raise HTTPException(403, "Zdarzenie spoza obszaru Twojego konta" + (" — tylko odczyt" if write else ""))
    return inc


def _err(e: Exception):
    if isinstance(e, LookupError):
        raise HTTPException(404, str(e)) from e
    raise HTTPException(400, str(e)) from e


@router.get("/meta")
def meta():
    return {"kinds": live.KINDS, "status": live.STATUS, "stages": list(live.DISPATCH), "priority": live.PRIORITY,
            "log_kinds": live.LOG_KINDS}


@router.get("/incidents")
def incidents(mode: str | None = None, closed: bool = False):
    return live.list_open(auth.current(), area_api.ancestors, mode, include_closed=closed)


class IncidentIn(BaseModel):
    kind: str
    lat: float
    lon: float
    title: str | None = Field(None, max_length=200)
    address: str | None = Field(None, max_length=300)
    note: str | None = Field(None, max_length=4000)
    priority: int = Field(2, ge=1, le=3)
    mode: str = "real"


@router.post("/incidents")
def create(body: IncidentIn, bg: BackgroundTasks):
    u = _write()
    try:
        loc = live.locate(body.lat, body.lon)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    require_area(u, loc["area_id"])
    try:
        inc = live.create(u, body.kind, body.lat, body.lon, body.title, body.address, body.note, body.priority, body.mode)
    except (ValueError, LookupError) as e:
        _err(e)
    for h in HOOKS:
        bg.add_task(h, inc["id"], inc["log"][0]["id"] if inc["log"] else None)
    return inc


@router.get("/incidents/{iid}")
def detail(iid: int):
    _inc(iid)
    return live.detail(iid)


class LogIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    kind: str = "meldunek"


@router.post("/incidents/{iid}/log")
def add_log(iid: int, body: LogIn, bg: BackgroundTasks):
    u = _write()
    _inc(iid, u, write=True)
    if body.kind not in ("meldunek", "uwaga"):
        raise HTTPException(400, "Ręcznie: meldunek albo uwaga")
    try:
        r = live.add_log(iid, u, body.text, body.kind)
    except (ValueError, LookupError) as e:
        _err(e)
    auth.audit("incident_log", "incident", str(iid), {"kind": body.kind, "text": body.text[:500]},
               live.get(iid)["area_id"], user=u)
    for h in HOOKS:
        bg.add_task(h, iid, r["id"])
    return live.detail(iid)


class EwidIn(BaseModel):
    category: str | None = None
    subtype: str | None = Field(None, max_length=4)
    mz_types: list[str] | None = None
    af_type: str | None = None
    flags: list[str] | None = None
    params: dict | None = None


@router.post("/incidents/{iid}/ewid")
def ewid(iid: int, body: EwidIn):
    """Ewidencja PSP: rodzaj P/MZ/AF, podrodzaj, rodzaje MZ, flagi, parametry wielkości (powierzchnia, prądy, ofiary…)."""
    u = _write()
    _inc(iid, u, write=True)
    try:
        return live.set_psp(iid, u, body.category, body.subtype, body.mz_types, body.af_type, body.flags, body.params)
    except (ValueError, LookupError) as e:
        _err(e)


@router.post("/incidents/{iid}/requirements/propose")
def requirements_propose(iid: int):
    """Dobór sił wg ramowych wytycznych → propozycja do akceptacji (najbliższe wolne zastępy domykające braki)."""
    from .. import dispatch_rules
    u = _write()
    _inc(iid, u, write=True)
    p = dispatch_rules.propose(iid, source="dyżurny")
    if p is None:
        d = live.detail(iid)
        w = d.get("wym") or {}
        raise HTTPException(409, "Wymagania spełnione — nic do dobrania" if w.get("ok") else
                            (w.get("why") if not w.get("row") else "Brak wolnych jednostek, które domknęłyby braki (albo propozycja już czeka)"))
    return p


class CasualtyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")       # bez danych osobowych: nieznane pola (np. nazwisko) → 422
    color: str | None = None
    person: str | None = None
    child: bool | None = None
    age: int | None = None
    sex: str | None = None
    mdr: bool | None = None
    mdr_ff: bool | None = None
    evacuated: bool | None = None
    outcome: str | None = None
    note: str | None = Field(None, max_length=300)
    start: dict | None = None          # odpowiedzi kreatora START → kolor


def _cas_body(body: CasualtyIn) -> dict:
    from .. import casualties
    b = body.model_dump(exclude_unset=True)
    st = b.pop("start", None)
    if st:
        b["color"] = casualties.start(**st)["color"]
    return b


@router.post("/incidents/{iid}/casualties")
def casualty_add(iid: int, body: CasualtyIn):
    """Poszkodowany (P1, P2… — bez danych osobowych): kolor START, MDR, ewakuacja, przekazanie ZRM."""
    from .. import casualties
    u = _write()
    _inc(iid, u, write=True)
    try:
        casualties.add(iid, u, _cas_body(body))
    except (ValueError, LookupError, TypeError) as e:
        _err(e if not isinstance(e, TypeError) else ValueError(str(e)))
    return live.detail(iid)


@router.post("/incidents/{iid}/casualties/{cid}")
def casualty_update(iid: int, cid: int, body: CasualtyIn):
    from .. import casualties
    u = _write()
    _inc(iid, u, write=True)
    try:
        casualties.update(iid, cid, u, _cas_body(body))
    except (ValueError, LookupError, TypeError) as e:
        _err(e if not isinstance(e, TypeError) else ValueError(str(e)))
    return live.detail(iid)


@router.get("/incidents/{iid}/report")
def report(iid: int):
    """Informacja ze zdarzenia: pola wg Zasad ewidencjonowania SWD PSP, pochodzenie, walidacja, stan."""
    from .. import ewidencja
    _inc(iid)
    return ewidencja.get(iid)


class ReportIn(BaseModel):
    fields: dict


@router.post("/incidents/{iid}/report")
def report_save(iid: int, body: ReportIn):
    from .. import ewidencja
    u = _write()
    _inc(iid, u, write=True)
    try:
        return ewidencja.save(iid, u, body.fields)
    except (ValueError, LookupError) as e:
        _err(e)


@router.post("/incidents/{iid}/report/approve")
def report_approve(iid: int):
    from .. import ewidencja
    u = _write()
    _inc(iid, u, write=True)
    try:
        return ewidencja.approve(iid, u)
    except (ValueError, LookupError) as e:
        _err(e)


@router.get("/incidents/{iid}/report.csv")
def report_csv(iid: int):
    import csv
    import io
    from .. import ewidencja
    _inc(iid)
    r = ewidencja.get(iid)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=["pkt", "pole", "wartosc", "pochodzenie"], delimiter=";")
    w.writeheader()
    w.writerows(ewidencja.export_rows(r))
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="izz-{iid}.csv"'})


class StatusIn(BaseModel):
    status: str
    note: str | None = Field(None, max_length=500)


@router.post("/incidents/{iid}/status")
def status(iid: int, body: StatusIn):
    u = _write()
    _inc(iid, u, write=True)
    try:
        return live.set_status(iid, body.status, u, body.note)
    except (ValueError, LookupError) as e:
        _err(e)


class DispatchIn(BaseModel):
    unit_id: str
    note: str | None = Field(None, max_length=500)


@router.post("/incidents/{iid}/dispatch")
def dispatch(iid: int, body: DispatchIn):
    u = _write()
    _inc(iid, u, write=True)
    try:
        return live.dispatch(iid, body.unit_id, u, body.note)
    except (ValueError, LookupError) as e:
        _err(e)


class StageIn(BaseModel):
    stage: str


@router.post("/incidents/{iid}/units/{unit_id}")
def stage(iid: int, unit_id: str, body: StageIn):
    u = _write()
    _inc(iid, u, write=True)
    try:
        return live.dispatch_status(iid, unit_id, body.stage, u)
    except (ValueError, LookupError) as e:
        _err(e)


@router.get("/incidents/{iid}/nearest")
def nearest_for(iid: int, equipment: str | None = None, kind: str | None = None, limit: int = 8):
    inc = _inc(iid)
    return live.nearest_units(inc["lat"], inc["lon"], min(limit, 30), kind=kind, equipment=equipment, mode=inc["mode"])


@router.get("/nearest")
def nearest(lat: float, lon: float, equipment: str | None = None, kind: str | None = None, limit: int = 8,
            mode: str = "real"):
    return live.nearest_units(lat, lon, min(limit, 30), kind=kind, equipment=equipment, mode=mode)


@router.get("/locate")
def locate(lat: float, lon: float):
    return live.locate(lat, lon)


# ------------------------------------------------------------------ mapa taktyczna
@router.get("/incidents/{iid}/tactical")
def tactical_get(iid: int):
    _inc(iid)
    try:
        return tactical.tactical(iid)
    except (ValueError, LookupError) as e:
        _err(e)


class FeatureIn(BaseModel):
    kind: str
    geom: dict
    label: str | None = Field(None, max_length=80)


@router.post("/incidents/{iid}/features")
def feature_add(iid: int, body: FeatureIn):
    u = _write()
    _inc(iid, u, write=True)
    try:
        tactical.add_feature(iid, u, body.kind, body.geom, body.label)
        return tactical.tactical(iid)
    except (ValueError, LookupError) as e:
        _err(e)


@router.delete("/incidents/{iid}/features/{fid}")
def feature_remove(iid: int, fid: int):
    u = _write()
    _inc(iid, u, write=True)
    try:
        tactical.remove_feature(iid, fid, u)
        return tactical.tactical(iid)
    except (ValueError, LookupError) as e:
        _err(e)


class ConditionsIn(BaseModel):
    wind_kmh: float | None = None
    wind_from: float | None = None
    isi: float | None = None
    landcover: str | None = None
    note: str | None = Field(None, max_length=120)


@router.post("/incidents/{iid}/conditions")
def conditions_set(iid: int, body: ConditionsIn):
    """Warunki z miejsca akcji (nadpisują prognozę); wszystkie puste = powrót do prognozy."""
    u = _write()
    _inc(iid, u, write=True)
    try:
        tactical.set_conditions(iid, u, body.wind_kmh, body.wind_from, body.isi, body.landcover, body.note)
        return tactical.tactical(iid)
    except (ValueError, LookupError) as e:
        _err(e)


class HazmatIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    un: str | None = Field(None, max_length=4)
    kemler: str | None = Field(None, max_length=5)
    adr_class: str | None = Field(None, max_length=4)
    name: str | None = Field(None, max_length=120)
    zone_m: float | None = None
    evac_m: float | None = None
    sector_deg: float | None = None
    note: str | None = Field(None, max_length=160)


@router.post("/incidents/{iid}/hazmat")
def hazmat_set(iid: int, body: HazmatIn):
    """Substancja niebezpieczna (UN, Kemler, klasa ADR) i strefy od KDR; wszystkie puste = usunięcie."""
    from .. import hazmat
    u = _write()
    _inc(iid, u, write=True)
    try:
        hazmat.set_hazmat(iid, u, body.un, body.kemler, body.adr_class, body.name, body.zone_m, body.evac_m, body.sector_deg,
                          body.note)
        return tactical.tactical(iid)
    except (ValueError, LookupError) as e:
        _err(e)


@router.get("/hazmat/meta")
def hazmat_meta():
    from .. import hazmat
    return {"un": {k: {"name": v[0], "kemler": v[1], "adr_class": v[2], "source": v[3]} for k, v in hazmat.UN_COMMON.items()},
            "adr_classes": hazmat.ADR_CLASSES, "limits": hazmat.LIMITS, "note": hazmat.NOTE}


class SearchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    radius_m: float
    mode: str = "pierscienie"
    rings: int = 3
    cell_m: float | None = None
    replace: bool = False


@router.post("/incidents/{iid}/search")
def search_generate(iid: int, body: SearchIn):
    """Sektory poszukiwań wokół LKP (albo miejsca zdarzenia): pierścienie albo siatka."""
    from .. import search
    u = _write()
    _inc(iid, u, write=True)
    try:
        search.generate(iid, u, body.radius_m, body.mode, body.rings, body.cell_m, body.replace)
        return tactical.tactical(iid)
    except (ValueError, LookupError) as e:
        _err(e)


class SectorIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str | None = None
    team: str | None = Field(None, max_length=60)
    pct: float | None = None


@router.post("/incidents/{iid}/sectors/{fid}")
def sector_update(iid: int, fid: int, body: SectorIn):
    from .. import search
    u = _write()
    _inc(iid, u, write=True)
    try:
        search.update(iid, fid, u, body.status, body.team, body.pct)
        return tactical.tactical(iid)
    except (ValueError, LookupError) as e:
        _err(e)


class ActionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(max_length=4)
    on: bool = True


@router.post("/incidents/{iid}/actions")
def action_toggle(iid: int, body: ActionIn):
    """Lista działań (pkt 16): odhaczenie → wpis w osi czasu i pkt 16 IzZ."""
    from .. import actions
    u = _write()
    _inc(iid, u, write=True)
    try:
        actions.toggle(iid, u, body.code, body.on)
    except (ValueError, LookupError) as e:
        _err(e)
    return live.detail(iid)


# ------------------------------------------------------------------ siły w akcji
@router.get("/forces")
def forces_board(mode: str = "real"):
    return forces_live.board(auth.current(), area_api.ancestors, mode)


@router.get("/coverage")
def forces_coverage(mode: str = "real", area_id: str | None = None):
    """Pokrycie komend z zajętymi zastępami: komórki (przed akcją / teraz / luka) i ludność w zasięgu."""
    return forces_live.coverage_for(auth.current(), area_api.ancestors, mode, area_id)


class MoveIn(BaseModel):
    unit_id: str = Field(..., max_length=60)
    to_lat: float
    to_lon: float
    to_name: str | None = Field(None, max_length=120)
    mode: str = "real"
    note: str | None = Field(None, max_length=300)


@router.post("/moves")
def move(body: MoveIn):
    u = _write()
    try:
        loc = live.locate(body.to_lat, body.to_lon)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    require_area(u, loc["area_id"])
    try:
        return forces_live.move(body.unit_id, body.to_lat, body.to_lon, u, to_name=body.to_name, kppsp_id=loc["kppsp_id"],
                                mode=body.mode, note=body.note)
    except (ValueError, LookupError) as e:
        _err(e)


@router.post("/moves/{mid}/end")
def move_end(mid: int):
    u = _write()
    m = next((x for x in forces_live.moves(None) if x["id"] == mid), None)
    if m is None:
        raise HTTPException(404, f"Nie ma aktywnego przesunięcia #{mid}")
    if m["kppsp_id"]:
        require_area(u, m["kppsp_id"])
    try:
        return forces_live.end_move(mid, u)
    except (ValueError, LookupError) as e:
        _err(e)
