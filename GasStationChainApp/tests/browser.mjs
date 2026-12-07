import assert from "node:assert/strict";
import {spawn, spawnSync} from "node:child_process";
import {setTimeout as sleep} from "node:timers/promises";
import {mkdir, mkdtemp, readFile, writeFile} from "node:fs/promises";
import {resolve, join} from "node:path";

const root = resolve(".");
const runtime = join(root, ".runtime");
const url = process.env.AZS_BROWSER_URL || "http://127.0.0.1:8765";
const email = process.env.AZS_BROWSER_EMAIL;
const password = process.env.AZS_BROWSER_PASSWORD;
const chrome = process.env.CHROME_PATH || (process.platform === "win32"
  ? "C:/Program Files/Google/Chrome/Application/chrome.exe" : "google-chrome");
assert(email && password, "Provide a test account with access to all 25 stations");
await mkdir(runtime, {recursive: true});
const profile = await mkdtemp(join(runtime, "chrome-"));
const dest = join(root, "docs", "screenshots");
await mkdir(dest, {recursive: true});
const flags = ["--headless", "--disable-gpu", "--disable-background-networking", "--no-first-run",
  "--no-default-browser-check", "--remote-debugging-port=0", "--window-size=1440,950",
  "--user-data-dir=" + profile, "about:blank"];
if (process.env.AZS_CHROME_NO_SANDBOX === "1") flags.unshift("--no-sandbox");
const browser = spawn(chrome, flags, {stdio: "ignore", windowsHide: true});
let ws, sequence = 0;
const pending = new Map();
const exceptions = [];

async function until(callback, message) {
  for (let attempt = 0; attempt < 100; attempt++) {
    const result = await callback();
    if (result) return result;
    await sleep(75);
  }
  throw new Error(message);
}

function cdp(method, params = {}) {
  return new Promise((fulfill, reject) => {
    const id = ++sequence;
    pending.set(id, {fulfill, reject});
    ws.send(JSON.stringify({id, method, params}));
  });
}

async function evaluate(expression) {
  const result = await cdp("Runtime.evaluate", {expression, awaitPromise: true, returnByValue: true});
  if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
  return result.result.value;
}

const testUi = (expression, message) => until(() => evaluate(expression), message);
const click = id => evaluate("document.getElementById(" + JSON.stringify(id) + ").click()");
const text = selector => evaluate("document.querySelector(" + JSON.stringify(selector) + ")?.textContent");
const ready = () => testUi("document.getElementById('export')?.disabled === false", "Forecast was not rendered");
const trigger = (id, value) => evaluate(`(() => {
  const element = document.getElementById(${JSON.stringify(id)});
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(element), "value").set.call(element, ${JSON.stringify(value)});
  element.dispatchEvent(new Event("input", {bubbles: true}));
  element.dispatchEvent(new Event("change", {bubbles: true}));
})()`);

async function checkStationPicker() {
  await click("station-summary");
  assert.deepEqual(await evaluate(`[...document.querySelectorAll("#station-picker .presets button")]
    .map(button => button.id)`), ["pick-all", "pick-none"]);
  const rows = await evaluate(`[...document.querySelectorAll("#station-list label")].map(row => {
    const [station, type, checkbox] = [...row.children].map(child => child.getBoundingClientRect());
    return {
      name: row.firstElementChild.textContent,
      width: checkbox.width,
      ordered: row.lastElementChild.type === "checkbox" && station.right < type.left && type.right < checkbox.left,
      contained: checkbox.right <= row.getBoundingClientRect().right + 1,
    };
  })`);
  assert(rows.length > 0, "Station picker is empty");
  for (const {name, width, ordered, contained} of rows) {
    assert(width >= 12 && width <= 20, "Station checkbox stretched: " + name + " (" + width + " px)");
    assert(ordered && contained, "Checkbox must be the rightmost control: " + name);
  }
  const first = 'document.querySelector("#station-list label")';
  const checked = await evaluate(first + ".lastElementChild.checked");
  await evaluate(first + ".firstElementChild.click()");
  await testUi(first + ".lastElementChild.checked !== " + checked, "Station name click did not toggle its checkbox");
  await evaluate(first + ".firstElementChild.click()");
  await testUi(first + ".lastElementChild.checked === " + checked, "Second station name click did not restore its checkbox");
  await ready();
  await click("station-summary");
}

async function selectStations(ids) {
  await click("station-summary");
  await click("pick-none");
  await testUi('document.querySelectorAll("#station-list input:checked").length === 0', "Failed to clear stations");
  for (const id of ids) {
    const station = `document.querySelector('#station-list input[value="${id}"]')`;
    await evaluate(station + ".click()");
    await testUi(station + ".checked", "Failed to select station " + id);
  }
  assert.deepEqual(await evaluate(`[...document.querySelectorAll("#station-list input:checked")]
    .map(input => Number(input.value))`), ids);
  await ready();
  await click("station-summary");
}

