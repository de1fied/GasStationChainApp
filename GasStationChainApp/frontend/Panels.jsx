import {useMemo, useState} from "react";
import {accuracy, groupDates, numeric, sortStations, summarize, total} from "./analytics.js";
import {errorMessage} from "./api.js";
import {LineChart} from "./LineChart.jsx";
import {colors, dayLabel, format, percent, scenarioNames, signed, stationLabel} from "./presentation.js";
import {Card, Panel, Table} from "./Widgets.jsx";

function forecastSeries(payload, filters, stations, byStation, showBaseline, matched) {
  const context = groupDates(payload.context);
  const points = groupDates(payload.items);
  const dates = [...context.keys(), ...payload.dates];
  const split = context.size;
  const valueFor = (date, rows, key) => total((rows.get(date) || []).map(row => row[key]));
  if (byStation) {
    const lines = filters.station_ids.map((id, i) => ({
      label: stationLabel(stations.find(row => row.id === id)), color: colors[i % colors.length],
      dash: i >= colors.length,
      values: dates.map(day => (points.get(day) || context.get(day) || []).find(row => row.station_id === id)?.value),
    }));
    return {dates, lines, split};
  }

  const forecast = filters.source === "forecast";
  const lines = [{label: "Факт", color: "#597489",
    values: dates.map(day => valueFor(day, forecast ? context : points, "value"))}];
  let band;
  if (forecast) {
    lines.push({label: "Прогноз TFT", color: colors[0], values: dates.map(day => valueFor(day, points, "value"))});
    if (showBaseline) lines.push({label: "Недельная база", color: colors[2], dash: true,
      values: dates.map(day => valueFor(day, points, "weekly_baseline"))});
    if (filters.station_ids.length === 1 && payload.items.some(row => numeric(row.p10) && numeric(row.p90))) {
      band = {
        low: dates.map(day => points.get(day)?.[0].p10),
        high: dates.map(day => points.get(day)?.[0].p90),
      };
    }
  }
  if (matched) lines.push({label: "Факт год назад", color: colors[1], dash: true,
    values: dates.map(day => valueFor(day, points, "comparison_value"))});
  return {dates, lines, split, band};
}

export function Forecast({payload, filters, stations, display, onDisplay}) {
  const [, label, unit] = payload.metric;
  const isForecast = filters.source === "forecast";
  const byStation = display.byStation && filters.station_ids.length >= 2;
  const {results, priorSpan, rows} = useMemo(() => {
    const results = summarize(payload.items, payload.dates.length * filters.station_ids.length);
    const priorDays = payload.items.filter(row => numeric(row.comparison_value)).map(row => row.comparison_date).sort();
    const priorSpan = priorDays.length ? dayLabel(priorDays[0]) + " – " + dayLabel(priorDays.at(-1)) : "Нет базы сравнения";
    const rows = filters.station_ids.map(id => ({
      id, name: stationLabel(stations.find(station => station.id === id)),
      ...summarize(payload.items.filter(item => item.station_id === id), payload.dates.length),
    }));
    return {results, priorSpan, rows};
  }, [payload, filters, stations]);
  const chart = useMemo(() => forecastSeries(payload, filters, stations, byStation, display.showBaseline, results.matched),
    [payload, filters, stations, byStation, display.showBaseline, results.matched]);
  const {sortKey, descending} = display;
  const sorted = sortStations(rows, sortKey, descending);
  const duration = dayLabel(payload.dates[0]) + " – " + dayLabel(payload.dates.at(-1));
  const growthDetails = results.matched ? signed(results.delta, value => format(value, unit)) + " · " +
    results.matched + " из " + results.requested + " пар" + (results.base === 0 ? " · нулевая база" : "")
    : "Нет базы сравнения";
  const sortButton = (key, text) => (
    <button type="button" id={"sort-" + key} onClick={() => onDisplay({sortKey: key, descending: sortKey === key ? !descending : true})}>
      {text}
    </button>
  );

  return (
    <>
      <section className="kpis" aria-label="Итоги выбранных АЗС">
        <Card label={label + (isForecast ? " · прогноз" : " · факт")} value={format(results.total, unit)} foot={duration} />
        <Card label="Изменение год к году" value={signed(results.percent, percent)} foot={growthDetails} positive={results.delta > 0} />
        <Card label="Сопоставимая база" value={format(results.base, unit)} foot={priorSpan} />
      </section>
      <div className="grid">
        <section className="panel">
          <div className="heading">
            <h2>{label}, {unit}</h2>
            <div className="actions">
              <label className="check"><input type="checkbox" checked={byStation} disabled={filters.station_ids.length < 2}
                onChange={event => onDisplay({byStation: event.target.checked})} /> Отдельно по АЗС</label>
              {isForecast && <label className="check"><input type="checkbox" checked={display.showBaseline} disabled={byStation}
                onChange={event => onDisplay({showBaseline: event.target.checked})} /> Недельная база</label>}
            </div>
          </div>
          <LineChart {...chart} unit={unit} calendar={payload.calendar} />
          {isForecast && <p className="quiet">{chart.band ? "P10–P90 · выбранная АЗС и категория."
            : "P10–P90 доступен для одной АЗС и одной категории."}</p>}
        </section>
        <Panel title="Сравнение АЗС">
          <p className="quiet">{priorSpan}</p>
          <Table headings={["АЗС", sortButton("total", isForecast ? "Прогноз" : "Факт"), "Год назад", sortButton("percent", "YoY"), "Пары"]}
            rows={sorted.map(row => [row.name, format(row.total), format(row.base), signed(row.percent, percent),
              row.matched + " / " + row.requested])}
            rowKeys={sorted.map(row => row.id)} sortColumn={sortKey === "total" ? 1 : 3}
            sortDirection={descending ? "descending" : "ascending"} />
        </Panel>
      </div>
    </>
  );
}

