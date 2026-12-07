"""Validation and release projections for the HTTP API."""
from datetime import date, timedelta
from urllib.parse import parse_qs

SCENARIOS = ("base", "low", "high")


class Problem(Exception):
    def __init__(self, status, code, message, field=None):
        super().__init__(message)
        self.status, self.code, self.field = status, code, field


def bad(message, field):
    return Problem(400, "validation", message, field)


def parse_day(value, field):
    try:
        result = date.fromisoformat(value)
        if result.isoformat() == value:
            return result
    except (TypeError, ValueError):
        pass
    raise bad("Укажите действительную дату YYYY-MM-DD.", field)


def query_values(raw):
    try:
        values = parse_qs(raw, keep_blank_values=True, max_num_fields=20)
    except ValueError as error:
        raise bad("Слишком много параметров.", "query") from error
    if any(len(value) != 1 for value in values.values()):
        raise bad("Параметры запроса должны быть уникальны.", "query")
    return {key: value[0] for key, value in values.items()}


def scope(requested, allowed, default_all=True):
    if requested is None and default_all:
        return sorted(allowed)
    if isinstance(requested, str):
        parts = requested.split(",")
        if any(not part.isascii() or not part.isdecimal() or len(part) > 9 for part in parts):
            raise bad("Выберите хотя бы одну АЗС и укажите её идентификатор.", "station_ids")
        requested = [int(part) for part in parts]
    if (not isinstance(requested, list) or not 1 <= len(requested) <= 25
            or any(type(value) is not int or value < 0 for value in requested)
            or len(set(requested)) != len(requested)):
        raise bad("Выберите от 1 до 25 разных АЗС.", "station_ids")
    if not set(requested).issubset(allowed):
        raise Problem(403, "station_scope", "В выбранном наборе есть АЗС вне вашего периметра.")
    return sorted(requested)


def metric_for(manifest, key):
    for index, entry in enumerate(manifest["metrics"]):
        if entry[0] == key:
            return index, entry
    raise bad("Показатель не найден.", "metric_id")


def previous_date(value, comparison):
    if comparison == "weekday":
        return (value - timedelta(days=364)).isoformat() if value > date.min + timedelta(days=364) else None
    try:
        return value.replace(year=value.year - 1).isoformat()
    except ValueError:
        return None


def series(manifest, bundle, query, metric_index):
    history_dates, future_dates = manifest["historyDates"], manifest["forecastDates"]
    history = {day: index for index, day in enumerate(history_dates)}
    source = query.get("source", "all")
    scenario = query.get("scenario", "base")
    comparison = query.get("comparison_mode", "calendar")
    if source not in ("all", "actual", "forecast", "baseline"):
        raise bad("Неизвестный источник данных.", "source")
    if scenario not in SCENARIOS:
        raise bad("Сценарий не опубликован.", "scenario")
    if comparison not in ("calendar", "weekday"):
        raise bad("Неизвестная база сравнения.", "comparison_mode")
    default_dates = history_dates if source == "actual" else future_dates
    begin = parse_day(query.get("from", default_dates[0]), "from")
    end = parse_day(query.get("to", default_dates[-1]), "to")
    if begin > end or (end - begin).days > 366:
        raise bad("Дата начала должна предшествовать окончанию. Максимум 367 дней.", "to")
    in_range = lambda day: begin.isoformat() <= day <= end.isoformat()
    requested_dates = sorted({day for dates in (history_dates if source in ("actual", "all") else [],
                                                future_dates if source != "actual" else [])
                              for day in dates if in_range(day)})
    metric_id = manifest["metrics"][metric_index][0]
    target_index = (manifest["targets"].index(metric_id) if metric_id in manifest["targets"] else
                    manifest["targets"].index("sales_" + metric_id[8:])
                    if metric_id.startswith("revenue_") and "sales_" + metric_id[8:] in manifest["targets"] else None)
    items, context = [], []
    for station_id, data in bundle.items():
        for day in requested_dates:
            prev = previous_date(date.fromisoformat(day), comparison)
            reference = data["actual"][history[prev]][metric_index] if prev in history else None
            is_forecast = day not in history
            horizon = future_dates.index(day) if is_forecast else None
            actual_or_forecast = data["forecast"][scenario][horizon] if is_forecast else data["actual"][history[day]]
            baseline = data["baseline"][horizon][metric_index] if is_forecast else None
            unit = "forecast" if is_forecast else "actual"
            row = {"station_id": station_id, "date": day, "source": unit,
                   "value": actual_or_forecast[metric_index], "comparison_date": prev,
                   "comparison_value": reference, "weekly_baseline": baseline,
                   "scenario": scenario if is_forecast else None,
                   "method": manifest["method"] if is_forecast else None}
            if is_forecast and target_index is not None:
                column = len(manifest["metrics"]) + 2 * target_index
                multiplier = actual_or_forecast[len(manifest["metrics"]) + 2 * len(manifest["targets"])
                                                + len(manifest["campaigns"]) + target_index] if metric_id.startswith("revenue_") else 1
                row.update(p10=round(actual_or_forecast[column] * multiplier, 2),
                           p90=round(actual_or_forecast[column + 1] * multiplier, 2))
            if source != "baseline":
                items.append(row)
            if is_forecast and source in ("all", "baseline"):
                items.append({**row, "source": "baseline", "value": baseline, "scenario": None,
                              "method": "Неделя −1", "p10": None, "p90": None})
        if source == "forecast" and query.get("include_context") == "1":
            context.extend({"station_id": station_id, "date": day, "source": "actual",
                            "value": data["actual"][history[day]][metric_index]} for day in history_dates[-7:])
    return {"items": items, "context": context, "dates": requested_dates,
            "comparison_mode": comparison, "reason": None if items else "Нет данных для выбранного среза."}


def backtest(manifest, bundle, metric_index):
    history = {day: index for index, day in enumerate(manifest["historyDates"])}
    dates, methods = manifest["qualityDates"], manifest["methods"]
    items = [{"station_id": sid, "date": day, "actual": data["actual"][history[day]][metric_index],
              "predictions": {method: data["quality"][method][index][metric_index] for method in methods}}
             for sid, data in bundle.items() for index, day in enumerate(dates)]
    return {"items": items, "dates": dates, "methods": methods, "windows": manifest["windows"]}


def plans(manifest, bundle, metric_index):
    start = len(manifest["metrics"]) + 2 * len(manifest["targets"])
    count = len(manifest["campaigns"])
    items = [{"scenario": scenario, "total": sum(row[metric_index] for row in rows) if rows else None,
              "rates": [sum(row[start + i] for row in rows) / len(rows) for i in range(count)] if rows else []}
             for scenario in SCENARIOS
             for rows in [[row for data in bundle.values() for row in data["forecast"].get(scenario, [])]]]
    return {"items": items, "campaigns": manifest["campaigns"], "source": "Сценарии сохранённого выпуска TFT"}
