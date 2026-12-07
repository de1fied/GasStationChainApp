"""Package the audited synthetic TFT release as an app fixture."""
import argparse
import json
import re
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dashboard", type=Path, nargs="?",
                        default=root.parent / "tft_analysis/results/dashboard.html")
    args = parser.parse_args()
    source = args.dashboard.read_text(encoding="utf-8")
    result = re.search(r'<script id="dataset" type="application/json">(.*?)</script>', source, re.S)
    if not result:
        parser.error("Expected the TFT dashboard with an embedded release")
    data = json.loads(result[1])
    if len(data["stations"]) != 25 or len(data["historyDates"]) != 365 or len(data["forecastDates"]) != 7:
        parser.error("This submission expects the audited 25-station release")
    as_of = data["historyDates"][-1]
    selected = data["evaluation"]["selected"]
    manifest = {key: data[key] for key in (
        "historyDates", "forecastDates", "qualityDates", "metrics", "targets", "campaigns", "labels"
    )}
    manifest.update(id=f"tft-{as_of}", as_of=as_of, method=selected["name"],
                    config=selected["config"], epochs=selected["epochs"],
                    methods=list(data["quality"]), windows=data["evaluation"]["test_origins"])
    explanation = {str(row["station"]): row for row in data["explanation"]}
    stations = {}
    for row in data["stations"]:
        sid = str(row["station_id"])
        columns = len(data["metrics"])
        if len(data["history"][sid]) != 365 or any(len(rows[sid]) != 7 for rows in data["future"].values()):
            parser.error(f"Incomplete release for station {sid}")
        stations[sid] = {
            "station": row,
            "actual": data["history"][sid],
            "forecast": {scenario: rows[sid] for scenario, rows in data["future"].items()},
            "baseline": data["weeklyBaseline"][sid],
            "quality": {method: rows[sid] for method, rows in data["quality"].items()},
            "explanation": explanation.get(sid),
        }
        if any(len(day) != columns for day in stations[sid]["actual"]):
            parser.error(f"Invalid metric columns for station {sid}")
    output = root / "data/release.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps({"manifest": manifest, "stations": stations}, ensure_ascii=False,
                                 separators=(",", ":"), allow_nan=False), encoding="utf-8")
    print(f"{output.name}: {len(stations)} stations, {len(data['historyDates'])} actual days, 7 forecast days")


if __name__ == "__main__":
    main()