async function shot(filename) {
  if (process.env.AZS_BROWSER_SCREENSHOTS === "0") return;
  await sleep(150);
  const capture = await cdp("Page.captureScreenshot", {format: "png"});
  await writeFile(join(dest, filename), Buffer.from(capture.data, "base64"));
}

async function measureScope(id, values, initial) {
  return evaluate(`(async () => {
    const filter = document.getElementById(${JSON.stringify(id)});
    const button = document.getElementById("export");
    const sample = [];
    for (const value of ${JSON.stringify([values[0], ...Array.from({length: 20}, (_, i) => values[(i + 1) % 2]), initial])}) {
      if (filter.value === value) continue;
      const started = performance.now();
      filter.value = value;
      filter.dispatchEvent(new Event("change", {bubbles: true}));
      await new Promise(resolve => requestAnimationFrame(resolve));
      while (button.disabled && performance.now() - started < 4000) {
        await new Promise(resolve => requestAnimationFrame(resolve));
      }
      if (button.disabled) throw new Error("Filter did not finish during performance test");
      sample.push(performance.now() - started);
    }
    const times = sample.slice(1, 21).sort((left, right) => left - right);
    return {count: times.length, p95: Math.round(times[Math.ceil(.95 * times.length) - 1])};
  })()`);
}

