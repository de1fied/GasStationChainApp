import {useLayoutEffect, useMemo, useRef, useState} from "react";
import {Table} from "./Widgets.jsx";
import {dayLabel, format, percent} from "./presentation.js";

const shortNumber = new Intl.NumberFormat("ru-RU", {notation: "compact", maximumFractionDigits: 1});

const holidayMark = day => day?.kind === "holiday" || day?.kind === "transferred_off";
const calendarLabels = {
  transferred_off: "Перенесённый выходной", working_weekend: "Рабочий выходной",
  weekend: "Выходной", workday: "Рабочий день",
};
const calendarLabel = day => day?.holiday || calendarLabels[day?.kind] || "";

function drawChart(canvas, {dates, lines, split, band, lag, point, calendar}) {
  const width = canvas.clientWidth, height = canvas.clientHeight;
  if (!dates.length || width < 70 || height < 40) return;
  const ratio = window.devicePixelRatio || 1;
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  const ctx = canvas.getContext("2d");
  ctx.scale(ratio, ratio);
  ctx.font = "13px Segoe UI";
  const left = width < 390 ? 52 : 68, right = width - 19, top = 16, bottom = height - 32;
  const x = index => left + (right - left) * (dates.length === 1 ? .5 : index / (dates.length - 1));
  const values = [...lines.flatMap(line => line.values), ...(band ? [...band.low, ...band.high] : [])].filter(Number.isFinite);
  const max = Math.max(0, ...values);
  const min = values.length ? Math.min(...values) : 0;
  const margin = max === min ? Math.max(1, max * .07) : (max - min) * .13;
  const lower = Math.max(0, min - margin), upper = max + margin;
  const y = value => bottom - (value - lower) / (upper - lower) * (bottom - top);
  if (split > 0) {
    const start = (x(split) + x(split - 1)) / 2;
    ctx.fillStyle = "#e7f3f1";
    ctx.fillRect(start, top, right - start, bottom - top);
  }
  dates.forEach((day, index) => {
    if (!holidayMark(calendar?.[day])) return;
    ctx.fillStyle = "#b26a2c";
    ctx.fillRect(x(index) - 2, top, 4, 6);
  });
  ctx.textAlign = "right";
  for (let tick = 0; tick <= 4; tick++) {
    const value = lower + (upper - lower) * tick / 4;
    const level = y(value);
    ctx.strokeStyle = "#dce8f0";
    ctx.beginPath();
    ctx.moveTo(left, level);
    ctx.lineTo(right, level);
    ctx.stroke();
    ctx.fillStyle = "#486176";
    ctx.fillText(lag ? percent(value) : shortNumber.format(value), left - 8, level + 4);
  }
  if (band) {
    const present = band.low.flatMap((value, index) => Number.isFinite(value) && Number.isFinite(band.high[index]) ? [index] : []);
    if (present.length) {
      ctx.beginPath();
      ctx.moveTo(x(present[0]), y(band.high[present[0]]));
      present.slice(1).forEach(index => ctx.lineTo(x(index), y(band.high[index])));
      present.reverse().forEach(index => ctx.lineTo(x(index), y(band.low[index])));
      ctx.closePath();
      ctx.fillStyle = "#1a968036";
      ctx.fill();
    }
  }
  lines.forEach(line => {
    ctx.strokeStyle = ctx.fillStyle = line.color;
    ctx.lineWidth = 2.2;
    ctx.setLineDash(line.dash ? [6, 4] : []);
    let connected = false;
    ctx.beginPath();
    line.values.forEach((value, index) => {
      if (!Number.isFinite(value)) { connected = false; return; }
      if (connected) ctx.lineTo(x(index), y(value)); else ctx.moveTo(x(index), y(value));
      connected = true;
    });
    ctx.stroke();
    if (dates.length <= 29) line.values.forEach((value, index) => {
      if (!Number.isFinite(value)) return;
      ctx.beginPath();
      ctx.arc(x(index), y(value), 2.4, 0, Math.PI * 2);
      ctx.fill();
    });
  });
  ctx.setLineDash([]);
  if (point >= 0) {
    ctx.strokeStyle = "#778998";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(x(point), top);
    ctx.lineTo(x(point), bottom);
    ctx.stroke();
  }
  ctx.textAlign = "center";
  ctx.fillStyle = "#486176";
  const count = Math.min(dates.length, Math.max(2, Math.floor((right - left) / 60)));
  for (let tick = 0; tick < count; tick++) {
    const i = count === 1 ? 0 : Math.round(tick * (dates.length - 1) / (count - 1));
    ctx.fillText(lag ? dates[i] : dayLabel(dates[i]).slice(0, 5), x(i), height - 7);
  }
  return {left, right};
}

