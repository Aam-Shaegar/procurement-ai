import { useState } from "react";
import { Attachments, Transfer } from "./exchange";
import { Reconciliation } from "./settlement";
import {
  ArrowRight,
  Calculator,
  Check,
  ChevronRight,
  Clock3,
  Info,
  Send,
  Undo2,
} from "lucide-react";
import {
  allowed,
  api,
  best,
  day,
  describe,
  has,
  objective,
  phase,
  qty,
  rub,
  version,
  waitForJob,
  when,
  type Context,
  type Result,
} from "./api";
import { Empty, Modal, scenarioName, State } from "./common";

export function SummaryCards({ ctx }: { ctx: Context }) {
  const { work, go } = ctx;
  const { summary, request } = work;
  const chosen = best(work);
  const current = chosen?.baseline;
  const saved =
    chosen && current
      ? (Math.round(100 * Number(current)) -
          Math.round(100 * Number(chosen.body.total.amount))) /
        100
      : null;
  const rate = Math.round((100 * summary.covered) / summary.total);
  return (
    <section className="kpis">
      <article>
        <span>Покрытие заявки</span>
        <strong>{rate}%</strong>
        <small>
          Позиций с ценой · {qty(summary.covered)} из {qty(summary.total)}
        </small>
        <svg className="ring" viewBox="0 0 42 42" aria-hidden="true">
          <circle cx="21" cy="21" r="17" pathLength="100" />
          <circle
            cx="21"
            cy="21"
            r="17"
            pathLength="100"
            strokeDasharray={rate + " 100"}
          />
        </svg>
      </article>
      <article>
        <span>Полная стоимость</span>
        <strong>{chosen ? rub(chosen.body.total.amount) : "—"}</strong>
        <small>
          {chosen
            ? "С доставкой · " + qty(chosen.body.extra) + " шт. сверх заявки"
            : "Нужен расчёт корзины"}
        </small>
      </article>
      <article className="savings">
        <span>Плановая экономия</span>
        <strong>{saved !== null ? rub(saved) : "—"}</strong>
        <small>
          {current
            ? "К варианту за " + rub(current)
            : "Нужен сопоставимый текущий вариант"}
        </small>
      </article>
      <button className="kpi" onClick={() => go("review")}>
        <span>Спорные позиции</span>
        <strong>{qty(summary.disputed)}</strong>
        <small>
          {Object.keys(request.batches).length} из {request.suppliers.length}{" "}
          прайсов загружено
        </small>
        <ChevronRight />
      </button>
    </section>
  );
}

