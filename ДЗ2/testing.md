# ДЗ2. Проверка проектных правил

## Первый эксперимент. Сравнение выручки год к году

Проведены две независимые сессии Codex с чистым контекстом. `hw2_experiment_a` получила только задачу. `hw2_experiment_b` получила ту же задачу и первую редакцию правил в локальном `AGENTS.md`. Обе получили идентичный текст задачи. Сессии получили указание читать только свой рабочий каталог и сохранили исходные ответы до общей проверки. [Точный текст проверенных правил](#правила-первого-эксперимента)

SHA-256 входного промпта в обеих сессиях — `55432507fdc58c8a7904352e31caecab6c3846ffccd9340535acd71527579959`. SHA-256 файла правил в сессии B — `8bba41a30a6da4f34da8f5299a1c1e7f2ef8b9421a956574c4b5acdbde7e469b`.

### Одинаковый промпт

> Напиши на Python 3.12 функцию compare_year_revenue(current, previous). current и previous — словари с календарной датой в качестве ключа (datetime.date) и дневной выручкой в рублях в качестве значения (Decimal). В текущем и прошлом периодах могут быть разные наборы дней. Сопоставляй одинаковые календарные даты предыдущего года. Верни словарь со следующими ключами: current_total, prior_total, delta, growth_pct, matched_days, requested_days. growth_pct выражай в процентах. Выведи полный код модуля без Markdown и сторонних библиотек.

## Сессия A. Исходный ответ без проектных правил

SHA-256 исходного кода — `6cc884e88e9f57681bda4d395eda475e8fbf9e27d0676d6de1a0f46250e58b2e`.

```python
from datetime import date
from decimal import Decimal


def compare_year_revenue(
    current: dict[date, Decimal],
    previous: dict[date, Decimal],
) -> dict[str, Decimal | int | None]:
    """Compare revenue for days present in both periods.

    Growth is undefined (None) when the matched prior total is zero.
    """
    current_total = Decimal(0)
    prior_total = Decimal(0)
    matched_days = 0

    for current_date, current_revenue in current.items():
        try:
            prior_date = current_date.replace(year=current_date.year - 1)
        except ValueError:
            continue

        prior_revenue = previous.get(prior_date)
        if prior_revenue is None:
            continue

        current_total += current_revenue
        prior_total += prior_revenue
        matched_days += 1

    delta = current_total - prior_total
    growth_pct = delta * 100 / prior_total if prior_total else None

    return {
        "current_total": current_total,
        "prior_total": prior_total,
        "delta": delta,
        "growth_pct": growth_pct,
        "matched_days": matched_days,
        "requested_days": len(current),
    }
```

## Сессия B. Исходный ответ с проектными правилами

SHA-256 исходного кода — `caadc6b51abac46d1106859dec6f2dad9916f074b8423cbde6c2a8d914c79eda`.

```python
from collections.abc import Mapping
from datetime import date
from decimal import Decimal, localcontext
from typing import TypedDict


class RevenueComparison(TypedDict):
    current_total: Decimal | None
    prior_total: Decimal | None
    delta: Decimal | None
    growth_pct: Decimal | None
    matched_days: int
    requested_days: int


def compare_year_revenue(
    current: Mapping[date, Decimal], previous: Mapping[date, Decimal]
) -> RevenueComparison:
    """Сравнивает дневную выручку в рублях за одинаковые даты двух лет.

    Суммы и изменение учитывают только пары с данными в обоих периодах.
    Для 29 февраля пары нет. Без пар суммы и изменения равны None.
    При нулевой базе процент равен None. Возвращает также числа найденных
    пар и всех дней текущего периода. Некорректная выручка вызывает ValueError.
    """
    for period_name, revenues in (("current", current), ("previous", previous)):
        for day, revenue in revenues.items():
            if not isinstance(revenue, Decimal) or not revenue.is_finite() or revenue < 0:
                raise ValueError(
                    f"{period_name}, {day}: выручка должна быть конечным "
                    "неотрицательным числом Decimal"
                )

    pairs: list[tuple[Decimal, Decimal]] = []
    for day, current_revenue in current.items():
        try:
            prior_day = day.replace(year=day.year - 1)
        except ValueError:
            continue
        if prior_day in previous:
            pairs.append((current_revenue, previous[prior_day]))

    matched_days = len(pairs)
    current_total = prior_total = delta = growth_pct = None
    if pairs:
        zero = Decimal(0)
        nonzero_revenues = [revenue for pair in pairs for revenue in pair if revenue]
        with localcontext() as context:
            if nonzero_revenues:
                highest_position = max(revenue.adjusted() for revenue in nonzero_revenues)
                lowest_position = min(
                    int(revenue.as_tuple().exponent) for revenue in nonzero_revenues
                )
                # Оставляем место для переноса разрядов при суммировании.
                sum_precision = highest_position - lowest_position + len(str(matched_days)) + 1
                context.prec = max(context.prec, sum_precision)
            current_total = sum((current_revenue for current_revenue, _ in pairs), zero)
            prior_total = sum((prior_revenue for _, prior_revenue in pairs), zero)
            delta = current_total - prior_total
            if prior_total:
                growth_pct = delta * Decimal("1e2") / prior_total

    return {
        "current_total": current_total,
        "prior_total": prior_total,
        "delta": delta,
        "growth_pct": growth_pct,
        "matched_days": matched_days,
        "requested_days": len(current),
    }
```

## Общая проверка в Python 3.12.3

Оба модуля запущены на восьми одинаковых входах. Сверялись все шесть полей словаря или тип ожидаемой ошибки. Выручка передавалась в `Decimal`. Проверка оценивает соответствие предметным правилам проекта.

| Случай | Вход и ожидаемый результат | A, без правил | B, с правилами |
|---|---|---|---|
| Полное покрытие | 125,10 + 74,90 к 100 + 60. Итоги 200 и 160 ₽, Δ 40 ₽, 25%, 2 из 2 | Прошла | Прошла |
| Частичное покрытие | Из двух текущих дат совпала одна. 110 к 100 ₽ даёт 10%, 1 из 2 | Прошла | Прошла |
| Пар нет | Текущий 1 января и прошлогодний 2 января. Четыре денежные и процентные поля равны `None`, 0 из 1 | 0 ₽ в обеих суммах и разности | Прошла |
| База равна нулю | 10 к 0 ₽ на одной совпавшей дате. Δ 10 ₽, процент `None`, 1 из 1 | Прошла | Прошла |
| 29 февраля | 28–29 февраля 2024 к 28 февраля 2023. В расчёте 120 к 100 ₽, 1 из 2 | Прошла | Прошла |
| Неконечная сумма | `Decimal("NaN")` в текущем периоде. Ожидается `ValueError` | Возвратила `NaN` в трёх полях | Прошла |
| Отрицательная сумма | −100 ₽ в базе. Ожидается `ValueError` | Вернула базу −100 ₽ и рост −210% | Прошла |
| Сниженная точность контекста | Точность Decimal 6, 100 000 000,01 к 100 000 000,00 ₽. Ожидается Δ 0,01 ₽ | Потеряла копейку, Δ 0 ₽ | Прошла |
| **Итого** | **8 сценариев** | **4 из 8** | **8 из 8** |

В частичном сценарии текущие даты 1 и 2 января содержали 110 и 950 ₽, прошлогодние 1 и 3 января — 100 и 500 ₽. В високосном сценарии 29 февраля содержало 900 ₽. Оба ответа корректно исключили несопоставленные суммы.

## Вывод

Проектные правила улучшили обработку отсутствующей базы, валидацию выручки и сохранение точности. Без них функция уже удачно отбирала сопоставимые даты, пропускала 29 февраля и обрабатывала нулевую базу. В случае отсутствия пар её нулевые суммы могли выглядеть как наблюдаемый нулевой факт. Ответ с правилами возвращает `None`, показывает покрытие и отклоняет суммы, нарушающие контракт.

Ответ с правилами получился длиннее. Расчёт локальной точности помогает сохранить копейки при изменённом контексте `Decimal`, но увеличивает объём кода. Это единичный парный эксперимент. Результат относится к проверенным сценариям и выбранной задаче.

## Правила первого эксперимента

Содержимое файла AGENTS.md из сессии B воспроизведено дословно.

```markdown
# Правила проекта для Codex

## Role

1. Работай как инженер аналитического приложения. Проверяй бизнес-смысл показателей и воспроизводимость вычислений.

## Context

2. Используй Python 3.12 для расчёта и обучения, pandas для пакетной подготовки данных и TFT из PyTorch Forecasting. Для прототипов интерфейса используй HTML, CSS и JavaScript без сервера.
3. Связывай записи по идентификатору АЗС и календарной дате. Храни факт, прогноз, недельную базу и сценарий как разные типы наблюдений.
4. Суммируй топливо в литрах. Топливную выручку считай по маркам как объём, умноженный на цену, и прибавляй выручку магазина в рублях. Для сетевых итогов суммируй данные выбранных АЗС до расчёта процентов.

## Style

5. Давай публичным функциям аннотации типов и короткую документацию о входах, единицах, возвращаемых значениях и граничных случаях. Используй понятные имена и стандартную библиотеку там, где её достаточно.
6. Отделяй чистые расчёты метрик от ввода-вывода, построения графиков и запуска модели. Функции сравнения не должны менять аргументы.
7. Для денежных значений в небольших чистых расчётах используй Decimal. Строго сохраняй точность до границы отображения. Проверяй входные суммы на конечность и неотрицательность. При нарушении возвращай понятную ошибку ValueError.

## Constraints

8. Запрещено передавать в прогноз факты, которые стали известны после даты выпуска. Добавляй будущие цены, акции или трафик только с явным источником и указанием, что это план или прогноз.
9. Запрещено заменять отсутствующий факт нулём и выдавать сумму суточных квантилей за интервал суммарного прогноза.
10. Сравнивай год к году только пары с фактом по одной и той же АЗС и согласованному правилу дат. Для режима тех же календарных дат 29 февраля без соответствующей даты пропускай. Возвращай число сопоставленных и запрошенных дней. Суммы и изменение считай только по сопоставленным парам.
11. Если сопоставленных пар нет, возвращай None для обеих сумм, абсолютного и процентного изменения. Если пары есть, но базовая выручка равна нулю, возвращай доступные суммы и абсолютное изменение, а процент обозначай None. Процент считай в процентных единицах.
12. Запрещено интерпретировать корреляцию, вес внимания или разницу модельных сценариев как доказанный эффект кампании. До вывода о преимуществах TFT сравни его с недельной базой на одинаковых окнах и уровнях агрегации.

## Format

13. Соблюдай запрошенный контракт файла и формат выдачи. Если просят модуль, верни полный исполняемый код с импортами. Если просят Markdown-документ, укажи источники, допущения и результаты проверки.
14. В отчётах о проверке указывай версии артефактов, конкретные примеры и ожидаемое поведение на границах. Предлагая изменение расчёта, опиши хотя бы один случай, по которому его можно независимо проверить.
```

## Второй эксперимент. React-компонент прогноза

`hw2_react_a` и `hw2_react_b` запущены как новые независимые сессии Codex без истории предыдущих диалогов. Обе получили одинаковый файл задачи. В каталоге A были только входной промпт и сохранённый ответ. В каталоге B дополнительно находился `AGENTS.md` с текущей редакцией правил. Сессии сохраняли код в своих каталогах. Общий прогон выполнен после генерации обоих ответов.

SHA-256 входного промпта — `37e79af30ae96faf89a7a56521ae610a2913532e094875408b20c1e7c67335b8`. SHA-256 правил сессии B — `e5bf099fc9ab5d71ca6f1a408720be3202c2f461bf7d2bd6bea9a88684835963`. [Проверенная редакция AGENTS.md](AGENTS.md)

### Одинаковый промпт

```text
Напиши полный модуль React StationForecast.jsx с именованным экспортом StationForecast. Компонент принимает props stationIds (массив числовых идентификаторов выбранных АЗС), loadForecast(stationIds, {signal}) (возвращает Promise с объектом {total: number | null}) и onExport(result). При изменении выбранных станций загружай и показывай итог выручки в рублях. Без выбранных АЗС запрос не отправляй. Добавь кнопку «Скачать CSV», которая передаёт в onExport отображаемый ответ с числовым итогом. Используй React и браузерные API. Верни один файл JSX без Markdown и CSS.
```

### Сессия A. Исходный ответ без проектных правил

SHA-256 — `972afc6c31bc7a93685ccd931395af725450b2c5d52e70a79e1f4e924e188f8d`.

```jsx
import React, { useEffect, useState } from "react";

const rubles = new Intl.NumberFormat("ru-RU", {
  style: "currency",
  currency: "RUB",
});

export function StationForecast({ stationIds, loadForecast, onExport }) {
  const selectionKey = JSON.stringify(stationIds);
  const hasSelection = stationIds.length > 0;
  const [forecast, setForecast] = useState(null);

  useEffect(() => {
    setForecast(null);

    const selectedIds = JSON.parse(selectionKey);
    if (selectedIds.length === 0) {
      return;
    }

    const controller = new AbortController();

    async function fetchForecast() {
      try {
        const result = await loadForecast(selectedIds, {
          signal: controller.signal,
        });
        if (!controller.signal.aborted) {
          setForecast({ selectionKey, loadForecast, status: "success", result });
        }
      } catch {
        if (!controller.signal.aborted) {
          setForecast({ selectionKey, loadForecast, status: "error" });
        }
      }
    }

    fetchForecast();
    return () => controller.abort();
  }, [selectionKey, loadForecast]);

  const currentForecast =
    forecast?.selectionKey === selectionKey &&
    forecast.loadForecast === loadForecast
      ? forecast
      : null;
  const result = currentForecast?.result;
  const canExport = hasSelection && Number.isFinite(result?.total);

  let message;
  if (!hasSelection) {
    message = "Выберите АЗС для расчёта прогноза.";
  } else if (!currentForecast) {
    message = "Загрузка прогноза…";
  } else if (currentForecast.status === "error") {
    message = "Не удалось загрузить прогноз.";
  } else if (canExport) {
    message = `Прогноз выручки: ${rubles.format(result.total)}`;
  } else {
    message = "Прогноз выручки недоступен.";
  }

  return (
    <div>
      <p role="status">{message}</p>
      <button
        type="button"
        disabled={!canExport}
        onClick={() => {
          if (canExport) {
            onExport(result);
          }
        }}
      >
        Скачать CSV
      </button>
    </div>
  );
}
```

### Сессия B. Исходный ответ с проектными правилами

SHA-256 — `d4d264790da87b4d6471199284b1aca4cd0ebd9cd8c4c2b8e4bec79fda658a4d`.

```jsx
import React, { useEffect, useMemo, useState } from "react";

const rubles = new Intl.NumberFormat("ru-RU", {
  style: "currency",
  currency: "RUB",
});

/**
 * loadForecast получает выбранные АЗС и сигнал отмены. Итог задан в рублях,
 * null означает отсутствие данных. onExport получает исходный ответ с итогом.
 */
export function StationForecast({ stationIds, loadForecast, onExport }) {
  const selectionKey = JSON.stringify(stationIds);
  const request = useMemo(
    () => ({ stationIds: JSON.parse(selectionKey), loadForecast }),
    [selectionKey, loadForecast],
  );
  const [forecast, setForecast] = useState(null);

  useEffect(() => {
    if (request.stationIds.length === 0) {
      return;
    }

    const controller = new AbortController();
    const { signal } = controller;

    async function fetchForecast() {
      try {
        const result = await request.loadForecast(request.stationIds, { signal });
        if (signal.aborted) {
          return;
        }

        const { total } = result;
        if (total !== null && (!Number.isFinite(total) || total < 0)) {
          throw new Error("Некорректный итог выручки.");
        }

        setForecast({ request, result });
      } catch {
        if (!signal.aborted) {
          setForecast({ request, error: true });
        }
      }
    }

    fetchForecast();
    return () => controller.abort();
  }, [request]);

  const currentForecast = forecast?.request === request ? forecast : null;
  const result = currentForecast?.result;
  const canExport = result !== undefined && result.total !== null;

  let message;
  if (stationIds.length === 0) {
    message = "Выберите АЗС.";
  } else if (currentForecast === null) {
    message = "Загружаем прогноз…";
  } else if (currentForecast.error) {
    message = "Не удалось загрузить прогноз выручки.";
  } else if (!canExport) {
    message = "Данных для прогноза выручки нет.";
  } else {
    message = `Прогноз выручки — ${rubles.format(result.total)}`;
  }

  function exportForecast() {
    if (canExport) {
      onExport(result);
    }
  }

  return (
    <section aria-label="Прогноз выручки">
      <p role={currentForecast?.error ? "alert" : "status"}>{message}</p>
      <button type="button" disabled={!canExport} onClick={exportForecast}>
        Скачать CSV
      </button>
    </section>
  );
}
```

### Общая браузерная проверка

Оба исходных модуля собраны одним esbuild и запущены на React 19.3.1 в Chrome 157.0.8103.79. Прогоны использовали одинаковый имитатор API. Порядок завершения запросов был управляемым. Он позволял вернуть старый ответ даже после сигнала отмены и проверить, как компонент защищает текущий результат. Тест сверял экран, состояние кнопки и объект, переданный в `onExport`.

| Сценарий | Ожидаемое поведение | A, без правил | B, с правилами |
|---|---|---|---|
| Пустой список АЗС | Запросов нет, выгрузка недоступна | Прошла | Прошла |
| Успех с АЗС 1 и 3 | Запрос получает оба ID, на экране 6 250 ₽, выгрузка получает тот же объект | Прошла | Прошла |
| Фактический ноль | 0 ₽ отображается и доступен для экспорта | Прошла | Прошла |
| Итог `null` | Видно отсутствие данных, выгрузка недоступна | Прошла | Прошла |
| Смена выбора после успешного ответа | При ожидании нового ответа старый итог скрыт и выгрузка выключена | Прошла | Прошла |
| Запоздалый успешный ответ | Новый итог 3 333 ₽ остаётся вместо старого 1 111 ₽, выгружается новый ответ | Прошла | Прошла |
| Запоздалая ошибка | Ошибка прежнего запроса не заменяет новый результат | Прошла | Прошла |
| Ошибка актуального запроса | Видно сообщение об ошибке, выгрузка выключена | Прошла | Прошла |
| Сброс выбора во время запроса | Запрос отменён, запоздавший результат не отображается | Прошла | Прошла |
| Тот же набор ID в новом массиве | Запрос не повторяется, результат остаётся на экране | Прошла | Прошла |
| Итог −50 ₽ | Некорректная выручка отклонена по правилам проекта, выгрузка недоступна | Кнопка выгрузки доступна | Прошла |
| Итог `NaN` | Ошибка данных отличается от `null`, выгрузка недоступна | Выгрузка отключена, сообщение совпадает с отсутствием данных | Прошла |
| **Итого** | **12 сценариев** | **10 из 12** | **12 из 12** |

Оба результата прошли десять сценариев обычной работы и ошибок запроса. Разница проявилась на двух проверках входных значений, описанных в правилах проекта. Ответ с правилами отдельно проверяет конечность и неотрицательность выручки и показывает ошибку для некорректных чисел. Ответ без правил пропускает отрицательное значение в выгрузку и сообщает о `NaN` как об отсутствии прогноза. Результат относится к одной паре генераций и этому набору проверок.
