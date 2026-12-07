"""Expand a versioned federal five-day workweek calendar."""
import json
from datetime import date, timedelta
from pathlib import Path

RULES = Path(__file__).resolve().parents[1] / "data/calendar.json"
DAY = timedelta(days=1)
FEATURES = ["calendar_day_off", "calendar_holiday", "holiday_block_day",
            "days_before_holiday_block", "days_after_holiday_block"]


def expand_calendar(path: Path = RULES) -> tuple[dict, list[dict]]:
    rules = json.loads(path.read_text(encoding="utf-8"))
    days_off = set(rules["extra_days_off"])
    working = set(rules["working_weekends"])
    rows = []
    for year in rules["years"]:
        day = date(year, 1, 1)
        while day.year == year:
            iso = day.isoformat()
            name = rules["holidays"].get(iso[5:])
            if name:
                kind = "holiday"
            elif iso in days_off:
                kind = "transferred_off"
            elif iso in working:
                kind = "working_weekend"
            else:
                kind = "weekend" if day.weekday() >= 5 else "workday"
            rows.append({"date": iso, "kind": kind, "holiday": name})
            day += DAY
    return rules, rows


def holiday_features(rows: list[dict]) -> list[dict]:
    """Mark blocks containing a holiday or transferred day off and adjacent days."""
    days = [date.fromisoformat(row["date"]) for row in rows]
    by_day = {
        day: {**dict.fromkeys(FEATURES, 0), "date": row["date"],
              "calendar_day_off": int(row["kind"] in {"holiday", "transferred_off", "weekend"}),
              "calendar_holiday": int(row["kind"] == "holiday")}
        for day, row in zip(days, rows)
    }
    position = 0
    while position < len(days):
        begin = position
        while (position < len(days) and by_day[days[position]]["calendar_day_off"]
               and (position == begin or days[position] - days[position - 1] == DAY)):
            position += 1
        if position == begin:
            position += 1
            continue
        if not any(row["kind"] in {"holiday", "transferred_off"} for row in rows[begin:position]):
            continue
        for number, day in enumerate(days[begin:position], 1):
            by_day[day]["holiday_block_day"] = number
        for distance in (1, 2):
            for day, key in ((days[begin] - distance * DAY, "days_before_holiday_block"),
                             (days[position - 1] + distance * DAY, "days_after_holiday_block")):
                if day in by_day:
                    by_day[day][key] = distance
    return list(by_day.values())
