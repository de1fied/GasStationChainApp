CREATE TABLE calendar_versions (
    id TEXT PRIMARY KEY,
    region TEXT NOT NULL,
    sources TEXT NOT NULL
);
CREATE TABLE calendar_days (
    version_id TEXT NOT NULL REFERENCES calendar_versions(id),
    day DATE NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('holiday', 'transferred_off', 'working_weekend', 'weekend', 'workday')),
    holiday TEXT,
    PRIMARY KEY (version_id, day)
);
ALTER TABLE releases ADD COLUMN calendar_version TEXT REFERENCES calendar_versions(id);
CREATE TABLE sales_categories (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('fuel', 'shop'))
);
CREATE TABLE sales_daily (
    station_id INTEGER NOT NULL REFERENCES stations(id),
    day DATE NOT NULL,
    category_id TEXT NOT NULL REFERENCES sales_categories(id),
    litres DOUBLE PRECISION CHECK (litres >= 0),
    revenue DOUBLE PRECISION NOT NULL CHECK (revenue >= 0),
    PRIMARY KEY (station_id, day, category_id)
);
CREATE TABLE sales_hourly (
    station_id INTEGER NOT NULL REFERENCES stations(id),
    stamp TIMESTAMP NOT NULL,
    category_id TEXT NOT NULL REFERENCES sales_categories(id),
    litres DOUBLE PRECISION CHECK (litres >= 0),
    revenue DOUBLE PRECISION NOT NULL CHECK (revenue >= 0),
    PRIMARY KEY (station_id, stamp, category_id)
);
CREATE TABLE hourly_import (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    sha256 TEXT NOT NULL,
    rows INTEGER NOT NULL
);
CREATE TABLE forecast_values (
    release_id TEXT NOT NULL REFERENCES releases(id) ON DELETE CASCADE,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    scenario TEXT NOT NULL CHECK (scenario IN ('base', 'low', 'high')),
    day DATE NOT NULL,
    metric_id TEXT NOT NULL,
    value DOUBLE PRECISION NOT NULL,
    p10 DOUBLE PRECISION,
    p90 DOUBLE PRECISION,
    PRIMARY KEY (release_id, station_id, scenario, day, metric_id)
);
CREATE TABLE forecast_inputs (
    release_id TEXT NOT NULL REFERENCES releases(id) ON DELETE CASCADE,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    scenario TEXT NOT NULL CHECK (scenario IN ('base', 'low', 'high')),
    day DATE NOT NULL,
    inputs TEXT NOT NULL,
    PRIMARY KEY (release_id, station_id, scenario, day)
);
