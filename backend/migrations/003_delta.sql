-- Delta: wielozagrożeniowość, siły i środki, rekomendacje (te same DDL wykonują moduły przy pierwszym uruchomieniu)
-- ingest/hazards.py
CREATE TABLE IF NOT EXISTS hydro_station (
  id text PRIMARY KEY, name text, river text, woj text, warn_cm real, alarm_cm real, geom geometry(Point, 4326));
CREATE INDEX IF NOT EXISTS hydro_station_geom ON hydro_station USING gist (geom);
CREATE TABLE IF NOT EXISTS hydro_obs (
  station_id text, ts timestamptz, level_cm real, flow real, ice int, PRIMARY KEY (station_id, ts));
CREATE TABLE IF NOT EXISTS hazard_warning (
  id text PRIMARY KEY, source text, event text, level int, probability int, valid_from timestamptz,
  valid_to timestamptz, text text, areas text[], fetched_at timestamptz DEFAULT now());
CREATE TABLE IF NOT EXISTS hazard_forecast (
  node_id text, date date, gust_max real, precip real, snow real, tmax real, tmin real, wcode int, precip_prob int,
  issued_at timestamptz, PRIMARY KEY (node_id, date));
-- ingest/osm_ops.py
CREATE TABLE IF NOT EXISTS ops_point (
  id bigint PRIMARY KEY, kind text NOT NULL, subkind text, name text, geom geometry(Point, 4326));
CREATE INDEX IF NOT EXISTS ops_point_geom ON ops_point USING gist (geom);
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS hydrants int;
-- delta/coverage.py
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS t_psp real;
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS t_osp real;
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS n_psp_20 int;
CREATE TABLE IF NOT EXISTS station_reach (station_id bigint, h3 text, minutes real, PRIMARY KEY (station_id, h3));
CREATE INDEX IF NOT EXISTS station_reach_h3 ON station_reach (h3);
-- delta/resources.py
CREATE TABLE IF NOT EXISTS ops_unit (
  id text PRIMARY KEY, station_id bigint, name text, kind text, ksrg boolean, staff_ready int,
  status text DEFAULT 'gotowa', status_note text, sample boolean DEFAULT false, updated_at timestamptz DEFAULT now(),
  geom geometry(Point, 4326));
CREATE INDEX IF NOT EXISTS ops_unit_geom ON ops_unit USING gist (geom);
CREATE TABLE IF NOT EXISTS ops_equipment (
  unit_id text REFERENCES ops_unit(id) ON DELETE CASCADE, type text, count int, sample boolean DEFAULT false,
  PRIMARY KEY (unit_id, type));
-- delta/engine.py
CREATE TABLE IF NOT EXISTS hazard_cell (h3 text, date date, hazard text, level smallint, score real, reasons text[],
  scenario text NOT NULL DEFAULT '', PRIMARY KEY (h3, date, hazard, scenario));
CREATE TABLE IF NOT EXISTS delta_reco (id text PRIMARY KEY, issued date, created_at timestamptz DEFAULT now(),
  rank int, priority real, kind text, hazard text, level smallint, area_id text, payload jsonb,
  scenario text NOT NULL DEFAULT '');
-- aktualizacja instalacji sprzed scenariuszy ćwiczebnych
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'hazard_cell' AND column_name = 'scenario') THEN
    ALTER TABLE hazard_cell ADD COLUMN scenario text NOT NULL DEFAULT '';
    ALTER TABLE hazard_cell DROP CONSTRAINT IF EXISTS hazard_cell_pkey;
    ALTER TABLE hazard_cell ADD PRIMARY KEY (h3, date, hazard, scenario);
    DROP INDEX IF EXISTS hazard_cell_date;
  END IF;
  ALTER TABLE delta_reco ADD COLUMN IF NOT EXISTS scenario text NOT NULL DEFAULT '';
END $$;
CREATE INDEX IF NOT EXISTS hazard_cell_date ON hazard_cell (date, scenario);
