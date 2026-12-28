import { useEffect, useState } from "react";
import { ClipboardCheck, RefreshCw } from "lucide-react";
import {
  api,
  day,
  has,
  qty,
  unit,
  rub,
  when,
  type Context,
  type Allocation,
} from "./api";
import { Loading, Modal } from "./common";
import { Pilot } from "./pilot";
import { PeriodReport } from "./report";

type Actual = {
  code: string;
  offer: string;
  units: string | number;
  goods: string;
  delivery: string;
  arrived: string;
};
type Difference = {
  code: string;
  offer: string;
  missing: number;
  excess: number;
  late: number;
  unit_price_delta: string | null;
  delivery_delta: string;
  goods_delta: string;
};
type Supplier = {
  id: string;
  supplier: string;
  number: string;
  plan: Allocation[];
  version: number | null;
  reference: string | null;
  actual: string | null;
  payload: { command: { rows: Actual[] }; differences: Difference[] } | null;
};
type Report = {
  today: string;
  suppliers: Supplier[];
  totals: {
    complete: boolean;
    comparable: boolean;
    planned: string;
    baseline: string | null;
    actual: string;
    missing: number;
    excess: number;
    late: number;
    savings: string | null;
    deviation: string | null;
  };
  history: {
    supplier: string;
    version: number;
    actual: string;
    reference: string;
    note: string;
    actor: string;
    recorded: string;
  }[];
};
type Analytics = {
  by_unit: Record<string, { missing: number; excess: number }>;
  requests: number;
  completed: number;
  comparable: number;
  awaiting: number;
  actual: string;
  realized: string | null;
  late: number;
  missing: number;
  excess: number;
  manual: number;
  manual_ratio: number | null;
  pairs: number;
  corrections: number;
  correction_ratio: number | null;
  amended: number;
};

function RecordReceipt({
  document: doc,
  measure,
  today,
  close,
  update,
}: {
  document: Supplier;
  measure: string;
  today: string;
  close: () => void;
  update: () => Promise<void>;
}) {
  const [offset, page] = useState(0);
  const [rows, set] = useState<Actual[]>(() => {
    const saved = new Map(
      doc.payload?.command.rows.map((r) => [
        JSON.stringify([r.code, r.offer]),
        r,
      ]),
    );
    return doc.plan.map(
      (r) =>
        saved.get(JSON.stringify([r.code, r.offer])) || {
          code: r.code,
          offer: r.offer,
          units: "",
          goods: "",
          delivery: "",
          arrived: today,
        },
    );
  });
  const [key] = useState(() => crypto.randomUUID());
  const [error, fail] = useState("");
  const [busy, saving] = useState(false);
  const fill = () =>
    set(
      doc.plan.map((r) => ({
        code: r.code,
        offer: r.offer,
        units: r.units,
        goods: r.goods,
        delivery: r.delivery,
        arrived: today,
      })),
    );
  const change = (i: number, fields: Partial<Actual>) =>
    set((old) => old.map((r, j) => (i === j ? { ...r, ...fields } : r)));
  const save = async (form: HTMLFormElement) => {
    const data = new FormData(form);
    const invalid = rows.findIndex(
      (r) => r.units === "" || !r.goods || !r.arrived || !r.delivery,
    );
    if (invalid >= 0) {
      page(Math.floor(invalid / 25) * 25);
      fail("Заполните все строки черновика");
      return;
    }
    saving(true);
    try {
      await api("/acceptances", "POST", {
        draft: doc.id,
        key,
        reference: data.get("reference"),
        previous: doc.version || 0,
        note: data.get("note") || "",
        rows: rows.map((r) => ({ ...r, units: Number(r.units) })),
      });
      await update();
      close();
    } catch (e) {
      fail((e as Error).message);
    } finally {
      saving(false);
    }
  };
  return (
    <Modal
      title={"Приёмка · " + doc.supplier + " · № " + doc.number}
      close={close}
      wide
    >
      <form
        className="modalbody stack"
        onSubmit={(e) => {
          e.preventDefault();
          save(e.currentTarget);
        }}
      >
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
        <label>
          Документ приёмки
          <input
            name="reference"
            maxLength={96}
            required
            defaultValue={doc.reference || ""}
          />
        </label>
        {doc.version ? (
          <label>
            Причина исправления
            <textarea name="note" maxLength={1000} required />
          </label>
        ) : (
          <button type="button" onClick={fill}>
            Заполнить по плану на сегодня
          </button>
        )}
        <small>
          Укажите полный итог по документу, включая нулевые поставки. Суммы в
          рублях с налогом за всю строку.
        </small>
        {rows.slice(offset, offset + 25).map((row, position) => {
          const index = offset + position;
          const planned = doc.plan[index];
          return (
            <div key={index} className="comment stack">
              <strong>
                {row.code} · {planned.sku}
              </strong>
              <small>
                План · {qty(planned.units)} {measure} · товары{" "}
                {rub(planned.goods)} · доставка {rub(planned.delivery)} ·{" "}
                {day(planned.arrival)}
              </small>
              <div className="formgrid">
                <label>
                  Принято, {measure}
                  <input
                    type="number"
                    step={1}
                    min={0}
                    required
                    value={row.units}
                    onChange={(e) => change(index, { units: e.target.value })}
                  />
                </label>
                <label>
                  Дата приёмки
                  <input
                    type="date"
                    required
                    max={today}
                    value={row.arrived}
                    onChange={(e) => change(index, { arrived: e.target.value })}
                  />
                </label>
                <label>
                  Товары, ₽
                  <input
                    type="number"
                    step="0.01"
                    min={0}
                    required
                    value={row.goods}
                    onChange={(e) => change(index, { goods: e.target.value })}
                  />
                </label>
                <label>
                  Доставка, ₽
                  <input
                    type="number"
                    step="0.01"
                    min={0}
                    required
                    value={row.delivery}
                    onChange={(e) =>
                      change(index, { delivery: e.target.value })
                    }
                  />
                </label>
              </div>
            </div>
          );
        })}
        {rows.length > 25 && (
          <div className="between">
            <button
              type="button"
              disabled={!offset}
              onClick={() => page(offset - 25)}
            >
              Назад
            </button>
            <small>
              {offset + 1}–{Math.min(offset + 25, rows.length)} из {rows.length}
            </small>
            <button
              type="button"
              disabled={offset + 25 >= rows.length}
              onClick={() => page(offset + 25)}
            >
              Далее
            </button>
          </div>
        )}
        <button type="submit" className="primary" disabled={busy}>
          <ClipboardCheck />
          Подтвердить приёмку
        </button>
      </form>
    </Modal>
  );
}

