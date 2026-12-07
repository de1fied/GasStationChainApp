import json
import os
import re
import secrets
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from server.app import browser_origins, create_server, grant
from server.domain import previous_date
from server.production_calendar import expand_calendar, holiday_features
from server.store import ROOT, Store
from datetime import date

RUN = "/runs/tft-2023-12-31"


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.postgres = os.environ.get("AZS_TEST_POSTGRES") == "1"
        cls.temp = None
        if cls.postgres:
            cls.store = Store()
        else:
            scratch = ROOT / ".runtime"
            scratch.mkdir(exist_ok=True)
            cls.temp = tempfile.TemporaryDirectory(dir=scratch)
            cls.store = Store(Path(cls.temp.name) / "test.sqlite3")
        cls.httpd = create_server(cls.store, ("127.0.0.1", 0))
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.origin = f"http://127.0.0.1:{cls.httpd.server_port}"
        cls.accounts = {}
        for role, assignments in (("analyst", "all"), ("viewer", "0,4"), ("pending", None)):
            email = f"{role}-{secrets.token_hex(6)}@qa.example"
            password = secrets.token_urlsafe(18)
            code, _, _ = cls.call("POST", "/auth/register", data={"email": email, "password": password})
            if code != 201:
                raise AssertionError(code)
            if assignments:
                grant(cls.store, email, assignments, role)
            code, _, headers = cls.call("POST", "/auth/login", data={"email": email, "password": password})
            if code != 200:
                raise AssertionError(code)
            cls.accounts[role] = (email, password, headers["Set-Cookie"])

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=3)
        if cls.postgres:
            with cls.store.connect() as db:
                for email, _, _ in cls.accounts.values():
                    db.execute("DELETE FROM users WHERE email = ?", (email,))
        else:
            cls.temp.cleanup()

    @classmethod
    def call(cls, method, path, *, data=None, role=None, cookie=None, origin=None):
        headers = {}
        if role:
            cookie = cls.accounts[role][2]
        if cookie:
            headers["Cookie"] = cookie.split(";")[0]
        if origin:
            headers["Origin"] = origin
        encoded = json.dumps(data).encode() if data is not None else None
        if encoded is not None:
            headers["Content-Type"] = "application/json"
        route = path if path == "/" else "/api/v1" + path
        try:
            response = urlopen(Request(cls.origin + route, data=encoded, headers=headers, method=method), timeout=8)
        except HTTPError as error:
            response = error
        with response:
            body = response.read()
            result = json.loads(body) if body and path != "/" else body
            return response.status, result, response.headers

    def test_static_page_health_and_auth_protection(self):
        code, body, headers = self.call("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b'lang="ru"', body)
        self.assertIn(b'id="root"', body)
        scripts = re.findall(rb'src="(/assets/[^"]+\.js)"', body)
        self.assertEqual(len(scripts), 1)
        with urlopen(self.origin + scripts[0].decode(), timeout=8) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get_content_type(), "text/javascript")
            self.assertGreater(len(response.read()), 10_000)
        self.assertIn("frame-ancestors", headers["Content-Security-Policy"])
        code, health, _ = self.call("GET", "/health")
        self.assertEqual((code, health["database"]), (200, "postgresql" if self.postgres else "sqlite"))
        for route in ("/stations", "/runs", RUN + "/series", "/views", "/auth/session"):
            self.assertEqual(self.call("GET", route)[0], 401)

    def test_session_and_no_access_default_after_registration(self):
        code, body, _ = self.call("GET", "/auth/session", role="pending")
        self.assertEqual((code, body["role"]), (200, "viewer"))
        self.assertIn("HttpOnly", self.accounts["pending"][2])
        self.assertIn("SameSite=Strict", self.accounts["pending"][2])
        self.assertEqual(self.call("GET", "/stations", role="pending")[1]["items"], [])
        self.assertEqual(self.call("GET", RUN + "/series", role="pending")[1]["items"], [])

    def test_demo_registration_grants_all_stations_without_changing_role(self):
        email = f"demo-{secrets.token_hex(6)}@qa.example"
        data = {"email": email, "password": secrets.token_urlsafe(18)}
        try:
            with patch.object(self.httpd, "auto_grant_all_stations", True):
                code, _, _ = self.call("POST", "/auth/register", data=data)
            self.assertEqual(code, 201)
            self.assertEqual(self.call("GET", "/stations")[0], 401)
            code, _, headers = self.call("POST", "/auth/login", data=data)
            self.assertEqual(code, 200)
            cookie = headers["Set-Cookie"]
            code, profile, _ = self.call("GET", "/auth/session", cookie=cookie)
            self.assertEqual((code, profile["role"]), (200, "viewer"))
            _, body, _ = self.call("GET", "/stations", cookie=cookie)
            self.assertEqual(len(body["items"]), 25)
        finally:
            with self.store.connect() as db:
                db.execute("DELETE FROM users WHERE email = ?", (email,))

    def test_auth_errors_and_logout(self):
        email, password, _ = self.accounts["viewer"]
        self.assertEqual(self.call("POST", "/auth/login", data={"email": email, "password": "x" * 14})[0], 401)
        self.assertEqual(self.call("POST", "/auth/register", data={"email": "invalid", "password": password})[0], 400)
        self.assertEqual(self.call("POST", "/auth/register", data={"email": email, "password": password})[0], 409)
        cookie = self.call("POST", "/auth/login", data={"email": email, "password": password})[2]["Set-Cookie"]
        self.assertEqual(self.call("POST", "/auth/logout", cookie=cookie)[0], 204)
        self.assertEqual(self.call("GET", "/auth/session", cookie=cookie)[0], 401)

    def test_perimeter_rejects_mixed_request_completely(self):
        self.assertEqual([row["id"] for row in self.call("GET", "/stations", role="viewer")[1]["items"]], [0, 4])
        for route in ("series", "backtest", "scenarios", "explanation"):
            code, body, _ = self.call("GET", RUN + "/" + route + "?station_ids=0,2", role="viewer")
            self.assertEqual(code, 403)
            self.assertEqual(list(body), ["error"])
        code, body, _ = self.call("GET", RUN + "/series?source=forecast", role="viewer")
        self.assertEqual(code, 200)
        self.assertEqual({row["station_id"] for row in body["items"]}, {0, 4})

    def test_release_and_network_forecast_with_comparable_actuals(self):
        code, listing, _ = self.call("GET", "/runs", role="analyst")
        self.assertEqual((code, listing["items"][0]["id"]), (200, "tft-2023-12-31"))
        _, forecast, _ = self.call("GET", RUN + "/series?source=forecast&include_context=1", role="analyst")
        items = forecast["items"]
        self.assertEqual((len(items), len(forecast["context"])), (175, 175))
        self.assertEqual(round(sum(row["value"] for row in items)), 10_155_030)
        self.assertEqual(round(sum(row["value"] - row["comparison_value"] for row in items)), 971_794)
        _, shifted, _ = self.call("GET", RUN + "/series?source=forecast&station_ids=0&comparison_mode=weekday", role="analyst")
        self.assertEqual(shifted["items"][0]["comparison_date"], "2023-01-02")
        self.assertEqual(previous_date(date(2024, 2, 29), "weekday"), "2023-03-02")
        self.assertIsNone(previous_date(date(2024, 2, 29), "calendar"))

    def test_series_units_intervals_actual_and_validation(self):
        _, fuel, _ = self.call("GET", RUN + "/series?station_ids=0&source=forecast&metric_id=sales_AI92", role="viewer")
        self.assertEqual(fuel["metric"][2], "л")
        self.assertTrue(all(row["p10"] <= row["value"] <= row["p90"] for row in fuel["items"]))
        _, recent, _ = self.call("GET", RUN + "/series?station_ids=0&source=actual&from=2023-12-25&to=2023-12-31", role="viewer")
        self.assertEqual(len(recent["items"]), 7)
        self.assertIsNone(recent["items"][0]["comparison_value"])
        for param in ("from=2024-02-30", "source=other", "scenario=missing", "metric_id=unknown", "station_ids=0,0",
                      "station_ids=0&station_ids=4", "comparison_mode=wrong", "from=2024-01-02&to=2024-01-01"):
            self.assertEqual(self.call("GET", RUN + "/series?" + param, role="viewer")[0], 400, param)
        self.assertEqual(self.call("GET", "/runs/unknown/series", role="viewer")[0], 404)

    def test_diagnostics_are_available_for_authorized_station(self):
        _, quality, _ = self.call("GET", RUN + "/backtest?station_ids=0", role="viewer")
        self.assertEqual((len(quality["items"]), len(quality["methods"]), len(quality["windows"])), (28, 4, 4))
        _, scenarios, _ = self.call("GET", RUN + "/scenarios?station_ids=0", role="viewer")
        self.assertEqual([row["scenario"] for row in scenarios["items"]], ["base", "low", "high"])
        self.assertEqual(len(scenarios["items"][0]["rates"]), 4)
        _, explanation, _ = self.call("GET", RUN + "/explanation?station_ids=0", role="viewer")
        self.assertEqual(len(explanation["items"][0]["attention"]), 28)

    def test_calendar_and_weekly_study_follow_the_selected_scope(self):
        code, result, _ = self.call("GET", RUN + "/series?source=forecast&station_ids=0", role="viewer")
        self.assertEqual(code, 200)
        self.assertEqual(result["calendar"]["2024-01-07"]["holiday"], "Рождество Христово")
        code, scoped, _ = self.call("GET", RUN + "/backtest?station_ids=0", role="viewer")
        self.assertEqual(code, 200)
        self.assertNotIn("weekly_study", scoped)
        code, network, _ = self.call("GET", RUN + "/backtest", role="analyst")
        self.assertEqual(code, 200)
        study = network["weekly_study"]
        self.assertEqual(len(study["origins"]), 26)
        self.assertEqual(study["scores"]["tft_calendar"]["holiday"]["days"], 5)

    def test_warehouse_keeps_one_daily_fact_per_category_and_forecast_versions(self):
        with self.store.connect() as db:
            row = db.one("""SELECT COUNT(*) AS count FROM sales_daily
                            WHERE station_id = 0 AND day = '2023-01-01'""")
            self.assertEqual(row["count"], 12)
            row = db.one("""SELECT COUNT(*) AS count FROM forecast_values
                            WHERE release_id = ? AND station_id = 0 AND day = '2024-01-01'
                            AND metric_id = 'sales_AI95'""", ("tft-2023-12-31",))
            self.assertEqual(row["count"], 3)
            row = db.one("SELECT payload FROM station_releases WHERE release_id = ? AND station_id = 0",
                         ("tft-2023-12-31",))
            self.assertEqual(set(json.loads(row["payload"])), {"baseline", "quality", "explanation"})

    def test_view_crud_validation_and_owner_isolation(self):
        settings = {"run_id": "tft-2023-12-31", "metric_id": "total_revenue", "station_ids": [0, 4],
                    "source": "forecast", "comparison_mode": "weekday", "scenario": "base",
                    "from": "2024-01-01", "to": "2024-01-07"}
        data = {"name": "Мой январский срез", "settings": settings}
        self.assertEqual(self.call("POST", "/views", data={**data, "name": ""}, role="viewer")[0], 400)
        self.assertEqual(self.call("POST", "/views", data={**data, "settings": {**settings, "station_ids": [0, 2]}},
                                   role="viewer")[0], 403)
        code, result, _ = self.call("POST", "/views", data=data, role="viewer")
        self.assertEqual(code, 201)
        route = "/views/" + result["id"]
        self.assertEqual(self.call("GET", route, role="viewer")[1]["settings"], settings)
        self.assertEqual(len(self.call("GET", "/views", role="viewer")[1]["items"]), 1)
        for method in ("GET", "PATCH", "DELETE"):
            self.assertEqual(self.call(method, route, data=data if method == "PATCH" else None, role="analyst")[0], 404)
        self.assertEqual(self.call("PATCH", route, data={**data, "name": "Новый заголовок"}, role="viewer")[0], 200)
        self.assertEqual(self.call("GET", route, role="viewer")[1]["name"], "Новый заголовок")
        self.assertEqual(self.call("DELETE", route, role="viewer")[0], 204)
        self.assertEqual(self.call("GET", route, role="viewer")[0], 404)

    def test_origin_allowlist_and_controlled_server_error(self):
        code, _, headers = self.call("OPTIONS", "/stations", origin=self.origin)
        self.assertEqual((code, headers["Access-Control-Allow-Origin"]), (204, self.origin))
        code, _, headers = self.call("GET", "/stations", role="viewer", origin="http://other.example")
        self.assertEqual(code, 403)
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))
        with patch.object(self.store, "connect", side_effect=RuntimeError("diagnostic only")):
            code, body, headers = self.call("GET", "/health")
            self.assertEqual((code, body["error"]["code"]), (500, "server"))
            self.assertNotIn("diagnostic", body["error"]["message"])
            self.assertIsNotNone(headers.get("X-Request-ID"))


