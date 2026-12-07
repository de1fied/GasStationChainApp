"""Local HTTP server, station access middleware and account administration."""
import argparse
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
import uuid
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from .domain import Problem, backtest, bad, metric_for, parse_day, plans, previous_date, query_values, scope, series
from .store import ROOT, Store, config, pack, release_rows, station_rows
from .warehouse import hydrate_release

COOKIE = "azs_session"
TTL = 8 * 60 * 60
API = "/api/v1"
WEB_ROOT = ROOT / "frontend/dist"
WEB_ASSET = re.compile(r"/assets/[a-zA-Z0-9_-]+\.(js|css)")
WEB_TYPES = {"js": "text/javascript; charset=utf-8", "css": "text/css; charset=utf-8"}
RUN_ROUTE = re.compile(r"/runs/([a-z0-9-]{1,50})/(series|backtest|scenarios|explanation)")
VIEW_ROUTE = re.compile(r"/views/([a-f0-9]{32})")
EMAIL = re.compile(r"[^\s@]{1,80}@[^\s@]{1,150}\.[a-zA-Z0-9]{2,24}")
LOG = logging.getLogger("azs")


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def password_hash(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    hashed = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return salt.hex() + ":" + hashed.hex()


def session_cookie(token, secure, age=TTL):
    return f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}" + ("; Secure" if secure else "")


def credentials(body):
    email = body.get("email")
    password = body.get("password")
    if not isinstance(email, str) or not EMAIL.fullmatch(email.strip()):
        raise bad("Введите корректный email.", "email")
    if not isinstance(password, str) or not 12 <= len(password) <= 128:
        raise bad("Пароль должен содержать от 12 до 128 символов.", "password")
    return email.strip().lower(), password


def manifest_for(db, release_id):
    row = db.one("SELECT manifest FROM releases WHERE id = ?", (release_id,))
    if row is None:
        raise missing("Выпуск не найден.")
    return json.loads(row["manifest"])


def missing(message="Запрошенный объект не найден."):
    return Problem(404, "not_found", message)


def require_user(db, token, mock):
    if mock:
        return {"id": "mock", "email": "demo@azs.example", "role": "analyst"}
    user = db.one("""SELECT u.id, u.email, u.role FROM users u JOIN sessions s ON s.user_id = u.id
                     WHERE s.digest = ? AND s.expires_at > ?""", (digest(token), int(time.time()))) if token else None
    if not user:
        raise Problem(401, "authentication", "Войдите в приложение.")
    return user


def view_settings(body, db, allowed):
    name, settings = body.get("name"), body.get("settings")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
        raise bad("Введите название от 1 до 80 символов.", "name")
    if not isinstance(settings, dict):
        raise bad("Укажите настройки среза.", "settings")
    station_ids = scope(settings.get("station_ids"), allowed, default_all=False)
    run = settings.get("run_id")
    if not isinstance(run, str):
        raise bad("Выберите выпуск.", "run_id")
    manifest = manifest_for(db, run)
    metric_for(manifest, settings.get("metric_id"))
    clean = {"run_id": run, "metric_id": settings["metric_id"], "station_ids": station_ids}
    enum = {"source": ("forecast", "actual"), "comparison_mode": ("calendar", "weekday"),
            "scenario": ("base", "low", "high")}
    for key, choices in enum.items():
        value = settings.get(key)
        if value not in choices:
            raise bad("Выберите допустимое значение.", key)
        clean[key] = value
    start = parse_day(settings.get("from"), "from")
    end = parse_day(settings.get("to"), "to")
    valid_range = manifest["historyDates"] if clean["source"] == "actual" else manifest["forecastDates"]
    if not valid_range[0] <= start.isoformat() <= end.isoformat() <= valid_range[-1]:
        raise bad("Период не входит в доступные даты выпуска.", "to")
    if clean["source"] == "forecast" and (start.isoformat(), end.isoformat()) != (valid_range[0], valid_range[-1]):
        raise bad("Сохраните срез для полного прогнозного горизонта.", "to")
    return name.strip(), {**clean, "from": start.isoformat(), "to": end.isoformat()}