export function Reconciliation({ ctx }: { ctx: Context }) {
  const { user, work } = ctx;
  const measure = unit(work.request);
  const [data, set] = useState<Report>();
  const [error, fail] = useState("");
  const [editing, edit] = useState<Supplier>();
  const active =
    ["sent", "received"].includes(work.request.phase) &&
    has(user, "accountant", "buyer", "manager");
  const path = "/acceptances?request_id=" + encodeURIComponent(work.request.id);
  const load = () =>
    api<Report>(path).then((d) => {
      set(d);
      fail("");
    });
  useEffect(() => {
    if (active) load().catch((e) => fail(e.message));
  }, [path, active, work.request.updated]);
  if (!active) return null;
  const t = data?.totals;
  return (
    <section className="card panel stack">
      <div className="between wrap">
        <h2>План и приёмка</h2>
        <button onClick={() => ctx.run(load)}>Обновить сверку</button>
      </div>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {t && data ? (
        <>
          <div className="terms">
            <span>
              План<b>{rub(t.planned)}</b>
            </span>
            <span>
              Принято на сумму<b>{rub(t.actual)}</b>
            </span>
            <span>
              Отклонение<b>{t.deviation === null ? "—" : rub(t.deviation)}</b>
            </span>
            <span>
              Экономия<b>{t.savings === null ? "—" : rub(t.savings)}</b>
            </span>
          </div>
          <p>
            {!t.complete
              ? "Ожидается приёмка по всем заказам"
              : t.baseline === null
                ? "Нет сопоставимого текущего варианта за дату расчёта"
                : !t.comparable
                  ? "Количество изменилось, экономия не учитывается"
                  : "Сравнение с текущим вариантом за " + rub(t.baseline)}
          </p>
          <small>
            Недостача {qty(t.missing)} {measure} · сверх плана {qty(t.excess)}{" "}
            {measure} · опоздали {t.late} строк
          </small>
          {data.suppliers.map((d) => (
            <div key={d.id} className="stack comment">
              <div className="between wrap">
                <strong>
                  {d.supplier} · № {d.number} ·{" "}
                  {d.reference
                    ? d.reference + " · " + rub(d.actual!)
                    : "нет приёмки"}
                </strong>
                {has(user, "accountant") && (
                  <button onClick={() => edit(d)}>
                    {d.version ? "Исправить приёмку" : "Внести приёмку"}
                  </button>
                )}
              </div>
              {d.payload && (
                <details>
                  <summary>Отклонения от заказа</summary>
                  {d.payload.differences.map((r, i) => (
                    <div className="history" key={i}>
                      <strong>{r.code}</strong>
                      <span>
                        Недостача {qty(r.missing)} {measure} · сверх плана{" "}
                        {qty(r.excess)} {measure} · опоздание {r.late} дн.
                      </span>
                      <small>
                        Цена за {measure}{" "}
                        {r.unit_price_delta === null
                          ? "—"
                          : rub(r.unit_price_delta)}{" "}
                        · товары {rub(r.goods_delta)} · доставка{" "}
                        {rub(r.delivery_delta)}
                      </small>
                    </div>
                  ))}
                </details>
              )}
            </div>
          ))}
          {!!data.history.length && (
            <details>
              <summary>История приёмки</summary>
              {data.history.map((h, i) => (
                <div className="history" key={i}>
                  <b>
                    {h.supplier} · v{h.version}
                  </b>
                  <span>
                    {h.reference} · {rub(h.actual)} {h.note}
                  </span>
                  <small>
                    {h.actor} · {when(h.recorded)}
                  </small>
                </div>
              ))}
            </details>
          )}
          {editing && (
            <RecordReceipt
              measure={measure}
              document={editing}
              today={data.today}
              close={() => edit(undefined)}
              update={async () => {
                await load();
                await ctx.refresh();
              }}
            />
          )}
        </>
      ) : (
        !error && <Loading />
      )}
    </section>
  );
}

