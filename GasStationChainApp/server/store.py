"""Transactional persistence shared by PostgreSQL and the offline preview."""
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .warehouse import install_calendar, publish_release

ROOT = Path(__file__).resolve().parents[1]


def config():
    values = {}
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip()
    return values | os.environ


class Session:
    def __init__(self, connection, postgres):
        self.connection = connection
        self.postgres = postgres

    def execute(self, statement, params=()):
        return self.connection.execute(statement.replace("?", "%s") if self.postgres else statement, params)

    def all(self, statement, params=()):
        return [dict(row) for row in self.execute(statement, params).fetchall()]

    def many(self, statement, rows):
        if self.postgres:
            with self.connection.cursor() as cursor:
                cursor.executemany(statement.replace("?", "%s"), rows)
        else:
            self.connection.executemany(statement, rows)

    def one(self, statement, params=()):
        row = self.execute(statement, params).fetchone()
        return dict(row) if row is not None else None


class Store:
    def __init__(self, sqlite_path=None, settings=None):
        self.sqlite_path = Path(sqlite_path) if sqlite_path else None
        self.settings = settings or config()

    @contextmanager
    def connect(self):
        if self.sqlite_path:
            self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.sqlite_path, timeout=5)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
        else:
            import psycopg
            from psycopg.rows import dict_row

            password = self.settings.get("POSTGRES_PASSWORD")
            if not password:
                raise RuntimeError("Set POSTGRES_PASSWORD in .env or run in --mock mode")
            connection = psycopg.connect(
                host=self.settings.get("POSTGRES_HOST", "127.0.0.1"),
                port=int(self.settings.get("POSTGRES_PORT", self.settings.get("PG_PORT", "55445"))),
                dbname=self.settings.get("POSTGRES_DB", "gas_stations"),
                user=self.settings.get("POSTGRES_USER", "gas_app"),
                password=password, row_factory=dict_row, connect_timeout=4,
            )
        try:
            with connection:
                yield Session(connection, self.sqlite_path is None)
        finally:
            connection.close()

    def initialize(self, fixture=ROOT / "data/release.json"):
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY)")
            if db.postgres:
                db.execute("LOCK TABLE schema_migrations IN EXCLUSIVE MODE")
            for file in sorted((ROOT / "migrations").glob("*.sql")):
                if db.one("SELECT name FROM schema_migrations WHERE name = ?", (file.name,)):
                    continue
                for statement in file.read_text(encoding="utf-8").split(";"):
                    if statement.strip():
                        db.execute(statement)
                db.execute("INSERT INTO schema_migrations VALUES (?)", (file.name,))

            version = install_calendar(db, pack)
            self.seed_release(db, fixture)
            for row in db.all("SELECT id, manifest FROM releases WHERE calendar_version IS NULL ORDER BY as_of, id"):
                manifest = json.loads(row["manifest"])
                for sid, payload in release_rows(db, row["id"], [
                    item["station_id"] for item in db.all(
                        "SELECT station_id FROM station_releases WHERE release_id = ? ORDER BY station_id", (row["id"],))
                ]).items():
                    diagnostics = publish_release(db, row["id"], manifest, sid, payload, pack)
                    db.execute("UPDATE station_releases SET payload = ? WHERE release_id = ? AND station_id = ?",
                               (pack(diagnostics), row["id"], sid))
                db.execute("UPDATE releases SET calendar_version = ? WHERE id = ?", (version, row["id"]))

    def seed_release(self, db, fixture):
        release = json.loads(fixture.read_text(encoding="utf-8"))
        manifest = release["manifest"]
        if db.one("SELECT id FROM releases WHERE id = ?", (manifest["id"],)):
            return
        db.execute("INSERT INTO releases (id, as_of, manifest) VALUES (?, ?, ?)",
                   (manifest["id"], manifest["as_of"], pack(manifest)))
        for station_id, payload in release["stations"].items():
            row = payload["station"]
            db.execute("INSERT INTO stations VALUES (?, ?, ?, ?) ON CONFLICT (id) DO NOTHING",
                       (int(station_id), row["station_name"], row["direction"], row["road_type"]))
            db.execute("INSERT INTO station_releases VALUES (?, ?, ?)",
                       (manifest["id"], int(station_id), pack(payload)))


def pack(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def station_rows(db, user_id):
    return db.all("""SELECT s.id, s.name, s.direction, s.road_type
                     FROM stations s JOIN station_access a ON s.id = a.station_id
                     WHERE a.user_id = ? ORDER BY s.id""", (user_id,))


def release_rows(db, release_id, station_ids):
    if not station_ids:
        return {}
    markers = ",".join("?" for _ in station_ids)
    rows = db.all(f"""SELECT station_id, payload FROM station_releases
                       WHERE release_id = ? AND station_id IN ({markers}) ORDER BY station_id""",
                  (release_id, *station_ids))
    return {row["station_id"]: json.loads(row["payload"]) for row in rows}
