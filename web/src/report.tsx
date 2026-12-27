import { useState, useEffect } from "react";
import { CalendarRange, Download, RefreshCw } from "lucide-react";
import { api, day, qty, rub, saveWorkbook } from "./api";
import { Loading } from "./common";
import "./report.css";

type Totals = {
  completed: number;
  comparable: number;
  without_baseline: number;
  different_volume: number;
  late: number;
  planned: string;
  actual: string;
  baseline: string | null;
  matched_actual: string | null;
  savings: string | null;
};

type Boundaries = { start: string; end: string };

type Report = Boundaries & {
  as_of: string;
  company: string;
  totals: Totals;
  months: { month: string; totals: Totals }[];
};

const money = (value: string | null) => (value === null ? "—" : rub(value));

function month(value: string) {
  return new Date(value + "T12:00:00").toLocaleDateString("ru-RU", {
    month: "short",
    year: "numeric",
  });
}

function preset(today: string, offset: number): Boundaries {
  const [year, value] = today.split("-").map(Number);
  const iso = (delta: number, date: number) =>
    new Date(Date.UTC(year, value - 1 + delta, date))
      .toISOString()
      .slice(0, 10);
  return { start: iso(offset, 1), end: offset === -1 ? iso(0, 0) : today };
}

function Months({ data }: { data: Report }) {
  const max = Math.max(
    1,
    ...data.months.flatMap(({ totals }) => [
      Number(totals.planned),
      Number(totals.actual),
    ]),
  );
  const size = (n: string) => ({ width: (Number(n) / max) * 100 + "%" });
  const [empty, showEmpty] = useState(false);
  const filtered = data.months.filter((m) => empty || m.totals.completed);
  return (
    <section className="card monthly">
      <div className="panel between wrap">
        <h2>План и факт по месяцам</h2>
        {data.months.some((m) => !m.totals.completed) && (
          <label className="check">
            <input
              type="checkbox"
              checked={empty}
              onChange={(e) => showEmpty(e.target.checked)}
            />
            Показать пустые месяцы
          </label>
        )}
      </div>
      <div
        className="scroll"
        tabIndex={0}
        role="region"
        aria-label="Результаты по месяцам"
      >
        <table aria-label="План и факт по месяцам">
          <thead>
            <tr>
              <th>Месяц</th>
              <th>Заявки</th>
              <th className="bar-col" aria-hidden="true">
                Расходы
              </th>
              <th>
                <i className="plan-key" />
                План
              </th>
              <th>
                <i className="fact-key" />
                Факт
              </th>
              <th>Сопоставимо</th>
              <th>Экономия</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map(({ month: value, totals: t }) => (
              <tr key={value}>
                <td>{month(value)}</td>
                <td>{qty(t.completed)}</td>
                <td className="bar-col" aria-hidden="true">
                  <div className="report-bars">
                    <div className="plan-key" style={size(t.planned)} />
                    <div className="fact-key" style={size(t.actual)} />
                  </div>
                </td>
                <td>{money(t.planned)}</td>
                <td>{money(t.actual)}</td>
                <td>{qty(t.comparable)}</td>
                <td className={Number(t.savings) < 0 ? "negative" : ""}>
                  {money(t.savings)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Summary({ data }: { data: Report }) {
  const t = data.totals;
  return (
    <>
      <div className="between wrap report-title">
        <h2>{data.company}</h2>
        <span className="muted">
          {day(data.start)} — {day(data.end)}
        </span>
      </div>
      {!t.completed ? (
        <section className="card panel stack">
          <h2>В этот период нет закрытых заявок</h2>
          <p>
            Выберите другие даты или уточните у бухгалтера, все ли поставщики по
            заявке приняты.
          </p>
        </section>
      ) : (
        <>
          <section className="kpis report-kpis">
            <article>
              <span>Закрыто заявок</span>
              <strong>{qty(t.completed)}</strong>
              <small>Строк с опозданием · {qty(t.late)}</small>
            </article>
            <article>
              <span>План закупок</span>
              <strong>{rub(t.planned)}</strong>
              <small>Утверждённые корзины</small>
            </article>
            <article>
              <span>Фактические расходы</span>
              <strong>{rub(t.actual)}</strong>
              <small>С налогом и доставкой</small>
            </article>
            <article
              className={
                Number(t.savings) < 0
                  ? "overrun"
                  : t.savings === null
                    ? ""
                    : "savings"
              }
            >
              <span>Экономия</span>
              <strong>{money(t.savings)}</strong>
              <small>
                Сопоставимо · {qty(t.comparable)} из {qty(t.completed)}
              </small>
            </article>
          </section>
          <section className="card panel stack comparison">
            <h2>Как рассчитана экономия</h2>
            <div className="terms">
              <span>
                База «По приоритету»<b>{money(t.baseline)}</b>
              </span>
              <span>
                Факт по тем же заявкам<b>{money(t.matched_actual)}</b>
              </span>
              <span>
                Без базы для сравнения<b>{qty(t.without_baseline)}</b>
              </span>
              <span>
                Другой объём при наличии базы<b>{qty(t.different_volume)}</b>
              </span>
            </div>
            <p>
              {t.comparable === 0
                ? "Сопоставимых закупок нет. Для сравнения нужен расчёт «По приоритету» с теми же условиями на ту же дату и точное исполнение каждой строки."
                : "Из базы вычтены расходы по заявкам, которые получены в заказанном объёме. Отрицательная сумма означает перерасход."}
            </p>
          </section>
          <Months data={data} />
        </>
      )}
      <p className="muted">
        Учитываем дату регистрации первого полного комплекта актов в часовом
        поясе установки. Исправления меняют суммы в исходном месяце. Выгрузка
        включает все месяцы выбранного периода.
      </p>
    </>
  );
}

export function PeriodReport() {
  const [data, set] = useState<Report>();
  const [range, edit] = useState<Boundaries>({ start: "", end: "" });
  const [selection, select] = useState<Partial<Boundaries>>({});
  const [loading, pending] = useState(true);
  const [saving, busy] = useState(false);
  const [error, fail] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    pending(true);
    fail("");
    const query = selection.start ? "?" + new URLSearchParams(selection) : "";
    api<Report>("/analytics/period" + query, "GET", undefined, signal)
      .then((result) => {
        if (signal.aborted) return;
        set(result);
        edit({ start: result.start, end: result.end });
      })
      .catch((e) => {
        if (!signal.aborted) fail(e.message);
      })
      .finally(() => {
        if (!signal.aborted) pending(false);
      });
    return () => controller.abort();
  }, [selection]);

  const changed =
    data && (data.start !== range.start || data.end !== range.end);
  const download = async () => {
    if (!data || changed || loading) return;
    busy(true);
    fail("");
    try {
      await saveWorkbook(
        "/analytics/period.xlsx?" + new URLSearchParams(range),
        "Закупки-" + range.start + "-" + range.end,
      );
    } catch (e) {
      fail((e as Error).message);
    } finally {
      busy(false);
    }
  };

  return (
    <>
      {data && (
        <form
          className="card panel report-form"
          onSubmit={(e) => {
            e.preventDefault();
            select({ ...range });
          }}
        >
          <div className="report-controls">
            <label>
              Начало периода
              <input
                type="date"
                min="1900-01-01"
                max={range.end || data.as_of}
                required
                value={range.start}
                disabled={loading || saving}
                onChange={(e) => edit({ ...range, start: e.target.value })}
              />
            </label>
            <label>
              Конец периода
              <input
                type="date"
                min={range.start}
                max={data.as_of}
                required
                value={range.end}
                disabled={loading || saving}
                onChange={(e) => edit({ ...range, end: e.target.value })}
              />
            </label>
            <button
              type="submit"
              className="primary"
              disabled={loading || saving}
            >
              {changed ? <CalendarRange /> : <RefreshCw />}
              {changed ? "Показать" : "Обновить"}
            </button>
            <button
              type="button"
              className="workbook"
              disabled={changed || loading || saving}
              onClick={download}
            >
              <Download />
              {saving ? "Готовим…" : "Скачать Excel"}
            </button>
          </div>
          <div
            className="pills"
            role="group"
            aria-label="Быстрый выбор периода"
          >
            {["Этот месяц", "Прошлый месяц", "12 месяцев"].map((label, i) => {
              const dates = preset(data.as_of, [0, -1, -11][i]);
              const active =
                !changed &&
                data.start === dates.start &&
                data.end === dates.end;
              return (
                <button
                  type="button"
                  key={label}
                  aria-pressed={active}
                  className={active ? "active" : ""}
                  disabled={loading || saving}
                  onClick={() => select(dates)}
                >
                  {label}
                </button>
              );
            })}
          </div>
        </form>
      )}
      {error && (
        <div role="alert" className="error">
          {error}{" "}
          {!data && <button onClick={() => select({})}>Повторить</button>}
        </div>
      )}
      {loading ? (
        <Loading />
      ) : (
        data && (
          <>
            {changed && (
              <p role="status" className="notice">
                Даты изменены. Нажмите «Показать», чтобы обновить отчёт.
              </p>
            )}
            <Summary data={data} />
          </>
        )
      )}
    </>
  );
}