def decode_view(row):
    return {**row, "settings": json.loads(row["settings"])}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.handle_request("GET")

    def do_POST(self):
        self.handle_request("POST")

    def do_PATCH(self):
        self.handle_request("PATCH")

    def do_DELETE(self):
        self.handle_request("DELETE")

    def do_OPTIONS(self):
        self.handle_request("OPTIONS")

    def log_message(self, *args):
        pass

    def token(self):
        try:
            cookies = SimpleCookie(self.headers.get("Cookie", ""))
            return cookies[COOKIE].value if COOKIE in cookies else ""
        except CookieError:
            return ""

    def body(self):
        if self.headers.get_content_type() != "application/json":
            raise Problem(415, "media_type", "Ожидается JSON.")
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as error:
            raise bad("Недопустимая длина запроса.", "body") from error
        if not 0 < length <= 16_384:
            raise Problem(413, "size", "Недопустимый размер запроса.")
        try:
            value = json.loads(self.rfile.read(length))
        except (ValueError, UnicodeError, RecursionError) as error:
            raise bad("Некорректный JSON.", "body") from error
        if not isinstance(value, dict):
            raise bad("Ожидается JSON-объект.", "body")
        return value

    def respond(self, status, value=None, headers=None, content_type="application/json; charset=utf-8"):
        payload = value if isinstance(value, bytes) else pack(value).encode() if value is not None else b""
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Request-ID", self.request_id)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        origin = self.headers.get("Origin")
        if origin and origin in self.server.origins:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Credentials", "true")
            self.send_header("Vary", "Origin")
        for key, val in (headers or {}).items():
            self.send_header(key, val)
        self.end_headers()
        if payload:
            self.wfile.write(payload)

    def handle_request(self, method):
        self.request_id = uuid.uuid4().hex[:12]
        started = time.monotonic()
        path = urlsplit(self.path)
        status = 500
        value, headers = None, None
        content_type = "application/json; charset=utf-8"
        try:
            if path.path.startswith(API + "/"):
                origin = self.headers.get("Origin")
                if origin and origin not in self.server.origins:
                    raise Problem(403, "origin", "Этот адрес приложения не разрешён.")
                if method == "OPTIONS":
                    status = 204
                    headers = {"Access-Control-Allow-Methods": "GET, POST, PATCH, DELETE, OPTIONS",
                               "Access-Control-Allow-Headers": "Content-Type"}
                else:
                    status, value, headers = self.dispatch(method, path.path[len(API):], query_values(path.query))
            elif method == "GET" and path.path == "/":
                index = WEB_ROOT / "index.html"
                if not index.is_file():
                    raise Problem(503, "frontend_build", "Соберите интерфейс командой npm run build.")
                value = index.read_bytes()
                content_type = "text/html; charset=utf-8"
                status = 200
            elif method == "GET" and (asset := WEB_ASSET.fullmatch(path.path)):
                file = WEB_ROOT / path.path.lstrip("/")
                if not file.is_file():
                    raise missing()
                value = file.read_bytes()
                content_type = WEB_TYPES[asset[1]]
                status = 200
            elif method == "GET" and path.path == "/favicon.ico":
                status = 204
            else:
                raise missing()
        except Problem as error:
            status = error.status
            problem = {"code": error.code, "message": str(error)}
            if error.field:
                problem["field"] = error.field
            value = {"error": problem}
        except ConnectionError:
            status = 499
        except Exception as error:
            status, content_type = 500, "application/json; charset=utf-8"
            value = {"error": {"code": "server", "message": "Ошибка сервера. Повторите запрос."}}
            LOG.error("request %s failed with %s", self.request_id, type(error).__name__)
        try:
            if status != 499:
                self.respond(status, value, headers, content_type)
        except ConnectionError:
            status = 499
        finally:
            LOG.info(pack({"id": self.request_id, "method": method,
                           "route": path.path[:150], "status": status,
                           "ms": round((time.monotonic() - started) * 1000, 1)}))

    def dispatch(self, method, path, query):
        if method == "GET" and path == "/health":
            with self.server.store.connect() as db:
                db.one("SELECT 1 AS ready")
            return 200, {"status": "ok", "database": self.server.database}, None
        with self.server.store.connect() as db:
            if method == "POST" and path in ("/auth/register", "/auth/login"):
                return self.authenticate(db, path)
            user = require_user(db, self.token(), self.server.mock)
            user_id = user["id"]
            if method == "POST" and path == "/auth/logout":
                db.execute("DELETE FROM sessions WHERE digest = ?", (digest(self.token()),))
                return 204, None, {"Set-Cookie": session_cookie("", self.server.secure, age=0)}
            if method == "GET" and path == "/auth/session":
                return 200, {**user, "mock": self.server.mock}, None
            stations = station_rows(db, user_id)
            allowed = {row["id"] for row in stations}
            if method == "GET" and path == "/stations":
                return 200, {"items": stations}, None
            if method == "GET" and path == "/runs":
                rows = db.all("SELECT manifest FROM releases ORDER BY as_of DESC")
                return 200, {"items": [json.loads(row["manifest"]) for row in rows]}, None
            if method == "GET" and (match := RUN_ROUTE.fullmatch(path)):
                release_id, action = match.groups()
                manifest = manifest_for(db, release_id)
                station_ids = scope(query.get("station_ids"), allowed)
                bundle = release_rows(db, release_id, station_ids)
                if action == "explanation":
                    return 200, {"items": [row["explanation"] for row in bundle.values() if row["explanation"]],
                                 "labels": manifest["labels"]}, None
                metric_index, metric = metric_for(manifest, query.get("metric_id", "total_revenue"))
                days = None
                if action == "backtest":
                    days = manifest["qualityDates"]
                elif action == "series" and query.get("source") in ("forecast", "baseline"):
                    days = manifest["historyDates"][-7:] + [
                        previous_date(parse_day(day, "date"), query.get("comparison_mode", "calendar"))
                        for day in manifest["forecastDates"]
                    ]
                hydrate_release(db, release_id, manifest, bundle, action, days)
                if action == "series":
                    response = series(manifest, bundle, query, metric_index)
                    chart_days = response["dates"] + [row["date"] for row in response["context"]]
                    if chart_days:
                        rows = db.all("""SELECT day, kind, holiday FROM calendar_days
                                         WHERE version_id = (SELECT calendar_version FROM releases WHERE id = ?)
                                           AND day BETWEEN ? AND ?""", (release_id, min(chart_days), max(chart_days)))
                        response["calendar"] = {str(row["day"]): {"kind": row["kind"], "holiday": row["holiday"]}
                                                for row in rows}
                elif action == "backtest":
                    response = backtest(manifest, bundle, metric_index)
                    if release_id == "tft-2023-12-31" and station_ids == list(range(25)) and self.server.weekly_study:
                        study = self.server.weekly_study
                        response["weekly_study"] = {
                            "origins": study["origins"], "train_until": study["train_until"],
                            "scores": {name: {
                                cohort: {"days": group["days"], **{
                                    level: group[level][metric[0]] for level in ("station_day", "network_day")
                                }} for cohort, group in scores.items()
                            } for name, scores in study["scores"].items()}
                        }
                else:
                    response = plans(manifest, bundle, metric_index)
                return 200, {**response, "run_id": release_id, "metric": metric}, None
            if path == "/views" or VIEW_ROUTE.fullmatch(path):
                return self.views(db, method, path, user_id, allowed)
            raise missing()

    def authenticate(self, db, path):
        if self.server.mock:
            raise Problem(403, "mock", "Демо использует синтетическую учётную запись.")
        email, password = credentials(self.body())
        if path.endswith("/register"):
            user_id = uuid.uuid4().hex
            inserted = db.execute("""INSERT INTO users VALUES (?, ?, ?, 'viewer')
                                     ON CONFLICT (email) DO NOTHING""",
                                  (user_id, email, password_hash(password))).rowcount
            if inserted != 1:
                raise Problem(409, "account_exists", "Учётная запись уже существует.")
            if self.server.auto_grant_all_stations:
                db.execute("INSERT INTO station_access (user_id, station_id) SELECT ?, id FROM stations", (user_id,))
                message = "Учётная запись создана. Войдите, чтобы открыть прогноз по всем АЗС."
            else:
                message = "Учётная запись создана. Войдите и запросите доступ к АЗС."
            return 201, {"message": message}, None
        user = db.one("SELECT id, password_hash FROM users WHERE email = ?", (email,))
        stored = user["password_hash"] if user else self.server.dummy_hash
        salt = bytes.fromhex(stored.split(":")[0])
        if not hmac.compare_digest(password_hash(password, salt), stored) or user is None:
            raise Problem(401, "credentials", "Неверный email или пароль.")
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        db.execute("DELETE FROM sessions WHERE expires_at <= ? OR digest = ?", (now, digest(self.token())))
        db.execute("INSERT INTO sessions VALUES (?, ?, ?)", (digest(token), user["id"], now + TTL))
        return 200, {"message": "Вход выполнен."}, {"Set-Cookie": session_cookie(token, self.server.secure)}

    def views(self, db, method, path, owner, allowed):
        columns = "id, name, settings, updated_at"
        if path == "/views":
            if method == "GET":
                rows = db.all(f"SELECT {columns} FROM saved_views WHERE owner_id = ? ORDER BY updated_at DESC, id", (owner,))
                views = [decode_view(row) for row in rows]
                return 200, {"items": [view for view in views if set(view["settings"]["station_ids"]) <= allowed]}, None
            if method == "POST":
                name, settings = view_settings(self.body(), db, allowed)
                key, now = uuid.uuid4().hex, int(time.time())
                db.execute("INSERT INTO saved_views VALUES (?, ?, ?, ?, ?)", (key, owner, name, pack(settings), now))
                return 201, {"id": key, "name": name, "settings": settings, "updated_at": now}, None
        else:
            key = VIEW_ROUTE.fullmatch(path)[1]
            row = db.one(f"SELECT {columns} FROM saved_views WHERE id = ? AND owner_id = ?", (key, owner))
            if row is None:
                raise missing("Сохранённый срез не найден.")
            if method == "DELETE":
                db.execute("DELETE FROM saved_views WHERE id = ? AND owner_id = ?", (key, owner))
                return 204, None, None
            if method == "GET":
                view = decode_view(row)
                scope(view["settings"]["station_ids"], allowed, default_all=False)
                return 200, view, None
            if method == "PATCH":
                name, settings = view_settings(self.body(), db, allowed)
                now = int(time.time())
                changed = db.execute("""UPDATE saved_views SET name = ?, settings = ?, updated_at = ?
                                        WHERE id = ? AND owner_id = ?""", (name, pack(settings), now, key, owner))
                if changed.rowcount != 1:
                    raise missing("Сохранённый срез не найден.")
                return 200, {"id": key, "name": name, "settings": settings, "updated_at": now}, None
        raise Problem(405, "method", "Метод запроса не поддерживается.")