export function CalculatorDialog({
  ctx,
  close,
}: {
  ctx: Context;
  close: () => void;
}) {
  const { work, run, refresh, go, busy } = ctx;
  return (
    <Modal title="Рассчитать корзину" close={close}>
      <form
        className="modalbody stack"
        onSubmit={(e) => {
          e.preventDefault();
          const inputs = new FormData(e.currentTarget);
          const policy = {
            tolerance: Number(inputs.get("tolerance")),
            penalty: String(inputs.get("penalty")),
            split: inputs.has("split"),
            objective: inputs.get("objective"),
            seconds: Number(inputs.get("seconds")),
          };
          close();
          go("scenarios");
          run(async () => {
            const { job } = await api<{ job: string }>("/scenarios", "POST", {
              ...version(work),
              policy,
              key: crypto.randomUUID(),
            });
            await waitForJob(job, refresh);
          }, "Расчёт завершён");
        }}
      >
        <label>
          Цель расчёта
          <select name="objective">
            {Object.entries(objective).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </label>
        <div className="formgrid">
          <label>
            Допуск излишка, %
            <input
              type="number"
              name="tolerance"
              defaultValue={5}
              min={0}
              max={100}
              required
            />
          </label>
          <label>
            Штраф, ₽ за лишнюю шт.
            <input
              type="number"
              name="penalty"
              step=".01"
              defaultValue={0}
              min={0}
              required
            />
          </label>
        </div>
        <label>
          Лимит времени, с
          <input
            type="number"
            min="0.001"
            max={120}
            step="any"
            name="seconds"
            defaultValue={15}
            required
          />
        </label>
        <label className="check">
          <input name="split" type="checkbox" />
          Разрешить дробление строки
        </label>
        <p className="notice">
          <Info />
          Порядок приоритета · {work.request.suppliers.join(" → ")}. Сначала
          максимизируем число покрытых позиций.
        </p>
        <button className="primary" disabled={busy}>
          <Calculator />
          Рассчитать
        </button>
      </form>
    </Modal>
  );
}

function Details({ result }: { result: Result }) {
  const { body, policy } = result;
  return (
    <>
      {!result.active && (
        <p className="warning">
          Срок цены или заявки истёк. Для нового заказа обновите условия.
        </p>
      )}
      <div className="terms">
        <span>
          Стоимость<b>{rub(body.total.amount)}</b>
        </span>
        <span>
          Доставка в сумме
          <b>
            {body.status === "incomplete"
              ? "Не определена"
              : rub(body.rows.reduce((s, r) => s + Number(r.delivery), 0))}
          </b>
        </span>
        <span>
          Излишек<b>{qty(body.extra)} шт.</b>
        </span>
        <span>
          Штраф<b>{rub(body.penalty)}</b>
        </span>
      </div>
      <p>
        Допуск {policy.tolerance}% ·{" "}
        {policy.split ? "Дробление разрешено" : "Без дробления"} · Версия{" "}
        {result.revision}
      </p>
      <p className="muted">
        Нижняя граница{" "}
        {body.bound !== null ? rub(body.bound) : "не установлена"} · Разрыв{" "}
        {body.gap !== null ? rub(body.gap) : "не установлен"}
      </p>
      <div className="scroll">
        <table className="allocation">
          <thead>
            <tr>
              <th>Позиция</th>
              <th>Поставщик</th>
              <th>Артикул</th>
              <th>Уп.</th>
              <th>Шт.</th>
              <th>Товары</th>
              <th>Доставка</th>
              <th>Прибытие</th>
            </tr>
          </thead>
          <tbody>
            {body.rows.map((row) => (
              <tr key={row.code + row.offer}>
                <td data-name="Позиция">{row.code}</td>
                <td data-name="Поставщик">{row.supplier}</td>
                <td data-name="Артикул">{row.sku}</td>
                <td data-name="Упаковок">{qty(row.packs)}</td>
                <td data-name="Штук">{qty(row.units)}</td>
                <td data-name="Товары">{rub(row.goods)}</td>
                <td data-name="Доставка">{rub(row.delivery)}</td>
                <td data-name="Прибытие">{day(row.arrival)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {Object.entries(body.uncovered).map(([code, n]) => (
        <p className="error" key={code}>
          Не покрыто · {code} · {qty(n)} шт.
        </p>
      ))}
      <details open={Object.keys(body.reasons).length > 0}>
        <summary>
          Ограничения и исключения ({Object.keys(body.reasons).length})
        </summary>
        {Object.entries(body.reasons).map(([k, v]) => (
          <p className="reason" key={k}>
            <b>
              {k === "solver"
                ? "Расчёт"
                : k === "coverage"
                  ? "Покрытие"
                  : k.includes(" / ")
                    ? k.slice(0, k.lastIndexOf(" / "))
                    : k}
            </b>{" "}
            · {v}
          </p>
        ))}
      </details>
    </>
  );
}

function SubmitChoice({
  ctx,
  result,
  close,
}: {
  ctx: Context;
  result: Result;
  close: () => void;
}) {
  return (
    <Modal title="Передать руководителю" close={close}>
      <form
        className="modalbody stack"
        onSubmit={(e) => {
          e.preventDefault();
          const comment = new FormData(e.currentTarget).get("comment");
          close();
          ctx.run(async () => {
            await api("/submissions", "POST", {
              ...version(ctx.work),
              scenario: result.id,
              comment,
            });
            await ctx.refresh();
            ctx.go("approval");
          }, "Версия передана на согласование");
        }}
      >
        <h3>
          {scenarioName(result)} · {rub(result.body.total.amount)}
        </h3>
        <State name={result.body.status} />
        <label>
          Почему выбран этот вариант
          <textarea
            name="comment"
            maxLength={1000}
            required
            placeholder="Срок, цена, допустимый излишек…"
          />
        </label>
        <button className="primary">
          <Send />
          Передать на согласование
        </button>
      </form>
    </Modal>
  );
}

export function Scenarios({
  ctx,
  compact = false,
}: {
  ctx: Context;
  compact?: boolean;
}) {
  const { work, user, go } = ctx;
  const [detail, show] = useState<Result>();
  const [submit, choose] = useState<Result>();
  const [calculator, calculate] = useState(false);
  const can = has(user, "buyer") && work.request.phase === "ready";
  const selected = best(work);
  const all = work.scenarios.filter((s) => s.revision === work.request.number);
  const amounts = all.filter(allowed).map((r) => Number(r.body.total.amount));
  const max = Math.max(1, ...amounts);
  const rows = compact
    ? [
        ...new Map(
          all
            .slice()
            .reverse()
            .map((r) => [scenarioName(r), r]),
        ).values(),
      ]
        .sort(
          (a, b) =>
            Number(b.id === selected?.id) - Number(a.id === selected?.id),
        )
        .slice(0, 4)
    : all;
  return (
    <>
      <section className="card">
        <div className="blockhead">
          <div>
            <h2>Сценарии заказа</h2>
            <p>
              {work.request.budget
                ? "Бюджет " + rub(work.request.budget)
                : "Бюджет не задан"}{" "}
              · Версия {work.request.number}
            </p>
          </div>
          {compact ? (
            <button className="ghost" onClick={() => go("scenarios")}>
              Все расчёты <ArrowRight />
            </button>
          ) : (
            has(user, "buyer") &&
            ["ready", "review"].includes(work.request.phase) && (
              <button onClick={() => calculate(true)}>
                <Calculator />
                Новый расчёт
              </button>
            )
          )}
        </div>
        {rows.length ? (
          rows.map((r) => (
            <div
              className={"scenario " + (r.id === selected?.id ? "best" : "")}
              key={r.id}
            >
              <button className="link" onClick={() => show(r)}>
                <b>{scenarioName(r)}</b>
                <small>
                  Допуск {r.policy.tolerance}% ·{" "}
                  {r.body.rows.length
                    ? Array.from(
                        new Set(r.body.rows.map((p) => p.supplier)),
                      ).join(", ")
                    : "Нет позиций"}
                </small>
              </button>
              <div className="track">
                <span
                  style={{
                    width: (100 * Number(r.body.total.amount)) / max + "%",
                  }}
                />
              </div>
              <div className="sum">
                <strong>{rub(r.body.total.amount)}</strong>
                <small>{qty(r.body.extra)} шт. сверх заявки</small>
              </div>
              {r.active ? (
                <State name={r.body.status} />
              ) : (
                <span className="warning">Срок истёк</span>
              )}
              {can && allowed(r) && !compact ? (
                <button
                  aria-label={"Передать " + scenarioName(r)}
                  onClick={() => choose(r)}
                >
                  <Send />
                  Передать
                </button>
              ) : (
                <button
                  aria-label={"Открыть " + scenarioName(r)}
                  className="icon"
                  onClick={() => show(r)}
                >
                  <ChevronRight />
                </button>
              )}
            </div>
          ))
        ) : (
          <Empty>
            Нет расчётов для этой версии. Загрузите прайсы и проверьте
            соответствия.
          </Empty>
        )}
      </section>
      {!compact &&
        work.scenarios.some((s) => s.revision !== work.request.number) && (
          <section className="card panel">
            <h2>Предыдущие версии</h2>
            {work.scenarios
              .filter((s) => s.revision !== work.request.number)
              .map((r) => (
                <button className="history" key={r.id} onClick={() => show(r)}>
                  <Clock3 />
                  Версия {r.revision} · {scenarioName(r)} ·{" "}
                  {rub(r.body.total.amount)} <ChevronRight />
                </button>
              ))}
          </section>
        )}
      {detail && (
        <Modal title={scenarioName(detail)} wide close={() => show(undefined)}>
          <div className="modalbody stack">
            <State name={detail.body.status} />
            <Details result={detail} />
            {can &&
              allowed(detail) &&
              detail.revision === work.request.number && (
                <button
                  className="primary"
                  onClick={() => {
                    choose(detail);
                    show(undefined);
                  }}
                >
                  <Send />
                  Передать руководителю
                </button>
              )}
          </div>
        </Modal>
      )}
      {submit && (
        <SubmitChoice
          ctx={ctx}
          result={submit}
          close={() => choose(undefined)}
        />
      )}
      {calculator && (
        <CalculatorDialog ctx={ctx} close={() => calculate(false)} />
      )}
    </>
  );
}

export function Approval({ ctx }: { ctx: Context }) {
  const { work, user, refresh, run, busy } = ctx;
  const [note, setNote] = useState("");
  const selected = work.scenarios.find((s) => s.id === work.request.selected);
  const decide = (approve: boolean) =>
    run(
      async () => {
        await api("/approvals", "POST", {
          ...version(work),
          scenario: selected?.id,
          comment: note,
          approve,
        });
        setNote("");
        await refresh();
      },
      approve ? "Корзина утверждена" : "Заявка возвращена на проверку",
    );
  return (
    <>
      <section className="card panel stack">
        <div className="between">
          <h2>Согласование версии {work.request.number}</h2>
          <State name={work.request.phase} />
        </div>
        {selected ? (
          <>
            <div className="between wrap">
              <h3>{scenarioName(selected)}</h3>
              <State name={selected.body.status} />
            </div>
            <Details result={selected} />
          </>
        ) : (
          <Empty>Для этой версии не выбран сценарий</Empty>
        )}
        {work.decisions.map((d, i) => (
          <div key={i} className="comment">
            <strong>
              {d.actor} · {phase[d.phase]}
            </strong>
            <small>
              {when(d.created)} · версия {d.revision}
            </small>
            <p>{d.note}</p>
          </div>
        ))}
        {has(user, "manager") && work.request.phase === "pending" && (
          <>
            <label>
              Комментарий к решению
              <textarea
                required
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder="Укажите основание утверждения или возврата"
              />
            </label>
            <div className="actions wrap">
              <button
                disabled={
                  busy || !note.trim() || !selected || !allowed(selected)
                }
                className="primary"
                onClick={() => decide(true)}
              >
                <Check />
                Утвердить
              </button>
              <button
                disabled={busy || !note.trim()}
                onClick={() => decide(false)}
              >
                <Undo2 />
                Вернуть на доработку
              </button>
            </div>
          </>
        )}
      </section>
      <Transfer ctx={ctx} />
      <Reconciliation ctx={ctx} />
      <Attachments work={work} />
      <section className="card panel">
        <h2>Изменения версий</h2>
        {work.history.map((h) => (
          <div className="history" key={h.number}>
            <b>v{h.number}</b>
            <span>{describe(h.changes)}</span>
            <small>
              {h.editor} · {when(h.created)}
            </small>
          </div>
        ))}
      </section>
    </>
  );
}
