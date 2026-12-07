"""Compare weekly TFT feature sets on held-out 2023 forecast origins."""
import argparse
import json
import sys
from pathlib import Path

import pandas as pd
import torch

from data import (ROOT, CALENDAR, CAMPAIGNS, COMPETITOR, SHOP, TARGETS, TRAFFIC,
                  VOLUME, WEATHER, calendar, load_daily)
from run import KEY, METRICS, REVENUE, add_totals, baselines, error_scores, fit, predict

sys.path.insert(0, str(ROOT / "GasStationChainApp"))
from server.production_calendar import FEATURES, expand_calendar, holiday_features

ORIGINS = pd.date_range("2023-07-03", "2023-12-25", freq="7D")
CONFIG = {"encoder": 28, "hidden": 8, "residual": True}
SERIES = TARGETS + REVENUE + METRICS


def database_inputs(frame: pd.DataFrame, version: str) -> tuple[pd.DataFrame, list[dict]]:
    """Use normalized sales and the pinned calendar. Other covariates stay in the CSV."""
    from server.store import Store

    with Store().connect() as db:
        if not db.one("SELECT 1 FROM hourly_import WHERE id = 1"):
            raise ValueError("Import the source hourly facts before using --database")
        facts = db.all("""SELECT station_id, day AS date, category_id, litres, revenue
                          FROM sales_daily ORDER BY station_id, day, category_id""")
        days = db.all("SELECT day AS date, kind, holiday FROM calendar_days WHERE version_id = ? ORDER BY day",
                      (version,))
    if not days:
        raise ValueError(f"Calendar version unavailable in PostgreSQL: {version}")
    values = pd.DataFrame(facts).assign(date=lambda rows: pd.to_datetime(rows.date))
    volume = values[values.litres.notna()].pivot(index=KEY, columns="category_id", values="litres")
    revenue = values.pivot(index=KEY, columns="category_id", values="revenue")
    revenue = revenue.rename(columns=lambda c: "revenue_" + c[6:] if c.startswith("sales_") else c)
    combined = frame.drop(columns=TARGETS + REVENUE).merge(volume.join(revenue), on=KEY, validate="one_to_one")
    if len(combined) != len(frame) or len(values) != len(frame) * len(TARGETS):
        raise ValueError("PostgreSQL and CSV cover different station/day/category combinations")
    return combined, [{**row, "date": str(row["date"])} for row in days]


def weekly_predictions(model, frame, holidays):
    results = []
    for origin in ORIGINS:
        history = frame[frame.date < origin]
        result, _ = predict(model, history, holidays)
        results.append(result)
    return pd.concat(results, ignore_index=True)


def score(actual, forecast, features):
    rows = actual.merge(forecast[KEY + SERIES], on=KEY, suffixes=("", "_forecast"), validate="one_to_one")
    if len(rows) != len(actual):
        raise ValueError("Missing predictions in the weekly evaluation")
    calendar_rows = features.reindex(rows.date)
    rows["day_type"] = "regular"
    for name, column in (("before", "days_before_holiday_block"),
                         ("after", "days_after_holiday_block"), ("holiday", "holiday_block_day")):
        rows.loc[calendar_rows[column].to_numpy() > 0, "day_type"] = name
    result = {}
    for name, part in [("all", rows), *rows.groupby("day_type")]:
        network = part.groupby("date")[SERIES + [f"{c}_forecast" for c in SERIES]].sum()
        result[name] = {
            "days": int(part.date.nunique()),
            "station_day": {c: error_scores(part[c], part[f"{c}_forecast"]) for c in SERIES},
            "network_day": {c: error_scores(network[c], network[f"{c}_forecast"]) for c in SERIES},
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path, default=ROOT / "GasStationChainApp/data/weekly_experiment.json")
    parser.add_argument("--epochs", type=int, default=4)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--database", action="store_true", help="Read sales and the calendar from PostgreSQL")
    args = parser.parse_args()
    torch.set_num_threads(args.threads)
    frame, audit = load_daily(args.data)
    rules, days = expand_calendar()
    if args.database:
        frame, days = database_inputs(frame, rules["version"])
    features = pd.DataFrame(holiday_features(days)).assign(date=lambda rows: pd.to_datetime(rows.date)).set_index("date")
    legacy = audit["holiday_month_days"]
    production = {"legacy": legacy, "features": features}
    complete = calendar(frame.copy(), frame.date.min(), production)
    known_calendar = CALENDAR + FEATURES
    known_campaigns = known_calendar + CAMPAIGNS
    observed_all = TRAFFIC + WEATHER + COMPETITOR
    variants = [
        ("tft_basic", frame, legacy, CALENDAR, [], [TARGETS]),
        ("tft_calendar", complete, production, known_calendar, [], [TARGETS]),
        ("tft_campaigns", complete, production, known_campaigns, [], [TARGETS]),
        ("tft_traffic_weather", complete, production, known_campaigns, TRAFFIC + WEATHER, [TARGETS]),
        ("tft_all", complete, production, known_campaigns, observed_all, [TARGETS]),
        ("tft_split", complete, production, known_campaigns, observed_all, [VOLUME, SHOP]),
    ]
    actual = add_totals(frame[frame.date >= ORIGINS[0]].copy())
    starts = [(origin, pd.date_range(origin, periods=7)) for origin in ORIGINS]
    forecasts = {
        name: pd.concat([baselines(frame[frame.date < origin], dates, weighted) for origin, dates in starts])
        for name, weighted in (("previous_week", False), ("mean_4_weeks", True))
    }
    scores = {name: score(actual, forecast, features) for name, forecast in forecasts.items()}
    for name, dataset, holidays, known, observed, groups in variants:
        print(name, flush=True)
        train = dataset[dataset.date < ORIGINS[0]]
        parts = []
        for targets in groups:
            model, _ = fit(train, CONFIG, None, args.epochs, targets=targets, known=known, observed=observed)
            parts.append(weekly_predictions(model, dataset, holidays))
        forecast = parts[0]
        if len(parts) == 2:
            forecast = add_totals(forecast.merge(parts[1][KEY + SHOP], on=KEY, validate="one_to_one"))
        scores[name] = score(actual, forecast, features)
        print(f"{name} WAPE fuel station-day: {scores[name]['all']['station_day']['total_fuel_sales']['wape']:.4%}",
              flush=True)
    result = {
        "calendar_version": rules["version"], "train_until": "2023-07-02", "epochs": args.epochs,
        "horizon": 7, "encoder": CONFIG["encoder"], "config": CONFIG, "seed": 42,
        "torch": str(torch.__version__), "pandas": pd.__version__,
        "sales_source": "postgresql" if args.database else "csv",
        "origins": [origin.date().isoformat() for origin in ORIGINS],
        "calendar_disagreement_days": int(
            complete.loc[complete.is_holiday.ne(complete.calendar_holiday), "date"].nunique()),
        "scores": scores,
    }
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


if __name__ == "__main__":
    main()
