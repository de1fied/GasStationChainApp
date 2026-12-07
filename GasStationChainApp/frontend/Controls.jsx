import {useEffect, useMemo, useRef} from "react";
import {dayLabel, scenarioNames, stationLabel} from "./presentation.js";

function StationPicker({stations, ids, onChange}) {
  const picker = useRef(null);
  const summary = useRef(null);
  useEffect(() => {
    const element = picker.current;
    const onClick = event => {
      if (element.open && !element.contains(event.target)) element.open = false;
    };
    const onKey = event => {
      if (event.key === "Escape" && element.open) {
        element.open = false;
        summary.current?.focus();
      }
    };
    document.addEventListener("click", onClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("click", onClick);
      document.removeEventListener("keydown", onKey);
    };
  }, []);

  function toggle(id, checked) {
    onChange(checked ? [...ids, id].sort((a, b) => a - b) : ids.filter(value => value !== id));
  }

  return (
    <div className="field">
      <span id="station-heading">Станции</span>
      <details id="station-picker" ref={picker}>
        <summary id="station-summary" ref={summary} aria-labelledby="station-heading station-summary">
          {ids.length > 0 && ids.length === stations.length ? "Весь периметр" : "Выбрано"} · {ids.length}
        </summary>
        <div className="picker">
          <div className="actions presets">
            <button id="pick-all" type="button" onClick={() => onChange(stations.map(station => station.id))}>Все доступные</button>
            <button id="pick-none" type="button" onClick={() => onChange([])}>Снять выбор</button>
          </div>
          <div id="station-list" className="checks" role="group" aria-labelledby="station-heading">
            {stations.map(station => (
              <label key={station.id}>
                <span>{stationLabel(station)}</span>
                <small>{station.direction.replaceAll("_", " ")}</small>
                <input type="checkbox" value={station.id} checked={ids.includes(station.id)}
                  onChange={event => toggle(station.id, event.target.checked)} />
              </label>
            ))}
          </div>
        </div>
      </details>
    </div>
  );
}

export function Filters({page, run, runs, stations, filters, invalid, onChange, onRunChange}) {
  const groups = useMemo(() => {
    const grouped = new Map();
    run.metrics.forEach(([key, label, unit, group]) => {
      if (!grouped.has(group)) grouped.set(group, []);
      grouped.get(group).push({key, label, unit});
    });
    return [...grouped];
  }, [run]);
  const forecastPage = page === "forecast";
  const change = key => event => onChange({[key]: event.target.value});
  const historyProps = {type: "date", min: run.historyDates[0], max: run.historyDates.at(-1)};
  return (
    <>
      <div id="release-line" className="release-line">
        <p id="release-info" className="quiet">Факт по {dayLabel(run.as_of)} · Прогноз {dayLabel(run.forecastDates[0])} –{" "}
          {dayLabel(run.forecastDates.at(-1))} · {run.method}</p>
        <label id="runs-field" hidden={runs.length <= 1}>Выпуск{" "}
          <select id="run" value={run.id} onChange={event => onRunChange(event.target.value)}>
            {runs.map(item => <option key={item.id} value={item.id}>{dayLabel(item.as_of)}</option>)}
          </select>
        </label>
      </div>
      <section className="panel filters" aria-label="Фильтры прогноза" id="filters">
        <StationPicker stations={stations} ids={filters.station_ids} onChange={station_ids => onChange({station_ids})} />
        <label className="field">Показатель
          <select id="metric" value={filters.metric_id} onChange={change("metric_id")}>
            {groups.map(([group, metrics]) => <optgroup key={group} label={group}>
              {metrics.map(({key, label, unit}) => <option key={key} value={key}>{label}, {unit}</option>)}
            </optgroup>)}
          </select>
        </label>
        <label className="field forecast-filter" hidden={!forecastPage}>Период
          <select id="source" value={filters.source} onChange={change("source")}>
            <option value="forecast">Прогноз на 7 дней</option><option value="actual">Факт за выбранные даты</option>
          </select>
        </label>
        <label className="field history-filter" hidden={!forecastPage || filters.source !== "actual"}>С
          <input id="from" {...historyProps} value={filters.from} onChange={change("from")} />
        </label>
        <label className="field history-filter" hidden={!forecastPage || filters.source !== "actual"}>По
          <input id="to" {...historyProps} aria-invalid={invalid} value={filters.to} onChange={change("to")} />
        </label>
        <label className="field forecast-filter" hidden={!forecastPage}>База сравнения
          <select id="comparison" value={filters.comparison_mode} onChange={change("comparison_mode")}>
            <option value="calendar">Те же даты</option><option value="weekday">52 недели назад</option>
          </select>
        </label>
        <label className="field scenario-filter" hidden={!forecastPage || filters.source !== "forecast"}>Кампании
          <select id="scenario" value={filters.scenario} onChange={change("scenario")}>
            {Object.entries(scenarioNames).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
          </select>
        </label>
      </section>
    </>
  );
}

export function ViewToolbar({items, selected, blocked, ready, onSelect, onOpen, onDelete, onSave, onExport}) {
  return (
    <div className="toolbar">
      <div className="actions">
        <label className="sr-only" htmlFor="saved">Сохранённые срезы</label>
        <select id="saved" value={selected} onChange={event => onSelect(event.target.value)}>
          <option value="">Сохранённые срезы</option>
          {items.map(view => <option key={view.id} value={view.id}>{view.name}</option>)}
        </select>
        <button id="apply-view" type="button" disabled={!selected || blocked} onClick={onOpen}>Открыть</button>
        <button id="delete-view" type="button" disabled={!selected || blocked} onClick={onDelete}>Удалить</button>
      </div>
      <div className="actions">
        <button id="save" type="button" disabled={!ready} onClick={onSave}>Сохранить срез</button>
        <button id="export" type="button" className="primary" disabled={!ready} onClick={onExport}>Скачать CSV</button>
      </div>
    </div>
  );
}

export function SaveDialog({opened, busy, message, onClose, onSubmit}) {
  const dialog = useRef(null);
  const name = useRef(null);
  useEffect(() => {
    dialog.current.showModal();
    name.current.focus();
  }, []);
  return (
    <dialog id="save-dialog" ref={dialog} aria-labelledby="save-title" onCancel={event => {
      event.preventDefault();
      if (!busy) onClose();
    }}>
      <form id="save-form" onSubmit={event => {
        event.preventDefault();
        const values = new FormData(event.currentTarget);
        onSubmit(values.get("name"), values.has("replace") ? opened?.id : null);
      }}>
        <h2 id="save-title">Сохранить срез</h2>
        <label>Название<input id="save-name" name="name" ref={name} type="text" required maxLength={80}
          autoComplete="off" defaultValue={opened?.name || ""} /></label>
        <label id="replace-label" className="check" hidden={!opened}>
          <input type="checkbox" id="replace-view" name="replace" /> Обновить открытый срез
        </label>
        <p id="save-status" className="form-status" role="status">{message}</p>
        <div className="actions">
          <button id="save-submit" className="primary" type="submit" disabled={busy}>Сохранить</button>
          <button id="save-cancel" type="button" disabled={busy} onClick={onClose}>Отмена</button>
        </div>
      </form>
    </dialog>
  );
}