class BrowserOriginsTest(unittest.TestCase):
    def test_configured_loopback_origin_keeps_public_port_for_both_names(self):
        local_origins = {"http://127.0.0.1:8765", "http://localhost:8765"}
        for origin in local_origins:
            with self.subTest(origin=origin):
                self.assertEqual(browser_origins(origin, port=8080), local_origins)
        self.assertEqual(browser_origins(None, port=8765), local_origins)

    def test_configured_public_origin_is_matched_exactly(self):
        for origin in ("https://sales.example", "http://localhost.example:8765"):
            with self.subTest(origin=origin):
                self.assertEqual(browser_origins(origin, port=8765), {origin})


class ProductionCalendarTest(unittest.TestCase):
    def test_transfers_working_saturdays_and_leap_day(self):
        _, rows = expand_calendar()
        by_day = {row["date"]: row["kind"] for row in rows}
        self.assertEqual(len(rows), 731)
        self.assertEqual(by_day["2023-02-24"], "transferred_off")
        self.assertEqual(by_day["2023-11-06"], "transferred_off")
        self.assertEqual(by_day["2024-02-29"], "workday")
        self.assertEqual(by_day["2024-04-27"], "working_weekend")
        self.assertEqual(by_day["2024-04-29"], "transferred_off")
        features = {row["date"]: row for row in holiday_features(rows)}
        self.assertEqual(features["2023-11-03"]["days_before_holiday_block"], 1)
        self.assertEqual(features["2023-11-06"]["holiday_block_day"], 3)
        self.assertEqual(features["2023-11-07"]["days_after_holiday_block"], 1)


if __name__ == "__main__":
    unittest.main()
