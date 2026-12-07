const money = new Intl.NumberFormat("ru-RU", {maximumFractionDigits: 0});
const decimal = new Intl.NumberFormat("ru-RU", {minimumFractionDigits: 2, maximumFractionDigits: 2});

export const format = (value, unit = "") => Number.isFinite(value) ? money.format(value) + (unit ? " " + unit : "") : "—";
export const percent = value => Number.isFinite(value) ? decimal.format(value) + "%" : "—";
export const signed = (value, formatter) => value > 0 ? "+" + formatter(value) : formatter(value);
export const dayLabel = date => date ? date.split("-").reverse().join(".") : "—";
export const stationLabel = station => "АЗС " + (station.name.match(/\d+$/)?.[0] ?? String(station.id));
export const colors = ["#08766a", "#2859a4", "#aa511f", "#7f419a", "#287f97", "#a22f58", "#606d23"];
export const scenarioNames = {base: "Базовый план", low: "Низкая активность", high: "Высокая активность"};
