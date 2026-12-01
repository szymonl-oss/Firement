-- Pożoga — schemat bazy (PostGIS)
CREATE EXTENSION IF NOT EXISTS postgis;

-- ============ Warstwa referencyjna ============
-- Jednostki administracyjne i obszary służb (PRG / GUGiK)
CREATE TABLE IF NOT EXISTS admin_unit (
    id         text PRIMARY KEY,           -- np. 'woj:14', 'pow:1465', 'gmi:1465011', 'nadl:...', 'kppsp:...'
    level      text NOT NULL,              -- woj | pow | gmi | rdlp | nadl | kwpsp | kppsp
    code       text,                       -- TERYT lub kod źródłowy
    name       text NOT NULL,
    geom       geometry(MultiPolygon, 4326) NOT NULL
);
CREATE INDEX IF NOT EXISTS admin_unit_geom_idx ON admin_unit USING gist (geom);
CREATE INDEX IF NOT EXISTS admin_unit_level_idx ON admin_unit (level);

-- Siatka analityczna H3 (rozdzielczość 6, ~36 km²)
CREATE TABLE IF NOT EXISTS grid_cell (
    h3              text PRIMARY KEY,
    geom            geometry(Polygon, 4326) NOT NULL,
    centroid        geometry(Point, 4326) NOT NULL,
    woj_id          text,
    pow_id          text,
    gmi_id          text,
    nadl_id         text,
    kppsp_id        text,
    weather_point   int,
    -- pokrycie terenu (udziały 0..1)
    lc_forest       real,
    lc_grass        real,       -- łąki, pastwiska, nieużytki, krzewy
    lc_crop         real,
    lc_wetland      real,       -- mokradła, torfowiska
    lc_urban        real,
    lc_water        real,
    -- ekspozycja / infrastruktura
    buildings       int,
    buildings_wui   int,        -- budynki na styku las–zabudowa
    road_km         real,
    rail_km         real,
    station_km      real,       -- odległość do najbliższej remizy
    -- historia
    hist_fire_days  int,        -- liczba dni z wykryciem roślinnym (okres treningowy)
    hist_incidents  int
);
CREATE INDEX IF NOT EXISTS grid_cell_geom_idx ON grid_cell USING gist (geom);

-- Remizy PSP / OSP (OpenStreetMap)
CREATE TABLE IF NOT EXISTS fire_station (
    id      bigint PRIMARY KEY,           -- OSM id
    name    text,
    kind    text,                         -- PSP | OSP | inna
    geom    geometry(Point, 4326) NOT NULL
);
CREATE INDEX IF NOT EXISTS fire_station_geom_idx ON fire_station USING gist (geom);

-- ============ Pożary ============
CREATE TABLE IF NOT EXISTS hotspot (
    id          bigserial PRIMARY KEY,
    source      text NOT NULL,            -- VIIRS_SNPP | VIIRS_NOAA20 | VIIRS_NOAA21 | MODIS
    acq_ts      timestamptz NOT NULL,
    acq_date    date NOT NULL,
    lat         double precision NOT NULL,
    lon         double precision NOT NULL,
    frp         real,
    confidence  text,
    daynight    char(1),
    firms_type  smallint,                 -- 0 roślinność, 1 wulkan, 2 źródło statyczne, 3 offshore; NULL = NRT
    h3_r6       text NOT NULL,
    h3_r8       text NOT NULL,
    is_static   boolean NOT NULL DEFAULT false,
    incident_id bigint,
    geom        geometry(Point, 4326) NOT NULL,
    UNIQUE (source, acq_ts, lat, lon)
);
CREATE INDEX IF NOT EXISTS hotspot_date_idx ON hotspot (acq_date);
CREATE INDEX IF NOT EXISTS hotspot_geom_idx ON hotspot USING gist (geom);
CREATE INDEX IF NOT EXISTS hotspot_r6_idx ON hotspot (h3_r6, acq_date);
CREATE INDEX IF NOT EXISTS hotspot_r8_idx ON hotspot (h3_r8);
CREATE INDEX IF NOT EXISTS hotspot_incident_idx ON hotspot (incident_id);

-- Maska źródeł statycznych (przemysł, energetyka) wyliczona z historii
CREATE TABLE IF NOT EXISTS static_source (
    h3_r8       text PRIMARY KEY,
    years       int,
    months      int,
    detections  int,
    reason      text,
    geom        geometry(Polygon, 4326)
);

