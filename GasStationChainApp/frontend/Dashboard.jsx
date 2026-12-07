import {useCallback, useEffect, useMemo, useState} from "react";
import {exportCsv, latestRequest} from "./analytics.js";
import {api, errorMessage} from "./api.js";
import {Filters, SaveDialog, ViewToolbar} from "./Controls.jsx";
import {Factors, Forecast, Quality} from "./Panels.jsx";

const initialDisplay = {byStation: false, showBaseline: true, sortKey: "total", descending: true, qualityGroup: true};

function defaultFilters(run, ids, previous = {}) {
  const metric = previous.metric_id || "total_revenue";
  return {
    run_id: run.id, station_ids: ids,
    metric_id: run.metrics.some(([key]) => key === metric) ? metric : run.metrics[0][0],
    source: previous.source || "forecast", comparison_mode: previous.comparison_mode || "calendar",
    scenario: previous.scenario || "base",
    from: run.historyDates.at(-14) ?? run.historyDates[0], to: run.historyDates.at(-1),
  };
}

function queryFilters(filters, run) {
  return {
    ...filters,
    from: filters.source === "forecast" ? run.forecastDates[0] : filters.from,
    to: filters.source === "forecast" ? run.forecastDates.at(-1) : filters.to,
    scenario: filters.source === "forecast" ? filters.scenario : "base",
  };
}

async function readSlice(page, base, query, signal) {
  if (page === "factors") {
    const [scenarios, explanation] = await Promise.allSettled([
      api(base + "/scenarios?" + query, {signal}),
      api(base + "/explanation?" + query, {signal}),
    ]);
    const denied = [scenarios, explanation].find(result => [401, 403].includes(result.reason?.status));
    if (denied) throw denied.reason;
    if (scenarios.status === "rejected" && explanation.status === "rejected") throw scenarios.reason;
    return {scenarios, explanation};
  }
  const endpoint = page === "quality" ? "/backtest" : "/series";
  return api(base + endpoint + "?" + query, {signal});
}

function Status({message = "", error = false, retry}) {
  return (
    <>
      <p id="status" className={error ? "notice error" : "notice"} role="status" hidden={!message}>{message}</p>
      <button id="retry" type="button" hidden={!retry} onClick={retry}>Повторить</button>
    </>
  );
}

