from pathlib import Path

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parent.parent
FUEL = ["AI92", "AI95", "AI98", "DT_EURO", "DT_TANEKO", "DT_SUMMER", "DT_WINTER"]
VOLUME = [f"sales_{fuel}" for fuel in FUEL]
PRICE = [f"price_{fuel}" for fuel in FUEL]
SHOP = ["shop_напитки", "shop_закуски", "shop_автотовары", "shop_кофе", "shop_табак"]
TARGETS = VOLUME + SHOP
TRAFFIC = [
    "traffic_Passengers_cars", "traffic_Truck_short", "traffic_Truck",
    "traffic_Truck_long", "traffic_Transporter", "traffic_Undefined",
]
CAMPAIGNS = ["promotion_fuel_active", "promotion_shop_active", "promotion_cafe_active", "ad_active"]
COMPETITOR = ["competitor_price_AI92", "competitor_price_AI95", "competitor_price_DT"]
WEATHER = ["temperature", "precipitation_mm", "is_snow", "is_rain", "is_fog"]
OBSERVED = TRAFFIC + COMPETITOR + WEATHER
STATIC_CATS = ["station", "road_type", "direction", "settlement_size"]
STATIC_REALS = [
    "distance_to_city_km", "total_pumps", "shop_area_m2", "has_cafe",
    "competitors_within_5km", "corporate_customer_ratio", "staff_engagement_score",
    "customer_loyalty_score",
]
CALENDAR = ["weekday_sin", "weekday_cos", "year_sin", "year_cos", "is_weekend", "is_holiday"]
HORIZON = 7


def calendar(frame, start, holidays):
    production = holidays if isinstance(holidays, dict) else None
    if production is not None:
        holidays = production["legacy"]
    date = frame["date"].dt
    phase = 2 * np.pi * (date.dayofyear - 1) / np.where(date.is_leap_year, 366, 365)
    frame["weekday_sin"] = np.sin(2 * np.pi * date.dayofweek / 7)
    frame["weekday_cos"] = np.cos(2 * np.pi * date.dayofweek / 7)
    frame["year_sin"] = np.sin(phase)
    frame["year_cos"] = np.cos(phase)
    frame["is_weekend"] = (date.dayofweek >= 5).astype(int)
    frame["is_holiday"] = date.strftime("%m-%d").isin(holidays).astype(int)
    frame["time_idx"] = (frame["date"] - start).dt.days
    if production is not None:
        features = production["features"].reindex(frame["date"])
        if features.isna().any().any():
            raise ValueError("Production calendar does not cover every requested date")
        frame[features.columns] = features.to_numpy()
    return frame


def csv_source(path: Path) -> Path:
    """Prefer a local CSV and fall back to the packaged gzip copy."""
    return path if path.is_file() else path.with_suffix(".csv.gz")