CREATE TABLE IF NOT EXISTS incident (
    id                  bigserial PRIMARY KEY,
    start_ts            timestamptz NOT NULL,
    end_ts              timestamptz NOT NULL,
    n_hotspots          int NOT NULL,
    n_days              int NOT NULL,
    sum_frp             real,
    max_frp             real,
    area_ha             real,             -- szacunek z obrysu/liczby pikseli
    landcover           text,             -- las | trawy | uprawy | torfowisko | mieszane | zabudowa
    lc_forest           real,
    lc_grass            real,
    lc_crop             real,
    lc_wetland          real,
    severity            text,             -- niski | średni | wysoki | bardzo wysoki
    centroid            geometry(Point, 4326) NOT NULL,
    hull                geometry(Geometry, 4326),
    h3_r6               text,
    woj_id              text,
    gmi_id              text,
    nadl_id             text,
    kppsp_id            text,
    station_id          bigint,
    station_km          real,
    buildings_2km       int,
    fwi_at_start        real,
    risk_at_start       real,
    is_active           boolean NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS incident_start_idx ON incident (start_ts);
CREATE INDEX IF NOT EXISTS incident_centroid_idx ON incident USING gist (centroid);

-- ============ Pogoda i zagrożenie ============
CREATE TABLE IF NOT EXISTS weather_point (
    id      int PRIMARY KEY,
    lat     double precision NOT NULL,
    lon     double precision NOT NULL,
    geom    geometry(Point, 4326) NOT NULL
);

CREATE TABLE IF NOT EXISTS weather_daily (
    point_id    int NOT NULL REFERENCES weather_point(id),
    date        date NOT NULL,
    t_noon      real,
    rh_noon     real,
    wind_noon   real,     -- km/h
    wdir_noon   real,
    precip      real,     -- mm/24h
    ffmc        real,
    dmc         real,
    dc          real,
    isi         real,
    bui         real,
    fwi         real,
    dry_days    int,      -- dni od opadu >= 1 mm
    is_forecast boolean NOT NULL DEFAULT false,
    PRIMARY KEY (point_id, date)
);
CREATE INDEX IF NOT EXISTS weather_daily_date_idx ON weather_daily (date);

-- Stacje synoptyczne IMGW (walidacja)
CREATE TABLE IF NOT EXISTS imgw_station (
    id      text PRIMARY KEY,
    name    text NOT NULL,
    geom    geometry(Point, 4326)
);
CREATE TABLE IF NOT EXISTS imgw_obs (
    station_id  text NOT NULL,
    ts          timestamptz NOT NULL,
    temp        real,
    wind        real,     -- m/s
    wdir        real,
    rh          real,
    precip      real,
    pressure    real,
    PRIMARY KEY (station_id, ts)
);

-- Stopnie zagrożenia pożarowego lasów (IBL, publikowane w serwisie traxelektronik)
CREATE TABLE IF NOT EXISTS forest_danger (
    date        date NOT NULL,
    zone_id     text NOT NULL,
    zone_name   text,
    hour        int NOT NULL DEFAULT 13,
    degree      int,      -- 0..3
    PRIMARY KEY (date, zone_id, hour)
);

-- Prognoza ryzyka z modelu
CREATE TABLE IF NOT EXISTS risk_daily (
    h3          text NOT NULL,
    date        date NOT NULL,
    p_fire      real NOT NULL,     -- prawdopodobieństwo wykrycia pożaru roślinnego w komórce
    risk_class  smallint NOT NULL, -- 0..4
    fwi         real,
    exposure    real,              -- ryzyko × zabudowa WUI (znormalizowane)
    PRIMARY KEY (h3, date)
);
CREATE INDEX IF NOT EXISTS risk_daily_date_idx ON risk_daily (date);

-- ============ Ontologia: powiązania między obiektami ============
CREATE TABLE IF NOT EXISTS links (
    src_type    text NOT NULL,
    src_id      text NOT NULL,
    rel         text NOT NULL,
    dst_type    text NOT NULL,
    dst_id      text NOT NULL,
    props       jsonb,
    PRIMARY KEY (src_type, src_id, rel, dst_type, dst_id)
);
CREATE INDEX IF NOT EXISTS links_dst_idx ON links (dst_type, dst_id);

-- Dziennik uruchomień pipeline'ów
CREATE TABLE IF NOT EXISTS ingest_log (
    id          bigserial PRIMARY KEY,
    job         text NOT NULL,
    started_at  timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    rows        int,
    status      text,
    message     text
);

-- Pokrycie terenu w otoczeniu hotspotu (okno ~700 m z WorldCover)
ALTER TABLE hotspot ADD COLUMN IF NOT EXISTS lc_forest real;
ALTER TABLE hotspot ADD COLUMN IF NOT EXISTS lc_grass real;
ALTER TABLE hotspot ADD COLUMN IF NOT EXISTS lc_crop real;
ALTER TABLE hotspot ADD COLUMN IF NOT EXISTS lc_wetland real;
ALTER TABLE hotspot ADD COLUMN IF NOT EXISTS lc_urban real;

-- Zabudowa (OSM) zagregowana do komórek H3 r9 (~0,1 km²)
CREATE TABLE IF NOT EXISTS building_cell (
    h3          text PRIMARY KEY,
    h3_r6       text,
    n           int,
    forest_frac real,
    is_wui      boolean,
    geom        geometry(Point, 4326)
);
CREATE INDEX IF NOT EXISTS building_cell_geom_idx ON building_cell USING gist (geom);
CREATE INDEX IF NOT EXISTS building_cell_r6_idx ON building_cell (h3_r6);