export function Dashboard({page, onPage, onExpire}) {
  const [catalog, setCatalog] = useState(null);
  const [bootError, setBootError] = useState("");
  const [bootRevision, setBootRevision] = useState(0);
  const [filters, setFilters] = useState(null);
  const [display, setDisplay] = useState(initialDisplay);
  const [slice, setSlice] = useState(null);
  const [revision, setRevision] = useState(0);
  const [scopeMessage, setScopeMessage] = useState("");
  const [views, setViews] = useState([]);
  const [viewId, setViewId] = useState("");
  const [opened, setOpened] = useState(null);
  const [viewMessage, setViewMessage] = useState("");
  const [viewAction, setViewAction] = useState("");
  const [dialog, setDialog] = useState(false);
  const [saveMessage, setSaveMessage] = useState("");
  const gate = useMemo(() => latestRequest(), []);

  const refreshViews = useCallback(async (signal, selected) => {
    try {
      const {items} = await api("/views", {signal});
      if (signal?.aborted) return;
      setViews(items);
      setViewId(previous => {
        const wanted = selected ?? previous;
        return items.some(item => item.id === wanted) ? wanted : "";
      });
    } catch (error) {
      if (signal?.aborted) return;
      if (error.status === 401) onExpire(); else setViewMessage(errorMessage(error));
    }
  }, [onExpire]);

  useEffect(() => {
    const request = new AbortController();
    const {signal} = request;
    Promise.all([api("/stations", {signal}), api("/runs", {signal})]).then(([stations, releases]) => {
      if (signal.aborted) return;
      setCatalog({stations: stations.items, runs: releases.items});
      const run = releases.items[0];
      if (run) setFilters(defaultFilters(run, stations.items.map(station => station.id)));
    }).catch(error => {
      if (signal.aborted) return;
      if (error.status === 401) onExpire(); else setBootError(errorMessage(error));
    });
    refreshViews(signal);
    return () => request.abort();
  }, [bootRevision, onExpire, refreshViews]);

  const run = catalog?.runs.find(item => item.id === filters?.run_id);
  const activeFilters = useMemo(() => run ? queryFilters(filters, run) : null, [filters, run]);
  const invalid = page === "forecast" && Boolean(run && filters.source === "actual" &&
    (!filters.from || !filters.to || filters.from > filters.to ||
     filters.from < run.historyDates[0] || filters.to > run.historyDates.at(-1)));
  const base = run ? "/runs/" + encodeURIComponent(run.id) : "";
  const query = run && !invalid && !scopeMessage && activeFilters.station_ids.length
    ? new URLSearchParams({...activeFilters, include_context: "1"}).toString() : "";
  const requestKey = query ? JSON.stringify([page, base, query, revision]) : "";
  const current = requestKey && slice?.key === requestKey ? slice : null;

  useEffect(() => {
    if (!requestKey) return;
    const request = gate.start();
    const {signal, isCurrent} = request;
    readSlice(page, base, query, signal).then(payload => {
      if (isCurrent()) setSlice({key: requestKey, payload});
    }).catch(async error => {
      if (!isCurrent()) return;
      if (error.status === 401) {
        onExpire();
        return;
      }
      if (error.status !== 403) {
        setSlice({key: requestKey, error});
        return;
      }
      try {
        const {items} = await api("/stations", {signal});
        if (!isCurrent()) return;
        const allowed = new Set(items.map(station => station.id));
        setScopeMessage(error.message + " Список доступных АЗС обновлён.");
        setCatalog(previous => ({...previous, stations: items}));
        setOpened(null);
        setFilters(previous => ({...previous, station_ids: previous.station_ids.filter(id => allowed.has(id))}));
        setViews(previous => previous.filter(view => view.settings.station_ids.every(id => allowed.has(id))));
        setViewId("");
      } catch (refreshError) {
        if (!isCurrent()) return;
        if (refreshError.status === 401) onExpire(); else setSlice({key: requestKey, error: refreshError});
      }
    });
    return () => gate.cancel();
  }, [base, gate, onExpire, page, query, requestKey]);

  useEffect(() => { setScopeMessage(""); }, [page]);

  function retry() {
    setScopeMessage("");
    setRevision(previous => previous + 1);
  }

  function onChange(changes) {
    setScopeMessage("");
    setFilters(previous => ({...previous, ...changes}));
    setRevision(previous => previous + 1);
  }

  function onRunChange(id) {
    const chosen = catalog.runs.find(item => item.id === id);
    setScopeMessage("");
    setFilters(previous => defaultFilters(chosen, previous.station_ids, previous));
    setRevision(previous => previous + 1);
  }

  const canExport = page === "forecast" && Boolean(current?.payload?.items.length) && !viewAction;

  function viewError(error, setMessage = setViewMessage) {
    if (error.status === 401) onExpire(); else setMessage(errorMessage(error));
  }

  async function openView() {
    if (!viewId || viewAction) return;
    setViewAction("open");
    try {
      const view = await api("/views/" + encodeURIComponent(viewId));
      const release = catalog.runs.find(item => item.id === view.settings.run_id);
      const ids = view.settings.station_ids.filter(id => catalog.stations.some(station => station.id === id));
      if (!release || ids.length !== view.settings.station_ids.length) {
        setViewMessage("Срез недоступен для выбранного выпуска или периметра.");
        return;
      }
      const defaults = defaultFilters(release, ids, view.settings);
      setFilters(view.settings.source === "actual" ? {...defaults, from: view.settings.from, to: view.settings.to} : defaults);
      setRevision(previous => previous + 1);
      setOpened(view);
      setScopeMessage("");
      setViewMessage("Открыт срез «" + view.name + "».");
      onPage("forecast");
    } catch (error) { viewError(error); }
    finally { setViewAction(""); }
  }

  async function deleteView() {
    if (!viewId || viewAction || !window.confirm("Удалить выбранный сохранённый срез?")) return;
    setViewAction("delete");
    try {
      await api("/views/" + encodeURIComponent(viewId), {method: "DELETE"});
      if (opened?.id === viewId) setOpened(null);
      await refreshViews(undefined, "");
      setViewMessage("Срез удалён.");
    } catch (error) { viewError(error); }
    finally { setViewAction(""); }
  }

  async function saveView(name, id) {
    if (!canExport) return;
    setViewAction("save");
    setSaveMessage("");
    try {
      const view = await api(id ? "/views/" + encodeURIComponent(id) : "/views", {
        method: id ? "PATCH" : "POST", data: {name, settings: activeFilters},
      });
      setOpened(view);
      setDialog(false);
      await refreshViews(undefined, view.id);
      setViewMessage("Срез сохранён.");
    } catch (error) { viewError(error, setSaveMessage); }
    finally { setViewAction(""); }
  }

  function download() {
    if (!canExport) return;
    const {items, metric} = current.payload;
    const csv = exportCsv(items, activeFilters, run, catalog.stations, metric[2] === "₽" ? "RUB" : "l");
    const url = URL.createObjectURL(new Blob([csv], {type: "text/csv;charset=utf-8"}));
    const link = document.createElement("a");
    link.href = url;
    link.download = "sales-" + run.id + ".csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  if (!catalog) {
    return <section id="workspace" aria-label="Пульт продаж"><Status message={bootError || "Загружаем выпуски и станции…"}
      error={Boolean(bootError)} retry={bootError ? () => { setBootError(""); setBootRevision(value => value + 1); } : undefined} /></section>;
  }
  if (!run) return <section id="workspace" aria-label="Пульт продаж"><Status message="Нет опубликованных выпусков." /></section>;

  let message = "", error = false, retryAction;
  if (scopeMessage) {
    message = scopeMessage;
    error = true;
    retryAction = retry;
  } else if (!catalog.stations.length) {
    message = "В вашем периметре нет доступных АЗС. Запросите доступ у администратора.";
  } else if (!filters.station_ids.length) {
    message = "Выберите хотя бы одну АЗС.";
  } else if (invalid) {
    message = "Проверьте даты. Начало не может быть позже окончания, а период должен входить в историю.";
    error = true;
  } else if (!current) {
    message = "Загружаем выбранный срез…";
  } else if (current.error) {
    message = errorMessage(current.error);
    error = true;
    retryAction = retry;
  } else if (page !== "factors" && !current.payload.items.length) {
    message = current.payload.reason || "В выбранном срезе нет данных.";
  }

  const onDisplay = changes => setDisplay(previous => ({...previous, ...changes}));
  let content;
  if (!message && current?.payload) {
    if (page === "forecast") content = <Forecast payload={current.payload} filters={activeFilters}
      stations={catalog.stations} display={display} onDisplay={onDisplay} />;
    else if (page === "quality") content = <Quality payload={current.payload} run={run} display={display} onDisplay={onDisplay} />;
    else content = <Factors {...current.payload} onRetry={retry} />;
  }
  return (
    <section id="workspace" aria-label="Пульт продаж">
      <Filters page={page} run={run} runs={catalog.runs} stations={catalog.stations} filters={filters}
        invalid={invalid} onChange={onChange} onRunChange={onRunChange} />
      <ViewToolbar items={views} selected={viewId} blocked={Boolean(viewAction)} ready={canExport}
        onSelect={setViewId} onOpen={openView} onDelete={deleteView} onExport={download}
        onSave={() => { setSaveMessage(""); setDialog(true); }} />
      <p id="view-status" className="quiet form-status" role="status">{viewMessage}</p>
      <Status message={message} error={error} retry={retryAction} />
      <div id="content" aria-label="Результаты">{content}</div>
      {dialog && <SaveDialog opened={opened} busy={viewAction === "save"} message={saveMessage}
        onClose={() => setDialog(false)} onSubmit={saveView} />}
    </section>
  );
}