def load_daily(root=ROOT):
    raw = pd.read_csv(csv_source(root / "detailed_data.csv"), parse_dates=["timestamp"])
    meta = pd.read_csv(csv_source(root / "stations_metadata.csv"))
    if raw.duplicated(["station_id", "timestamp"]).any() or meta.station_id.duplicated().any():
        raise ValueError("Duplicate station/timestamp or station metadata")
    if set(raw.station_id) != set(meta.station_id):
        raise ValueError("Station IDs in the two files differ")
    first, last = raw.timestamp.min(), raw.timestamp.max()
    expected_rows = len(meta) * int((last - first) / pd.Timedelta(hours=1) + 1)
    if len(raw) != expected_rows or not raw.timestamp.eq(raw.timestamp.dt.floor("h")).all():
        raise ValueError("The source must be a complete hourly panel")
    required = TARGETS + PRICE + OBSERVED + CAMPAIGNS + ["is_holiday"]
    if not np.isfinite(raw[required].to_numpy(dtype=float)).all():
        raise ValueError("Missing or nonfinite target or covariate")
    if (raw[TARGETS] < 0).any().any() or (raw[PRICE] <= 0).any().any():
        raise ValueError("Invalid sale or price")
    np.testing.assert_allclose(raw[VOLUME].sum(axis=1), raw["total_fuel_sales"])
    np.testing.assert_allclose(raw[SHOP].sum(axis=1), raw["shop_total_revenue"])

    raw["date"] = raw.timestamp.dt.normalize()
    holiday_dates = raw.loc[raw.is_holiday.eq(1), "date"].drop_duplicates().sort_values()
    holidays = holiday_dates.dt.strftime("%m-%d").drop_duplicates().tolist()
    for sales, price, fuel in zip(VOLUME, PRICE, FUEL):
        raw[f"revenue_{fuel}"] = raw[sales] * raw[price]
    revenue = [f"revenue_{fuel}" for fuel in FUEL]
    aggregations = dict.fromkeys(TARGETS + TRAFFIC + ["precipitation_mm"] + revenue, "sum")
    aggregations.update(dict.fromkeys(CAMPAIGNS + COMPETITOR + [x for x in WEATHER if x != "precipitation_mm"], "mean"))
    aggregations.update(dict.fromkeys(PRICE, "last"))
    daily = raw.sort_values("timestamp").groupby(["station_id", "date"]).agg(aggregations).reset_index()
    if not raw.groupby(["station_id", "date"]).size().eq(24).all():
        raise ValueError("Every station/day must have 24 hours")
    daily = daily.merge(meta[["station_id", "station_name"] + STATIC_CATS[1:] + STATIC_REALS],
                        validate="many_to_one", on="station_id")
    daily["station"] = daily.station_id.astype(str)
    daily = calendar(daily, daily.date.min(), holidays)
    audit = {
        "hours": len(raw),
        "stations": len(meta),
        "start": str(first.date()),
        "end": str(last.date()),
        "holiday_month_days": holidays,
        "own_prices_constant_per_station": bool(raw.groupby("station_id")[PRICE].nunique().le(1).all().all()),
        "traffic_total_diff_rows": int(raw[TRAFFIC].sum(axis=1).ne(raw["total_traffic"]).sum()),
    }
    return daily, audit


def campaign_plan(history, dates, scenario="base"):
    """Only activity available before the first forecast day is used."""
    recent = history[history.date >= dates.min() - pd.Timedelta(days=84)].copy()
    recent["weekday"] = recent.date.dt.dayofweek
    if scenario == "base":
        recent = recent[recent.date >= dates.min() - pd.Timedelta(days=28)]
        rates = recent.groupby(["station_id", "weekday"])[CAMPAIGNS].mean()
    else:
        quantile = {"low": 0.25, "high": 0.75}[scenario]
        rates = recent.groupby(["station_id", "weekday"])[CAMPAIGNS].quantile(quantile)
    grid = pd.MultiIndex.from_product([sorted(history.station_id.unique()), dates],
                                      names=["station_id", "date"]).to_frame(index=False)
    grid["weekday"] = grid.date.dt.dayofweek
    return grid.join(rates, on=["station_id", "weekday"], validate="many_to_one").drop(columns="weekday")


def future_frame(history, start, holidays, scenario="base", plan=None):
    dates = pd.date_range(history.date.max() + pd.Timedelta(days=1), periods=HORIZON)
    future = campaign_plan(history, dates, scenario)
    metadata = history.sort_values("date").groupby("station_id").tail(1)
    static = ["station_id", "station_name"] + STATIC_CATS + STATIC_REALS + PRICE
    future = future.merge(metadata[static], on="station_id", validate="many_to_one")
    if plan is not None:
        fields = CAMPAIGNS + PRICE
        if not {"station_id", "date", *fields}.issubset(plan.columns):
            raise ValueError("Plan requires station_id, date, four campaign rates and seven prices")
        future = future.drop(columns=fields).merge(plan[["station_id", "date"] + fields],
                                                   on=["station_id", "date"], how="left", validate="one_to_one")
        if (len(plan) != len(future) or not future[CAMPAIGNS].apply(lambda col: col.between(0, 1)).all().all()
                or not (np.isfinite(future[PRICE]) & future[PRICE].gt(0)).all().all()):
            raise ValueError("Plan must cover all forecast pairs. Rates must be in [0, 1] and prices positive.")
    future[TARGETS + OBSERVED] = 0.0
    return calendar(future, start, holidays)
