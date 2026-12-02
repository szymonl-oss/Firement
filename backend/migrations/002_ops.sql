-- Warstwa operacyjna: uwagi analityka, subskrypcje alertów, statystyki oficjalne, spalone obszary,
-- dane uzupełniające do modelu. Idempotentne (można uruchamiać wielokrotnie).

-- ============ Uwagi analityka (analityk w pętli) ============
-- Uwagi wiążemy z wykryciami (hotspot.id), bo incydenty bieżącego roku są przebudowywane.
CREATE TABLE IF NOT EXISTS feedback (
    id           bigserial PRIMARY KEY,
    object_type  text NOT NULL,            -- incident | grid_cell
    object_id    text NOT NULL,            -- id w chwili zgłoszenia (informacyjnie)
    label        text NOT NULL CHECK (label IN ('industrial','not_fire','confirmed_fire','landcover')),
    landcover    text,                     -- poprawiona klasa terenu (dla label = landcover)
    comment      text,
    author       text,
    hotspot_ids  bigint[] NOT NULL DEFAULT '{}',
    h3_r8        text[] NOT NULL DEFAULT '{}',
    created_at   timestamptz NOT NULL DEFAULT now(),
    revoked_at   timestamptz
);
ALTER TABLE hotspot  ADD COLUMN IF NOT EXISTS excluded boolean NOT NULL DEFAULT false;
ALTER TABLE incident ADD COLUMN IF NOT EXISTS analyst_label text;
ALTER TABLE incident ADD COLUMN IF NOT EXISTS landcover_model text;   -- klasa z WorldCover przed korektą
ALTER TABLE static_source ADD COLUMN IF NOT EXISTS source text NOT NULL DEFAULT 'auto';

-- ============ Subskrypcje alertów ============
CREATE TABLE IF NOT EXISTS subscription (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name          text,
    area_id       text NOT NULL,            -- admin_unit.id (woj/pow/gmi/nadl/kppsp/rdlp)
    min_severity  text NOT NULL DEFAULT 'średni',
    near_buildings boolean NOT NULL DEFAULT false,  -- tylko incydenty z ≥ 200 budynkami w 2 km
    channel       text NOT NULL CHECK (channel IN ('webhook','email')),
    target        text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    active        boolean NOT NULL DEFAULT true
);
CREATE TABLE IF NOT EXISTS alert_sent (
    subscription_id uuid NOT NULL REFERENCES subscription(id) ON DELETE CASCADE,
    incident_key    text NOT NULL,          -- stabilny klucz incydentu: najwcześniejsze wykrycie
    incident_id     bigint,
    sent_at         timestamptz NOT NULL DEFAULT now(),
    status          text NOT NULL,
    detail          text,
    PRIMARY KEY (subscription_id, incident_key)
);

-- ============ Oficjalne statystyki (GUS BDL) ============
CREATE TABLE IF NOT EXISTS official_fire_stats (
    woj_id text NOT NULL, year int NOT NULL, category text NOT NULL,
    count int, area_ha double precision, source text DEFAULT 'GUS BDL',
    PRIMARY KEY (woj_id, year, category)
);

-- ============ Spalone obszary z Sentinel-2 (dNBR) ============
CREATE TABLE IF NOT EXISTS burned_area (
    incident_id   bigint PRIMARY KEY,
    pre_scene     text, pre_date date, post_scene text, post_date date,
    burned_ha     real,                     -- dNBR ≥ 0,27 (umiarkowana i wyższa ciężkość) + ≥ 0,10 (niska)
    burned_ha_low real,
    dnbr_mean     real,
    severity_share jsonb,                   -- udziały klas ciężkości USGS
    valid_share   real,                     -- odsetek pikseli bez chmur w obu scenach
    geom          geometry(MultiPolygon, 4326),
    computed_at   timestamptz NOT NULL DEFAULT now(),
    status        text NOT NULL DEFAULT 'ok'
);

-- ============ Dane uzupełniające do modelu ============
CREATE TABLE IF NOT EXISTS power_node (id text PRIMARY KEY, lat double precision, lon double precision);
CREATE TABLE IF NOT EXISTS power_daily (
    node_id text NOT NULL, date date NOT NULL,
    t2m real, t2m_max real, rh2m real, ws2m real, prec real, gwettop real, gwetroot real,
    PRIMARY KEY (node_id, date)
);
CREATE TABLE IF NOT EXISTS ndvi_cell (h3 text NOT NULL, date date NOT NULL, ndvi real, n int, PRIMARY KEY (h3, date));
CREATE TABLE IF NOT EXISTS forest_stand_sample (
    h3 text NOT NULL, k int NOT NULL, lat double precision, lon double precision,
    hit boolean, species text, age int, site_type text, area_type text, prot text, owner text,
    PRIMARY KEY (h3, k)
);
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS power_node text;
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS bdl_pine real;
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS bdl_conif real;
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS bdl_young real;
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS bdl_dry_site real;
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS bdl_age real;
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS bdl_n int;
ALTER TABLE risk_daily ADD COLUMN IF NOT EXISTS lead_days int;

-- archiwalne prognozy pogody (Open-Meteo Previous Runs) do oceny prognozy ryzyka na 1–7 dni
CREATE TABLE IF NOT EXISTS forecast_archive (
  point_id int, date date, lead smallint, t_noon real, rh_noon real, wind_noon real, precip real,
  PRIMARY KEY (point_id, date, lead));