const studyMethods = {
  previous_week: "День предыдущей недели",
  mean_4_weeks: "Среднее четырёх недель",
  tft_basic: "TFT · базовые признаки",
  tft_calendar: "TFT · с производственным календарём",
  tft_campaigns: "TFT · добавлены акции",
  tft_traffic_weather: "TFT · добавлены трафик и погода",
  tft_all: "TFT · добавлены цены конкурентов",
  tft_split: "Два TFT · топливо и магазин",
};
const studyCohorts = {
  all: "Все дни", regular: "Обычные дни", before: "Перед праздниками",
  holiday: "В праздничном блоке", after: "После праздников",
};

function WeeklyStudy({study, group, unit}) {
  const [cohort, setCohort] = useState("all");
  if (!study) return (
    <Panel title="Недельный эксперимент">
      <p className="quiet">Сравнение моделей по календарю доступно при выборе всех 25 АЗС.</p>
    </Panel>
  );
  const level = group ? "network_day" : "station_day";
  const rows = Object.entries(study.scores).flatMap(([method, scores]) => {
    const result = scores[cohort];
    if (!result) return [];
    const metrics = result[level];
    return [[studyMethods[method], result.days, percent(metrics.wape * 100),
      signed(metrics.bias * 100, percent), format(metrics.mae, unit)]];
  });
  return (
    <Panel title="Недельный эксперимент">
      <label className="field">Дни проверки
        <select id="study-days" value={cohort} onChange={event => setCohort(event.target.value)}>
          {Object.entries(studyCohorts).map(([name, label]) => <option value={name} key={name}>{label}</option>)}
        </select>
      </label>
      <p className="quiet">{study.origins.length} недельных выпусков · обучение по {dayLabel(study.train_until)}.
        Факторы добавлялись последовательно. Праздничные блоки включают прилегающие нерабочие дни.</p>
      <Table headings={["Метод", "Дней", "WAPE", "Смещение", "MAE"]} rows={rows} />
    </Panel>
  );
}

