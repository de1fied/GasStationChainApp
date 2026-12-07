"""Import and project underlying facts and versioned forecast outputs."""
import json

from .production_calendar import expand_calendar


def install_calendar(db, pack):
    rules, days = expand_calendar()
    version = rules["version"]
    inserted = db.execute("INSERT INTO calendar_versions VALUES (?, ?, ?) ON CONFLICT (id) DO NOTHING",
                          (version, rules["region"], pack(rules["sources"]))).rowcount
    if inserted:
        db.many("INSERT INTO calendar_days VALUES (?, ?, ?, ?)",
                ((version, row["date"], row["kind"], row["holiday"]) for row in days))
    return version


def publish_release(db, release_id, manifest, station_id, payload, pack):
    columns = {entry[0]: i for i, entry in enumerate(manifest["metrics"])}
    for target in manifest["targets"]:
        db.execute("INSERT INTO sales_categories VALUES (?, ?) ON CONFLICT (id) DO NOTHING",
                   (target, "fuel" if target.startswith("sales_") else "shop"))
    if "actual" in payload:
        daily = []
        for day, vector in zip(manifest["historyDates"], payload["actual"], strict=True):
            for target in manifest["targets"]:
                is_fuel = target.startswith("sales_")
                revenue = "revenue_" + target[6:] if is_fuel else target
                daily.append((station_id, day, target, vector[columns[target]] if is_fuel else None,
                              vector[columns[revenue]]))
        db.many("INSERT INTO sales_daily VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING", daily)
    if "forecast" in payload:
        split = len(columns) + 2 * len(manifest["targets"])
        targets = {target: len(columns) + i * 2 for i, target in enumerate(manifest["targets"])}
        predicted, assumptions = [], []
        for scenario, vectors in payload["forecast"].items():
            for day, vector in zip(manifest["forecastDates"], vectors, strict=True):
                key = (release_id, station_id, scenario, day)
                assumptions.append((*key, pack(vector[split:])))
                for metric, i in columns.items():
                    j = targets.get(metric)
                    predicted.append((*key, metric, vector[i], vector[j] if j is not None else None,
                                      vector[j + 1] if j is not None else None))
        db.many("INSERT INTO forecast_values VALUES (?, ?, ?, ?, ?, ?, ?, ?)", predicted)
        db.many("INSERT INTO forecast_inputs VALUES (?, ?, ?, ?, ?)", assumptions)
    return {name: payload[name] for name in ("baseline", "quality", "explanation")}


def hydrate_release(db, release_id, manifest, bundle, action, actual_days=None):
    if not bundle:
        return bundle
    marks = ",".join("?" for _ in bundle)
    metrics = [entry[0] for entry in manifest["metrics"]]
    if action in ("series", "backtest"):
        days = manifest["historyDates"]
        keys = tuple(days if actual_days is None else sorted(set(days).intersection(actual_days)))
        calendar = set(keys)
        facts = {}
        if keys:
            day_marks = ",".join("?" for _ in keys)
            for row in db.all(f"""SELECT station_id, day, category_id, litres, revenue
                                   FROM sales_daily WHERE station_id IN ({marks}) AND day IN ({day_marks})""",
                              (*bundle, *keys)):
                vector = facts.setdefault((row["station_id"], str(row["day"])), {})
                key = row["category_id"]
                if key.startswith("sales_"):
                    vector[key] = row["litres"]
                    vector["revenue_" + key[6:]] = row["revenue"]
                else:
                    vector[key] = row["revenue"]
        fuel = [c for c in manifest["targets"] if c.startswith("sales_")]
        shop = [c for c in manifest["targets"] if c.startswith("shop_")]
        for sid, payload in bundle.items():
            vectors = []
            for day in days:
                if day not in calendar:
                    vectors.append(None)
                    continue
                values = facts[sid, day]
                values["total_fuel_sales"] = sum(values[c] for c in fuel)
                values["total_fuel_revenue"] = sum(values["revenue_" + c[6:]] for c in fuel)
                values["shop_total_revenue"] = sum(values[c] for c in shop)
                values["total_revenue"] = values["total_fuel_revenue"] + values["shop_total_revenue"]
                vectors.append([round(values[metric], 2) for metric in metrics])
            payload["actual"] = vectors
    if action in ("series", "scenarios"):
        values = {}
        for row in db.all(f"""SELECT station_id, scenario, day, metric_id, value, p10, p90 FROM forecast_values
                               WHERE release_id = ? AND station_id IN ({marks})""", (release_id, *bundle)):
            vectors = values.setdefault((row["station_id"], row["scenario"], str(row["day"])), {})
            vectors[row["metric_id"]] = (row["value"], row["p10"], row["p90"])
        inputs = {(row["station_id"], row["scenario"], str(row["day"])): json.loads(row["inputs"])
                  for row in db.all(f"""SELECT station_id, scenario, day, inputs FROM forecast_inputs
                                        WHERE release_id = ? AND station_id IN ({marks})
                                        ORDER BY scenario, day""", (release_id, *bundle))}
        for (sid, scenario, day), fields in inputs.items():
            point = values[sid, scenario, day]
            row = [point[c][0] for c in metrics]
            row += [value for c in manifest["targets"] for value in point[c][1:]]
            bundle[sid].setdefault("forecast", {}).setdefault(scenario, []).append(row + fields)
    return bundle
