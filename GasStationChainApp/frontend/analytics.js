const cents = value => Math.round(value * 100);
export const numeric = Number.isFinite;

/** Sum published two-decimal figures without incremental floating-point rounding. */
export function total(values) {
  const present = values.filter(numeric);
  return present.length ? present.reduce((sum, value) => sum + cents(value), 0) / 100 : null;
}

export function summarize(items, requested = items.length) {
  const pairs = items.filter(row => numeric(row.value) && numeric(row.comparison_value));
  const current = total(pairs.map(row => row.value));
  const base = total(pairs.map(row => row.comparison_value));
  const delta = current == null ? null : (cents(current) - cents(base)) / 100;
  return {total: total(items.map(row => row.value)), current, base, delta,
    percent: base > 0 ? 100 * delta / base : null, matched: pairs.length, requested};
}

export function sortStations(rows, key, descending) {
  return [...rows].sort((a, b) => {
    const left = a[key], right = b[key];
    if (!numeric(left) || !numeric(right)) return Number(numeric(right)) - Number(numeric(left)) || a.id - b.id;
    return (descending ? right - left : left - right) || a.id - b.id;
  });
}

export function accuracy(items, methods, grouped) {
  const aligned = items.filter(row => numeric(row.actual) && methods.every(method => numeric(row.predictions[method])));
  const byDate = Map.groupBy ? Map.groupBy(aligned, row => row.date) : groupDates(aligned);
  const samples = grouped ? [...byDate.values()].map(rows => ({
    actual: total(rows.map(row => row.actual)),
    predictions: Object.fromEntries(methods.map(method => [method, total(rows.map(row => row.predictions[method]))])),
  })) : aligned;
  const base = samples.reduce((sum, row) => sum + Math.abs(row.actual), 0);
  return methods.map(method => {
    const errors = samples.map(row => row.predictions[method] - row.actual);
    const absolute = errors.reduce((sum, error) => sum + Math.abs(error), 0);
    const bias = errors.reduce((sum, error) => sum + error, 0);
    return {method, wape: base > 0 ? 100 * absolute / base : null, bias: base > 0 ? 100 * bias / base : null,
      mae: errors.length ? absolute / errors.length : null};
  });
}

export function groupDates(rows) {
  const groups = new Map();
  rows.forEach(row => {
    if (!groups.has(row.date)) groups.set(row.date, []);
    groups.get(row.date).push(row);
  });
  return groups;
}

export function latestRequest() {
  let active;
  return {
    start() {
      active?.abort();
      const request = new AbortController();
      active = request;
      return {signal: request.signal, isCurrent: () => active === request && !request.signal.aborted};
    },
    cancel() { active?.abort(); active = undefined; },
  };
}

const columns = [
  "run_id", "as_of", "station_id", "station_name", "date", "metric_id", "unit", "source", "method",
  "scenario", "value", "comparison_mode", "comparison_date", "comparison_value", "weekly_baseline",
];

function csvCell(value) {
  if (value == null) return '""';
  if (typeof value === "number") return '"' + String(value).replace(".", ",") + '"';
  const text = /^[\t\r\n]|^\s*[=+\-@]/.test(value) ? "'" + value : value;
  return '"' + text.replaceAll('"', '""') + '"';
}

export function exportCsv(items, settings, run, stations, unit) {
  const labels = new Map(stations.map(station => [station.id, station.name]));
  const ordered = [...items].sort((a, b) => a.station_id - b.station_id || a.date.localeCompare(b.date));
  const rows = ordered.map(row => ({
    ...row, run_id: run.id, as_of: run.as_of, station_name: labels.get(row.station_id),
    metric_id: settings.metric_id, unit, comparison_mode: settings.comparison_mode,
  }));
  return "\ufeff" + [columns, ...rows.map(row => columns.map(key => row[key]))]
    .map(row => row.map(csvCell).join(";")).join("\r\n") + "\r\n";
}