export function LineChart({dates, lines, unit, split = 0, band = null, lag = false, calendar}) {
  const canvas = useRef(null);
  const bounds = useRef(null);
  const [point, setPoint] = useState(-1);
  const [hidden, setHidden] = useState(() => new Set());
  const active = useMemo(() => lines.filter(line => !hidden.has(line.label)), [lines, hidden]);
  const valueText = value => lag ? percent(value) : format(value, unit);
  const current = dates[point];
  const output = current == null ? "Выберите дату на графике или откройте таблицу." :
    [lag ? current : dayLabel(current), calendarLabel(calendar?.[current]), ...active.filter(line => Number.isFinite(line.values[point]))
      .map(line => line.label + " · " + valueText(line.values[point]))].filter(Boolean).join("  |  ");

  useLayoutEffect(() => {
    const element = canvas.current;
    const draw = () => { bounds.current = drawChart(element, {dates, lines: active, split, band, lag, point, calendar}); };
    draw();
    const observer = new ResizeObserver(draw);
    observer.observe(element);
    return () => observer.disconnect();
  }, [dates, active, split, band, lag, point, calendar]);

  function onPointerMove(event) {
    if (!bounds.current || !dates.length) return;
    const {left, right} = bounds.current;
    const fraction = (event.nativeEvent.offsetX - left) / (right - left);
    setPoint(Math.round(Math.max(0, Math.min(1, fraction)) * (dates.length - 1)));
  }

  function onKeyDown(event) {
    if (!dates.length || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    if (event.key === "Home") setPoint(0);
    else if (event.key === "End") setPoint(dates.length - 1);
    else setPoint(Math.max(0, Math.min(dates.length - 1, point + (event.key === "ArrowRight" ? 1 : -1))));
  }

  function toggleLabel(label) {
    setHidden(previous => {
      const next = new Set(previous);
      if (next.has(label)) next.delete(label); else next.add(label);
      return next;
    });
  }

  return (
    <div className="chart">
      <canvas ref={canvas} role="img" aria-label="Динамика показателя. Значения доступны в таблице ниже."
        tabIndex={0} onPointerMove={onPointerMove} onKeyDown={onKeyDown} />
      <div className="legend">
        {lines.map(line => (
          <button key={line.label} type="button" aria-pressed={!hidden.has(line.label)} onClick={() => toggleLabel(line.label)}>
            <span className={line.dash ? "line-key dashed" : "line-key"} aria-hidden="true" style={{borderColor: line.color}} />
            {line.label}
          </button>
        ))}
        {band && <span className="band-key">P10–P90</span>}
        {dates.some(day => holidayMark(calendar?.[day])) && <span className="calendar-key">Праздники и перенесённые выходные</span>}
      </div>
      <p className="chart-output">{output}</p>
      <details className="daily-values">
        <summary>{lag ? "Значения весов" : "Значения по дням"}</summary>
        <Table headings={[lag ? "День истории" : "Дата", ...(calendar ? ["Календарь"] : []),
          ...lines.map(line => line.label), ...(band ? ["P10", "P90"] : [])]}
          rows={dates.map((date, index) => [lag ? date : dayLabel(date), ...(calendar ? [calendarLabel(calendar[date])] : []),
            ...lines.map(line => valueText(line.values[index])),
            ...(band ? [format(band.low[index], unit), format(band.high[index], unit)] : [])])} />
      </details>
    </div>
  );
}