function amounts(data: Analytics, field: "missing" | "excess") {
  const values = Object.entries(data.by_unit || {}).map(
    ([name, value]) => qty(value[field]) + " " + name,
  );
  return values.length ? values.join(" · ") : qty(data[field]) + " шт.";
}

export function Analytics({ canCompare }: { canCompare: boolean }) {
  const [mode, show] = useState<"all" | "period" | "pilot">("all");
  return (
    <>
      <div className="between wrap">
        <h1>Итоги закупок</h1>
        <div className="report-switch" role="group" aria-label="Отчёт">
          <button aria-pressed={mode === "all"} onClick={() => show("all")}>
            Всё время
          </button>
          <button
            aria-pressed={mode === "period"}
            onClick={() => show("period")}
          >
            За период
          </button>
          {canCompare && (
            <button
              aria-pressed={mode === "pilot"}
              onClick={() => show("pilot")}
            >
              Пилот
            </button>
          )}
        </div>
      </div>
      {mode === "pilot" && canCompare ? (
        <Pilot />
      ) : mode === "period" ? (
        <PeriodReport />
      ) : (
        <AllTime />
      )}
    </>
  );
}

function AllTime() {
  const [data, set] = useState<Analytics>();
  const [error, fail] = useState("");
  const load = () =>
    api<Analytics>("/analytics")
      .then((d) => {
        set(d);
        fail("");
      })
      .catch((e) => fail(e.message));
  useEffect(() => {
    load();
  }, []);
  return (
    <>
      <div className="between wrap">
        <p className="muted">Сводка с начала работы компании</p>
        <button onClick={load}>
          <RefreshCw />
          Обновить
        </button>
      </div>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {data ? (
        <>
          <section className="kpis">
            <article>
              <span>Завершено</span>
              <strong>{qty(data.completed)}</strong>
              <small>Из {qty(data.requests)} заявок</small>
            </article>
            <article>
              <span>Расходы по факту</span>
              <strong>{rub(data.actual)}</strong>
              <small>С доставкой и налогом</small>
            </article>
            <article
              className={Number(data.realized) < 0 ? "overrun" : "savings"}
            >
              <span>Реализованная экономия</span>
              <strong>
                {data.realized === null ? "—" : rub(data.realized)}
              </strong>
              <small>Сопоставимых закупок · {data.comparable}</small>
            </article>
            <article>
              <span>Ручная проверка</span>
              <strong>
                {data.manual_ratio === null
                  ? "—"
                  : qty(data.manual_ratio * 100) + "%"}
              </strong>
              <small>
                {qty(data.manual)} из {qty(data.pairs)} пар
              </small>
            </article>
          </section>
          <section className="card panel stack">
            <h2>Исполнение заказов</h2>
            <div className="terms">
              <span>
                Ждут приёмку<b>{data.awaiting}</b>
              </span>
              <span>
                Недопоставка<b>{amounts(data, "missing")}</b>
              </span>
              <span>
                Сверх плана<b>{amounts(data, "excess")}</b>
              </span>
              <span>
                С опозданием<b>{qty(data.late)} строк</b>
              </span>
            </div>
            <p>
              Учитывается последняя приёмка по каждому заказу. Для экономии
              нужны все поставщики, исполнение без изменения количества и расчёт
              текущего варианта с теми же условиями на ту же дату.
            </p>
            <p className="muted">
              Доля исправленных пар ·{" "}
              {data.correction_ratio === null
                ? "—"
                : qty(data.correction_ratio * 100) + "%"}{" "}
              ({qty(data.amended)} из {qty(data.manual)}). Отменено решений ·{" "}
              {qty(data.corrections)}. Показатели собраны за всё время работы
              организации.
            </p>
          </section>
        </>
      ) : (
        !error && <Loading />
      )}
    </>
  );
}