def browser_origins(origin: str | None, port: int) -> set[str]:
    """Allow both loopback names on the configured local HTTP port."""
    loopback_hosts = ("127.0.0.1", "localhost")
    if not origin:
        return {f"http://{host}:{port}" for host in loopback_hosts}
    local = re.fullmatch(r"http://(?:127\.0\.0\.1|localhost)(:[0-9]+)?", origin)
    if local:
        suffix = local.group(1) or ""
        return {f"http://{host}{suffix}" for host in loopback_hosts}
    return {origin}


def create_server(store, address=("127.0.0.1", 8765), origin=None, secure=False, mock=False,
                  *, auto_grant_all_stations=False):
    if mock and (address[0] != "127.0.0.1" or not store.sqlite_path):
        raise ValueError("Mock mode requires loopback and an isolated SQLite store")
    store.initialize()
    if mock:
        with store.connect() as db:
            db.execute("INSERT INTO users VALUES ('mock', 'demo@azs.example', '', 'analyst') ON CONFLICT (id) DO NOTHING")
            db.execute("""INSERT INTO station_access SELECT 'mock', id FROM stations WHERE id >= 0
                          ON CONFLICT (user_id, station_id) DO NOTHING""")
    server = ThreadingHTTPServer(address, Handler)
    server.store, server.secure, server.mock = store, secure, mock
    server.auto_grant_all_stations = auto_grant_all_stations
    server.origins = browser_origins(origin, server.server_port)
    study = ROOT / "data/weekly_experiment.json"
    server.weekly_study = json.loads(study.read_text(encoding="utf-8")) if study.is_file() else None
    server.database = "sqlite" if store.sqlite_path else "postgresql"
    server.dummy_hash = password_hash(secrets.token_hex(32))
    return server


