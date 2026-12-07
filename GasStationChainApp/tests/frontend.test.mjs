import assert from "node:assert/strict";
import {test} from "node:test";
import {accuracy, exportCsv, latestRequest, sortStations, summarize} from "../frontend/analytics.js";

test("partially covered YoY uses the same station-day pairs for both sums", () => {
  const rows = [
    {value: 100, comparison_value: 90}, {value: 200, comparison_value: 180},
    {value: 300, comparison_value: 280}, {value: 900, comparison_value: null},
  ];
  const result = summarize(rows);
  assert.deepEqual(result, {total: 1500, current: 600, base: 550, delta: 50,
    percent: 100 * 50 / 550, matched: 3, requested: 4});
});

test("missing prior actual and observed zero lead to distinct results", () => {
  assert.deepEqual(summarize([{value: 15, comparison_value: null}]),
    {total: 15, current: null, base: null, delta: null, percent: null, matched: 0, requested: 1});
  assert.deepEqual(summarize([{value: 15, comparison_value: 0}]),
    {total: 15, current: 15, base: 0, delta: 15, percent: null, matched: 1, requested: 1});
});

test("an old response cannot replace the new slice after a rapid filter change", async () => {
  const gate = latestRequest();
  let shown;
  let completeOld;
  const old = gate.start();
  const pending = new Promise(resolve => { completeOld = resolve; }).then(() => {
    if (old.isCurrent()) shown = "old";
  });
  const current = gate.start();
  if (current.isCurrent()) shown = "current";
  completeOld();
  await pending;
  assert.equal(shown, "current");
  assert.equal(old.signal.aborted, true);
  gate.cancel();
  assert.equal(current.isCurrent(), false);
});

test("CSV has 21 observations, a BOM and on-row comparison provenance", () => {
  const rows = [0, 2, 4].flatMap(id => Array.from({length: 7}, (_, i) => ({
    station_id: id, date: "2024-01-0" + (i + 1), source: "forecast", value: 2.5,
    comparison_date: "2023-01-0" + (i + 2), comparison_value: i === 0 ? null : 0, weekly_baseline: 1,
  })));
  const csv = exportCsv(rows, {metric_id: "total_revenue", comparison_mode: "weekday"},
    {id: "run", as_of: "2023-12-31"}, [{id: 0, name: "=FORMULA()"}], "RUB");
  const output = csv.trim().split("\r\n");
  assert.equal(csv.charCodeAt(0), 0xfeff);
  assert.equal(output.length, 22);
  assert.match(output[1], /"'=FORMULA\(\)"/);
  assert.match(output[1], /"2,5";"weekday";"2023-01-02";"";"1"/);
  assert.match(output[2], /"2023-01-03";"0";"1"/);
});

test("station comparison puts missing growth after observed values in both sort directions", () => {
  const data = [{id: 3, percent: null}, {id: 1, percent: 0}, {id: 2, percent: 15}];
  assert.deepEqual(sortStations(data, "percent", true).map(row => row.id), [2, 1, 3]);
  assert.deepEqual(sortStations(data, "percent", false).map(row => row.id), [1, 2, 3]);
});

test("WAPE first aligns both methods and optionally aggregates the group by day", () => {
  const rows = [
    {date: "2023-12-04", actual: 50, predictions: {tft: 60, week: 55}},
    {date: "2023-12-04", actual: 50, predictions: {tft: 40, week: 55}},
    {date: "2023-12-05", actual: 200, predictions: {tft: 20, week: null}},
  ];
  assert.deepEqual(accuracy(rows, ["tft", "week"], false).map(row => row.wape), [20, 10]);
  assert.deepEqual(accuracy(rows, ["tft", "week"], true).map(row => row.wape), [0, 10]);
});
