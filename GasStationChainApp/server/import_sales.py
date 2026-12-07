"""Import the complete hourly CSV and refresh the derived daily facts."""
import argparse
import csv
import gzip
import hashlib
import math
from datetime import datetime
from pathlib import Path

from .store import ROOT, Store


def sale_rows(path: Path, categories: list[dict]):
    categories = [(row["id"], row["kind"] == "fuel") for row in categories]
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8-sig", newline="") as source:
        for raw in csv.DictReader(source):
            stamp = datetime.fromisoformat(raw["timestamp"])
            if stamp.tzinfo or stamp.minute or stamp.second or stamp.microsecond:
                raise ValueError(f"Expected a local whole hour: {stamp}")
            station = int(raw["station_id"])
            for category, fuel in categories:
                value = float(raw[category])
                price = float(raw["price_" + category[6:]]) if fuel else 1
                if not math.isfinite(value) or value < 0 or not math.isfinite(value * price) or price <= 0:
                    raise ValueError(f"Invalid sale for {station}, {stamp}, {category}")
                yield station, stamp.isoformat(" "), category, value if fuel else None, value * price


def import_hourly(store: Store, path: Path) -> int:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    store.initialize()
    with store.connect() as db:
        if db.postgres:
            db.execute("LOCK TABLE sales_hourly IN EXCLUSIVE MODE")
        previous = db.one("SELECT sha256, rows FROM hourly_import WHERE id = 1")
        if previous:
            if previous["sha256"] != digest:
                raise ValueError("This database already has a different hourly snapshot")
            return previous["rows"]
        rows = sale_rows(path, db.all("SELECT id, kind FROM sales_categories ORDER BY id"))
        if db.postgres:
            with db.connection.cursor().copy("COPY sales_hourly FROM STDIN") as copy:
                for row in rows:
                    copy.write_row(row)
        else:
            db.many("INSERT INTO sales_hourly VALUES (?, ?, ?, ?, ?)", rows)
        day = "CAST(stamp AS DATE)" if db.postgres else "date(stamp)"
        db.execute(f"""CREATE TEMPORARY TABLE staged_daily AS
                       SELECT station_id, {day} AS day, category_id, SUM(litres) AS litres,
                              SUM(revenue) AS revenue, COUNT(*) AS hours
                       FROM sales_hourly GROUP BY station_id, {day}, category_id""")
        imported = db.one("SELECT COUNT(*) AS count FROM staged_daily")["count"]
        expected = db.one("SELECT COUNT(*) AS count FROM sales_daily")["count"]
        mismatch = db.one("""SELECT 1 FROM staged_daily s LEFT JOIN sales_daily d
                             ON (d.station_id, d.day, d.category_id) = (s.station_id, s.day, s.category_id)
                             WHERE d.station_id IS NULL OR s.hours <> 24
                               OR ABS(s.revenue - d.revenue) > 0.011
                               OR ABS(COALESCE(s.litres, 0) - COALESCE(d.litres, 0)) > 0.011 LIMIT 1""")
        if imported != expected or mismatch:
            raise ValueError("Hourly data do not match the daily release facts")
        db.execute("DELETE FROM sales_daily")
        db.execute("""INSERT INTO sales_daily
                      SELECT station_id, day, category_id, litres, revenue FROM staged_daily""")
        count = imported * 24
        db.execute("INSERT INTO hourly_import VALUES (1, ?, ?)", (digest, count))
        return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    default_csv = ROOT.parent / "detailed_data.csv"
    default_source = default_csv if default_csv.is_file() else default_csv.with_suffix(".csv.gz")
    parser.add_argument("csv", type=Path, nargs="?", default=default_source)
    args = parser.parse_args()
    print(f"Imported {import_hourly(Store(), args.csv):,} hourly category rows")


if __name__ == "__main__":
    main()