def grant(store, email, ids, role):
    store.initialize()
    with store.connect() as db:
        user = db.one("SELECT id FROM users WHERE email = ?", (email.lower(),))
        if not user:
            raise ValueError("Register this account before granting station access.")
        all_ids = {row["id"] for row in db.all("SELECT id FROM stations")}
        permitted = scope(None if ids == "all" else ids, all_ids)
        db.execute("UPDATE users SET role = ? WHERE id = ?", (role, user["id"]))
        db.execute("DELETE FROM station_access WHERE user_id = ?", (user["id"],))
        for sid in permitted:
            db.execute("INSERT INTO station_access VALUES (?, ?)", (user["id"], sid))
    return len(permitted)


def main():
    settings = config()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--origin", help="Разрешённый origin браузера для локальной разработки")
    parser.add_argument("--grant", metavar="EMAIL")
    parser.add_argument("--stations", default="all")
    parser.add_argument("--role", choices=("viewer", "analyst"), default="analyst")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    store = Store(ROOT / ".runtime/mock.sqlite3" if args.mock else None, settings)
    if args.grant:
        print(f"Granted {grant(store, args.grant, args.stations, args.role)} stations")
        return
    port = args.port if args.port is not None else int(settings.get("APP_PORT", "8765"))
    bind = "127.0.0.1" if args.mock else settings.get("APP_BIND", "127.0.0.1")
    origin = args.origin or (None if args.mock or args.port is not None else settings.get("APP_ORIGIN"))
    secure = not args.mock and settings.get("APP_COOKIE_SECURE") == "1"
    with create_server(store, (bind, port), origin, secure, args.mock,
                       auto_grant_all_stations=settings.get("APP_AUTO_GRANT_ALL_STATIONS") == "1") as server:
        print(f"Local http://127.0.0.1:{server.server_port} ({server.database})", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
