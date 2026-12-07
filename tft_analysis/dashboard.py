import json
from pathlib import Path

import numpy as np
import pandas as pd

from data import CAMPAIGNS, COMPETITOR, FUEL, PRICE, SHOP, TARGETS, TRAFFIC, VOLUME, WEATHER, csv_source


FUEL_NAMES = ["АИ-92", "АИ-95", "АИ-98", "ДТ Евро+", "ДТ ТАНЕКО", "ДТ летнее", "ДТ зимнее"]
SHOP_NAMES = ["Напитки", "Закуски", "Автотовары", "Кофе", "Табак"]
CAMPAIGN_NAMES = ["Акция на топливо", "Акция в магазине", "Акция в кафе", "Реклама"]
FACTOR_NAMES = dict(zip(CAMPAIGNS + TRAFFIC + COMPETITOR + WEATHER, [
    *CAMPAIGN_NAMES, "Легковые автомобили", "Короткие грузовики", "Грузовики",
    "Длинные грузовики", "Транспортеры", "Не классифицировано", "Цена АИ-92 у конкурентов",
    "Цена АИ-95 у конкурентов", "Цена ДТ у конкурентов", "Температура",
    "Осадки", "Снег", "Дождь", "Туман",
]))
LABELS = {
    **FACTOR_NAMES, **dict(zip(VOLUME, FUEL_NAMES)), **dict(zip(SHOP, SHOP_NAMES)),
    "weekday_sin": "День недели · sin", "weekday_cos": "День недели · cos",
    "year_sin": "День года · sin", "year_cos": "День года · cos",
    "is_weekend": "Выходной", "is_holiday": "Праздник", "station": "Идентификатор АЗС",
    "road_type": "Тип дороги", "direction": "Направление", "settlement_size": "Размер населённого пункта",
    "distance_to_city_km": "Расстояние до города", "total_pumps": "Количество колонок",
    "shop_area_m2": "Площадь магазина", "has_cafe": "Наличие кафе",
    "competitors_within_5km": "Конкуренты в радиусе 5 км", "corporate_customer_ratio": "Доля корпоративных клиентов",
    "staff_engagement_score": "Вовлечённость персонала", "customer_loyalty_score": "Лояльность клиентов",
    "lag7_fuel": "Топливо на прошлой неделе", "lag7_shop": "Выручка магазина на прошлой неделе",
}
LABELS.update({f"delta_{target}": f"Δ к неделе · {LABELS[target]}" for target in TARGETS})


def read_json(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


def network_series(frame, columns):
    return {
        str(station): group.sort_values("date")[columns].round(2).fillna(0).to_numpy().tolist()
        for station, group in frame.groupby("station_id")
    }


def associations(frame, metrics):
    factors = list(FACTOR_NAMES)
    columns = list(dict.fromkeys(metrics + factors))
    result = {}
    for station, group in frame.groupby("station_id"):
        # Remove the average for each month and weekday within the station.
        control = [group.date.dt.to_period("M"), group.date.dt.dayofweek]
        residual = group[columns] - group.groupby(control)[columns].transform("mean")
        corr = residual.corr(min_periods=14).loc[metrics, factors].to_numpy()
        result[str(station)] = [[round(float(value), 4) if np.isfinite(value) else None for value in row] for row in corr]
    return result


def build(frame, output):
    from run import add_totals, baselines

    revenue_columns = [f"revenue_{fuel}" for fuel in FUEL]
    metrics = [
        ("total_fuel_sales", "Топливо · всего", "л", "Объём топлива"),
        *[(key, label, "л", "Объём топлива") for key, label in zip(VOLUME, FUEL_NAMES)],
        ("total_revenue", "Общая выручка", "₽", "Выручка"),
        ("total_fuel_revenue", "Выручка от топлива", "₽", "Выручка"),
        *[(key, label + " · выручка", "₽", "Выручка по топливу") for key, label in zip(revenue_columns, FUEL_NAMES)],
        ("shop_total_revenue", "Магазин · всего", "₽", "Выручка магазина"),
        *[(key, label, "₽", "Выручка магазина") for key, label in zip(SHOP, SHOP_NAMES)],
    ]
    columns = [row[0] for row in metrics]
    historical = add_totals(frame.copy())
    future = {}
    bound_columns = [f"{target}_{suffix}" for target in TARGETS for suffix in ("p10", "p90")]
    for name, suffix in (("base", ""), ("low", "_low"), ("high", "_high")):
        forecast = pd.read_csv(output / f"forecast{suffix}.csv", parse_dates=["date"])
        future[name] = network_series(forecast, columns + bound_columns + CAMPAIGNS + PRICE)
    forecast_dates = pd.DatetimeIndex(sorted(forecast.date.unique()))
    weekly_baseline = baselines(frame, forecast_dates, False)
    quality_file = csv_source(output / "backtest_predictions.csv")
    quality, quality_days = {}, []
    if quality_file.is_file():
        model_results = pd.read_csv(quality_file, parse_dates=["date"])
        if set(model_results.station_id) == set(frame.station_id):
            quality_days = [str(d.date()) for d in sorted(model_results.date.unique())]
            quality = {name: network_series(group, columns) for name, group in model_results.groupby("model", sort=False)}
    stations = frame.drop_duplicates("station_id")
    payload = {
        "metrics": metrics, "targets": TARGETS, "campaigns": CAMPAIGN_NAMES,
        "factors": list(FACTOR_NAMES), "labels": LABELS,
        "stations": stations[["station_id", "station_name", "direction", "road_type"]].to_dict("records"),
        "historyDates": [str(d.date()) for d in sorted(frame.date.unique())],
        "forecastDates": [str(d.date()) for d in forecast_dates],
        "history": network_series(historical, columns), "future": future,
        "weeklyBaseline": network_series(weekly_baseline, columns),
        "quality": quality, "qualityDates": quality_days,
        "associations": associations(historical, columns),
        "explanation": read_json(output / "interpretation.json", []),
        "evaluation": read_json(output / "evaluation.json", {}),
    }
    template = Path(__file__).with_name("dashboard_template.html").read_text(encoding="utf-8")
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")
    (output / "dashboard.html").write_text(template.replace("/* DASHBOARD_DATA */", data), encoding="utf-8")