export function Quality({payload, run, display, onDisplay}) {
  const [, label, unit] = payload.metric;
  const errors = useMemo(() => accuracy(payload.items, payload.methods, display.qualityGroup),
    [payload, display.qualityGroup]);
  const best = errors.filter(row => numeric(row.wape)).sort((a, b) => a.wape - b.wape)[0];
  const lines = useMemo(() => {
    const byDate = groupDates(payload.items);
    const values = pick => payload.dates.map(day => total(byDate.get(day)?.map(pick) || []));
    return [
      {label: "Факт", color: "#597489", values: values(row => row.actual)},
      ...payload.methods.map((method, i) => ({
        label: method, color: colors[i], dash: i > 1, values: values(row => row.predictions[method]),
      })),
    ];
  }, [payload]);
  return (
    <div className="stack">
      <Panel title="Точность методов">
        <div className="heading">
          <p className="quiet">{label} · {dayLabel(payload.dates[0])} – {dayLabel(payload.dates.at(-1))}</p>
          <select aria-label="Уровень агрегации" value={display.qualityGroup ? "network" : "station"}
            onChange={event => onDisplay({qualityGroup: event.target.value === "network"})}>
            <option value="network">Выбранная группа × день</option><option value="station">АЗС × день</option>
          </select>
        </div>
        <p className="notice">{best ? "Минимальный WAPE: " + best.method + " · " + percent(best.wape)
          : "WAPE и смещение недоступны для нулевой базы."}</p>
        <Table headings={["Метод", "WAPE", "Смещение", "MAE, " + unit]}
          rows={errors.map(row => [row.method, percent(row.wape), signed(row.bias, percent), format(row.mae)])} />
        <p className="quiet">Окна: {payload.windows.map(dayLabel).join(", ")}. Модель выпуска: {run.config.encoder} дней истории,
          {" "}{run.epochs} эпох. Положительное смещение означает завышение.</p>
      </Panel>
      <Panel title="Факт и прогнозы на бэктесте"><LineChart dates={payload.dates} lines={lines} unit={unit} /></Panel>
      <WeeklyStudy study={payload.weekly_study} group={display.qualityGroup} unit={unit} />
    </div>
  );
}

function SectionError({title, error, onRetry}) {
  return <Panel title={title}><p className="quiet">{errorMessage(error)}</p><button type="button" onClick={onRetry}>Повторить</button></Panel>;
}

function Scenarios({data}) {
  const base = data.items.find(row => row.scenario === "base")?.total;
  return (
    <Panel title="Сценарии кампаний">
      <p className="quiet">{data.source} · {data.metric[1]}</p>
      <Table headings={["Вариант", "Прогноз, " + data.metric[2], "К базе", ...data.campaigns]}
        rows={data.items.map(row => [
          scenarioNames[row.scenario], format(row.total),
          numeric(row.total) && base > 0 ? signed((row.total - base) * 100 / base, percent) : "—",
          ...data.campaigns.map((_, i) => percent(numeric(row.rates[i]) ? row.rates[i] * 100 : null)),
        ])} />
      <p className="quiet">Разница показывает чувствительность TFT к плану кампаний.</p>
    </Panel>
  );
}

function Explanation({data}) {
  const {items, labels} = data;
  if (!items.length) return <Panel title="Интерпретация"><p className="quiet">Интерпретация не опубликована для выбранных АЗС.</p></Panel>;

  const groups = {static: "Статика", encoder: "История", decoder: "Будущее"};
  const rows = Object.entries(groups).flatMap(([group, label]) => {
    const weights = Object.keys(items[0][group]).map(key => [
      labels[key] ?? key, items.reduce((sum, item) => sum + (item[group][key] ?? 0), 0) / items.length * 100,
    ]);
    return weights.sort((a,b) => b[1] - a[1]).slice(0, 5).map(([name, weight]) => [label, name, percent(weight)]);
  });
  const attention = items[0].attention.map((_, i) => items.reduce((sum, item) => sum + item.attention[i], 0) * 100 / items.length);
  return (
    <div className="grid">
      <Panel title="Отбор признаков TFT">
        <p className="quiet">Средние веса · {items.length} АЗС</p>
        <Table headings={["Группа", "Признак", "Вес"]} rows={rows} />
      </Panel>
      <Panel title="Внимание к истории">
        <p className="quiet">Первый прогнозный день · средний вес</p>
        <LineChart dates={attention.map((_, i) => String(i - attention.length))}
          lines={[{label: "Вес внимания", color: colors[0], values: attention}]} unit="" lag />
      </Panel>
    </div>
  );
}

export function Factors({scenarios, explanation, onRetry}) {
  return (
    <div className="stack">
      {scenarios.status === "fulfilled" ? <Scenarios data={scenarios.value} /> :
        <SectionError title="Сценарии кампаний" error={scenarios.reason} onRetry={onRetry} />}
      {explanation.status === "fulfilled" ? <Explanation data={explanation.value} /> :
        <SectionError title="Интерпретация" error={explanation.reason} onRetry={onRetry} />}
    </div>
  );
}