try {
  const active = await until(() => readFile(join(profile, "DevToolsActivePort"), "utf8").catch(() => ""), "Chrome did not start");
  const port = active.split(/\r?\n/)[0];
  const targets = await (await fetch("http://127.0.0.1:" + port + "/json/list")).json();
  ws = new WebSocket(targets.find(item => item.type === "page").webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener("open", resolve, {once: true});
    ws.addEventListener("error", reject, {once: true});
  });
  ws.addEventListener("message", event => {
    const response = JSON.parse(event.data);
    if (response.method === "Runtime.exceptionThrown") exceptions.push(response.params.exceptionDetails.text);
    if (response.id) {
      const waiter = pending.get(response.id);
      if (!waiter) return;
      pending.delete(response.id);
      if (response.error) waiter.reject(new Error(response.error.message));
      else waiter.fulfill(response.result);
    }
  });
  await cdp("Runtime.enable");
  await cdp("Page.enable");
  await cdp("Emulation.setDeviceMetricsOverride", {width: 1440, height: 950, deviceScaleFactor: 1, mobile: false});
  await cdp("Page.navigate", {url});
  await testUi("document.getElementById('login')?.hidden === false", "Sign-in form was not shown");
  assert(await evaluate("document.querySelector('#root #login') !== null"), "React root did not render the sign-in form");
  await evaluate(`document.getElementById('email').value=${JSON.stringify(email)};
    document.getElementById('password').value=${JSON.stringify(password)};
    document.getElementById('auth-form').requestSubmit()`);
  await ready();
  assert.match(await text(".kpi strong"), /10\s*155\s*030/);
  await checkStationPicker();
  const filters = await measureScope("metric", ["total_fuel_sales", "total_revenue"], "total_revenue");
  const scenarios = await measureScope("scenario", ["high", "base"], "base");
  assert.equal(filters.count, 20);
  assert.equal(scenarios.count, 20);
  await trigger("comparison", "weekday");
  await ready();
  assert.match(await text(".kpi:nth-child(2) strong"), /10,74%/);
  await trigger("comparison", "calendar");
  await ready();
  assert.match(await text(".kpi:nth-child(2) strong"), /10,58%/);
  await selectStations([0, 2, 4]);
  assert.match(await text(".kpi strong"), /1\s*409\s*068/);
  assert.equal(await evaluate("document.querySelector('.grid > section:last-child tbody').rows.length"), 3);
  const seriesButtons = 'document.querySelectorAll("#content .chart .legend button")';
  const showIndividual = 'document.querySelector("#content .heading input[type=checkbox]")';
  await evaluate(showIndividual + ".click()");
  await testUi(`[...${seriesButtons}].map(button => button.textContent.trim()).join(",") === "АЗС 001,АЗС 003,АЗС 005"`,
    "Individual stations were not rendered by React");
  await evaluate(showIndividual + ".click()");
  await testUi(`[...${seriesButtons}].some(button => button.textContent.includes("Недельная база"))`, "Weekly baseline not rendered");
  await evaluate(`document.querySelector("#content canvas").dispatchEvent(new KeyboardEvent("keydown", {bubbles: true, key: "End"}))`);
  await testUi(`document.querySelector("#content .chart-output").textContent.includes("07.01.2024")`, "Chart date selection did not render");
  assert.match(await text("#content .chart-output"), /Рождество Христово/);
  assert.match(await text("#content .calendar-key"), /Праздники/);
  await shot("desktop.png");

  const downloads = join(profile, "downloads");
  await mkdir(downloads);
  await cdp("Page.setDownloadBehavior", {behavior: "allow", downloadPath: downloads});
  await click("export");
  const csv = await until(() => readFile(join(downloads, "sales-tft-2023-12-31.csv")).catch(() => null), "CSV not downloaded");
  assert.equal(csv.subarray(0, 3).toString("hex"), "efbbbf");
  assert.equal(csv.toString().trim().split(/\r?\n/).length, 22);

  await click("save");
  await evaluate("document.getElementById('save-name').value='Проверка браузера'; document.getElementById('save-form').requestSubmit()");
  await testUi("document.getElementById('saved').options.length === 2", "Saved view not persisted");
  await selectStations([1, 3]);
  assert.equal(await evaluate("document.querySelector('.grid > section:last-child tbody').rows.length"), 2);
  await click("apply-view");
  await testUi(`[...document.querySelectorAll("#station-list input:checked")].map(input => input.value).join(",") === "0,2,4"`,
    "Opening a saved slice did not restore its stations");
  await ready();
  await click("save");
  await evaluate("document.getElementById('save-name').value='Обновлённый срез'; document.getElementById('replace-view').checked=true;" +
    "document.getElementById('save-form').requestSubmit()");
  await testUi("document.getElementById('saved').options[1]?.text === 'Обновлённый срез'", "Saved view not updated");
  await click("nav-quality");
  await click("pick-all");
  await testUi("document.querySelector('#content .notice')?.textContent.includes('8,34%')", "Incorrect WAPE");
  await testUi("document.getElementById('study-days') !== null", "Weekly study not rendered");
  await trigger("study-days", "holiday");
  await testUi("document.querySelector('#study-days').closest('section').querySelector('tbody tr td:nth-child(2)').textContent === '5'",
    "Holiday WAPE did not switch to the five holiday-block days");
  await click("nav-factors");
  await testUi("document.querySelector('#content tbody')?.rows.length === 3", "Scenarios not rendered");
  await testUi("document.getElementById('content').textContent.includes('Внимание к истории')", "Missing TFT explanation");
  await click("nav-forecast");
  await selectStations([0, 2, 4]);
  await trigger("source", "actual");
  await ready();
  await trigger("from", "2023-12-31");
  await trigger("to", "2023-12-25");
  await testUi("document.getElementById('status').textContent.includes('Проверьте даты')", "Invalid date range was accepted");
  assert(await evaluate("document.getElementById('export').disabled"));
  await trigger("source", "forecast");
  await ready();

  await cdp("Network.enable");
  const network = {latency: 0, downloadThroughput: -1, uploadThroughput: -1};
  await cdp("Network.emulateNetworkConditions", {...network, offline: true});
  await trigger("metric", "total_fuel_sales");
  await testUi("document.getElementById('status').textContent.includes('Нет связи')", "Network error not shown");
  assert(await evaluate("document.getElementById('export').disabled"));
  await cdp("Network.emulateNetworkConditions", {...network, offline: false});
  await click("retry");
  await ready();
  await trigger("metric", "total_revenue");
  await ready();

  for (const width of [768, 390]) {
    await cdp("Emulation.setDeviceMetricsOverride", {width, height: 900, deviceScaleFactor: 1, mobile: width === 390});
    assert(await evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1 && innerWidth <= " +
      (width + 1)), "Horizontal page overflow at " + width);
    await checkStationPicker();
  }
  await shot("mobile.png");
  if (process.env.AZS_BROWSER_CHECK_SCOPE === "1") {
    const change = spawnSync(process.env.PYTHON || "python",
      ["-B", "-m", "server.app", "--grant", email, "--stations", "0,4", "--role", "viewer"],
      {windowsHide: true, encoding: "utf8"});
    assert.equal(change.status, 0, change.stderr);
    await trigger("metric", "total_fuel_sales");
    await testUi("document.getElementById('status').textContent.includes('Список доступных АЗС обновлён')",
      "Station scope was not refreshed after a 403");
    assert(await evaluate("document.getElementById('export').disabled"));
    assert.equal(await evaluate("document.querySelectorAll('#station-list input').length"), 2);
    await click("retry");
    await ready();
    assert.equal(await evaluate("document.querySelector('.grid > section:last-child tbody').rows.length"), 2);
  }
  await click("logout");
  await testUi("document.getElementById('login')?.hidden === false && !document.querySelector('#content canvas')",
    "Private data was not cleared after logout");
  assert.deepEqual(exceptions, []);
  console.log("Browser checks passed: login, YoY modes, 3 stations, CSV, saved-view writes, WAPE, scenarios, date validation, offline/retry, 390/768/1440 and logout.");
  console.log("Local PostgreSQL API and render P95 after warmup, 20 changes each: metric " + filters.p95 + " ms; scenario " + scenarios.p95 + " ms.");
} finally {
  ws?.close();
  browser.kill();
}
