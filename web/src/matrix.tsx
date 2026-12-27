import { useEffect, useState } from "react";
import {
  BadgeCheck,
  ChevronLeft,
  ChevronRight,
  ClipboardCheck,
  Info,
  PenLine,
  Search,
  SlidersHorizontal,
} from "lucide-react";
import {
  api,
  best,
  day,
  has,
  qty,
  rub,
  verdict,
  version,
  when,
  type Context,
  type Matrix,
  type Match,
  type Money,
  type Offer,
  type Row,
  type Pair,
  type Spec,
  type MetricSpec,
  unit,
} from "./api";
import { Empty, Loading, Modal, State } from "./common";

const scopes = [
  ["all", "Все позиции"],
  ["review", "Спорные"],
  ["uncovered", "Без покрытия"],
  ["missing", "Без цены"],
  ["expired", "Просроченные"],
];
const fieldNames: Record<keyof MetricSpec, string> = {
  kind: "Вид",
  diameter: "Диаметр, мм",
  length: "Длина, мм",
  strength: "Класс прочности",
  standard: "Стандарт",
  coating: "Покрытие",
  pitch: "Шаг, мм",
};
function priceText(price: Money | null) {
  if (!price) return "Нет цены";
  return price.currency === "RUB"
    ? rub(price.amount)
    : qty(price.amount) + " " + price.currency;
}
type Property = {
  name: string;
  expected: string | number;
  actual: string | number;
  different: boolean;
  analog?: boolean;
};
function compare(reference: Spec, actual: Spec): Property[] {
  if ("properties" in reference && "properties" in actual) {
    const values = new Map(actual.properties);
    const fields: [string, string, string][] = [
      ["Код заказчика", reference.reference, actual.reference],
      ["Единица", reference.unit, actual.unit],
      ...reference.properties.map(([key, value]): [string, string, string] => [
        key,
        value,
        values.get(key) ?? "",
      ]),
    ];
    return fields.map(([name, expected, actual]) => ({
      name,
      expected,
      actual,
      different: actual !== expected,
    }));
  }
  if ("properties" in reference || "properties" in actual)
    return [
      {
        name: "Категория",
        expected: "По заявке",
        actual: "Другая категория",
        different: true,
      },
    ];
  return (Object.keys(fieldNames) as (keyof MetricSpec)[])
    .filter((key) => reference[key] || actual[key])
    .map((key) => ({
      name: fieldNames[key],
      expected: reference[key] ?? "",
      actual: actual[key] ?? "",
      different:
        !!reference[key] &&
        (key === "pitch"
          ? Number(reference.pitch) !== Number(actual.pitch)
          : reference[key] !== actual[key]),
      analog: key === "coating" && !!actual.coating,
    }));
}

function Comparison({ reference, offer }: { reference: Spec; offer: Offer }) {
  return (
    <table className="spec">
      <thead>
        <tr>
          <th>Характеристика</th>
          <th>Эталон</th>
          <th>Прайс</th>
        </tr>
      </thead>
      <tbody>
        {compare(reference, offer.spec).map((field) => (
          <tr key={field.name} className={field.different ? "diff" : ""}>
            <td>{field.name}</td>
            <td>{field.expected || "—"}</td>
            <td>{field.actual || "Нет данных"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function ReviewPanel({
  ctx,
  row,
  initial,
  close,
  advance,
}: {
  ctx: Context;
  row: Row;
  initial?: string;
  close: () => void;
  advance?: () => void;
}) {
  const { work, user, refresh } = ctx;
  const [data, setData] = useState<Match>();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [selected, select] = useState(initial || "");
  const [note, setNote] = useState("");
  useEffect(() => {
    let active = true;
    api<Match>("/matches", "POST", {
      ...version(work),
      code: row.code,
      offer: initial,
    })
      .then((m) => {
        if (active) setData(m);
      })
      .catch((e) => {
        if (active) setError(e.message);
      });
    return () => {
      active = false;
    };
  }, [work, row.code, initial]);
  const pair = selected
    ? data?.pairs.find((p) => p.offer.id === selected)
    : data?.pairs[0];
  const historic = pair ? data?.evidence.prices[pair.offer.id] : undefined;
  const original = data?.evidence.rows.find((r) => r.id === pair?.offer.id);
  const offer = pair?.offer;
  const blocked = (action: string) => {
    if (!offer || !["exact", "analog"].includes(action)) return false;
    return compare(row.body.spec, offer.spec).some(
      (field) => field.different && !(action === "analog" && field.analog),
    );
  };
  const decide = async (action: string) => {
    if (!offer) return;
    setLoading(true);
    setError("");
    try {
      await api("/reviews", "POST", {
        ...version(work),
        choices: [{ code: row.code, offer: offer.id, note, verdict: action }],
      });
      await refresh();
      close();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  };
  return (
    <Modal title="Проверка соответствия" wide close={close}>
      <section className="modalbody">
        <div className="between">
          <div>
            <span className="eyebrow">
              {row.code} · {qty(row.body.quantity)} {unit(row.body.spec)}
            </span>
            <h2>{row.body.name}</h2>
          </div>
          {advance && (
            <button onClick={advance} className="ghost">
              Следующая строка <ChevronRight />
            </button>
          )}
        </div>
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
        {!data && !error ? (
          <Loading />
        ) : data && pair && offer ? (
          <>
            {data.count > data.pairs.length && (
              <p className="muted">
                Показано {data.pairs.length} из {qty(data.count)}. Откройте
                нужную цену в матрице для проверки её строки.
              </p>
            )}
            <div className="pills pick">
              {data.pairs.map((p) => (
                <button
                  key={p.offer.id}
                  onClick={() => {
                    select(p.offer.id);
                    setError("");
                    setNote("");
                  }}
                  className={offer.id === p.offer.id ? "active" : ""}
                  aria-pressed={offer.id === p.offer.id}
                >
                  {p.offer.supplier} · {p.offer.sku}
                </button>
              ))}
            </div>
            <div className="between">
              <strong>{offer.name}</strong>
              <State name={pair.verdict} />
            </div>
            <p className="notice">
              <Info />
              {pair.reason}
            </p>
            {historic && (
              <div
                className={historic.status === "review" ? "warning" : "muted"}
              >
                {historic.status === "insufficient"
                  ? "Для сравнения цены нужно от трёх сопоставимых поставок. Найдено " +
                    historic.count
                  : (historic.status === "review"
                      ? "Проверьте отклонение цены"
                      : "Цена в обычном диапазоне") +
                    " · медиана за " +
                    unit(row.body.spec) +
                    " " +
                    rub(historic.median!) +
                    " · " +
                    historic.count +
                    " поставок"}
                {historic.sources?.length ? (
                  <details>
                    <summary>Исходные сделки</summary>
                    {historic.sources.map((s, i) => (
                      <div key={i}>{s}</div>
                    ))}
                  </details>
                ) : null}
              </div>
            )}
            <Comparison reference={row.body.spec} offer={offer} />
            <div className="terms">
              <span>
                Цена за упаковку
                <b>
                  {offer.price
                    ? qty(offer.price.amount) + " " + offer.price.currency
                    : "Нет цены"}
                </b>
              </span>
              <span>
                Доставка
                <b>
                  {offer.freight
                    ? qty(offer.freight.amount) + " " + offer.freight.currency
                    : "Не указана"}
                </b>
              </span>
              <span>
                Действует до<b>{day(offer.valid)}</b>
              </span>
              <span>
                Прибытие<b>{day(offer.arrival)}</b>
              </span>
            </div>
            <details>
              <summary>Исходная ячейка · {offer.source}</summary>
              <p className="muted">
                Файл {original?.file} · строка {original?.ordinal}
              </p>
              {original?.headers.map((label, i) => (
                <div className="between evidence" key={i}>
                  <span>{label}</span>
                  <b>{original.original[i] || "—"}</b>
                </div>
              ))}
              <p>
                Остаток {offer.stock} уп. · минимум {offer.minimum} · кратность{" "}
                {offer.step} · НДС{" "}
                {offer.included ? "включён" : "сверху " + offer.vat + "%"}
              </p>
            </details>
            <details>
              <summary>
                История решений · {data.evidence.history.length}
              </summary>
              {data.evidence.history.map((h) => (
                <p key={h.revision + h.offer}>
                  {when(h.created)} · {h.actor} · {verdict[h.verdict]} ·{" "}
                  {h.note}
                </p>
              ))}
            </details>
            <p className="muted">
              Правила {data.evidence.rules} ·{" "}
              {"properties" in row.body.spec
                ? "Решение принимает эксперт, все свойства обязательны"
                : data.mode === "shadow"
                  ? "Модель проверяется без влияния на допуск"
                  : data.mode === "trial"
                    ? "Модель изменила только порядок предложений"
                    : data.mode === "unavailable"
                      ? "Модель недоступна. Новые пары проверяет эксперт"
                      : "Действуют правила и экспертные связи"}
            </p>
            {has(user, "expert") &&
              !["sent", "exporting", "received"].includes(
                work.request.phase,
              ) && (
                <>
                  <label>
                    Обоснование решения
                    <textarea
                      placeholder="Укажите источник или причину"
                      value={note}
                      maxLength={1000}
                      onChange={(e) => setNote(e.target.value)}
                    />
                  </label>
                  <div className="actions wrap">
                    {["exact", "analog", "reject", "clarify", "undo"].map(
                      (item, i) => (
                        <button
                          key={item}
                          className={i === 0 ? "primary" : ""}
                          disabled={loading || !note.trim() || blocked(item)}
                          onClick={() => decide(item)}
                        >
                          {
                            [
                              "Подтвердить",
                              "Разрешить аналог",
                              "Отклонить",
                              "Уточнить",
                              "Отменить решение",
                            ][i]
                          }
                        </button>
                      ),
                    )}
                  </div>
                </>
              )}
          </>
        ) : data ? (
          <Empty>
            Кандидатов пока нет. Проверьте свойства товара и отчёты импорта.
          </Empty>
        ) : null}
      </section>
    </Modal>
  );
}

function PriceCell({
  pair,
  chosen,
  view,
}: {
  pair: Pair;
  chosen: boolean;
  view: () => void;
}) {
  const offer = pair.offer;
  return (
    <button
      className={"price " + (chosen ? "picked" : "")}
      onClick={view}
      title={pair.reason}
    >
      <span className="cost">
        {priceText(offer.price)}
        {chosen && <BadgeCheck />}
      </span>
      <span>
        за {qty(offer.pack)} {unit(offer.spec)} · {offer.sku}
      </span>
      <State name={pair.verdict} />
    </button>
  );
}

export function Offers({
  ctx,
  review = false,
}: {
  ctx: Context;
  review?: boolean;
}) {
  const { work, user, run, refresh, busy } = ctx;
  const h = work.request;
  const key = [user.actor.org, user.actor.user, h.id, "filters"].join("/");
  const [scope, setScope] = useState(
    review ? "review" : localStorage.getItem(key) || "all",
  );
  const [search, find] = useState("");
  const [order, sort] = useState("line");
  const [offset, setOffset] = useState(0);
  const [matrix, setMatrix] = useState<Matrix>();
  const [detail, show] = useState<{ row: Row; id?: string }>();
  const [error, setError] = useState("");
  const [edit, change] = useState<Row>();
  const [checked, check] = useState<Pair[]>([]);
  const [batchNote, setBatchNote] = useState("");
  const [batchConfirm, confirmBatch] = useState(false);
  const selected = best(work);
  useEffect(() => {
    const ctrl = new AbortController();
    setMatrix(undefined);
    setError("");
    check([]);
    const params = new URLSearchParams({
      search,
      order,
      scope,
      offset: String(offset),
      revision: String(h.number),
    });
    const timer = setTimeout(
      () =>
        api<Matrix>(
          "/requests/" + h.id + "/matrix?" + params,
          "GET",
          undefined,
          ctrl.signal,
        )
          .then((result) => {
            if (!ctrl.signal.aborted) setMatrix(result);
          })
          .catch((e) => {
            if (!ctrl.signal.aborted) setError(e.message);
          }),
      search ? 200 : 0,
    );
    return () => {
      clearTimeout(timer);
      ctrl.abort();
    };
  }, [h.id, h.number, scope, order, search, offset]);
  const next = () => {
    if (!matrix?.rows.length) return;
    const idx = matrix.rows.findIndex((row) => row.code === detail?.row.code);
    show({ row: matrix.rows[(idx + 1) % matrix.rows.length] });
  };
  const canReview = has(user, "expert");
  return (
    <>
      <section className="card">
        <div className="blockhead">
          <div>
            <h2>{review ? "Очередь эксперта" : "Матрица предложений"}</h2>
            <p>
              {qty(work.summary.total)} поз. · Цены за упаковку с указанием
              фасовки
            </p>
          </div>
          <div className="actions wrap">
            <label className="search">
              <Search />
              <input
                placeholder="Код или название"
                aria-label="Поиск по матрице"
                value={search}
                onChange={(e) => {
                  find(e.target.value);
                  setOffset(0);
                }}
              />
            </label>
            <label className="selecticon">
              <SlidersHorizontal />
              <select
                aria-label="Сортировка"
                value={order}
                onChange={(e) => {
                  sort(e.target.value);
                  setOffset(0);
                }}
              >
                <option value="line">По строке</option>
                <option value="name">По названию</option>
                <option value="quantity">По количеству</option>
                <option value="offers">По предложениям</option>
              </select>
            </label>
          </div>
        </div>
        <div className="pills">
          {scopes.map(([k, label], i) => (
            <button
              className={scope === k ? "active" : ""}
              key={k}
              onClick={() => {
                setScope(k);
                if (!review) localStorage.setItem(key, k);
                setOffset(0);
              }}
            >
              {label}{" "}
              <small>
                {
                  [
                    work.summary.total,
                    work.summary.disputed,
                    work.summary.remaining,
                    work.summary.missing_price,
                    work.summary.expired,
                  ][i]
                }
              </small>
            </button>
          ))}
        </div>
        {error ? (
          <p className="error">{error}</p>
        ) : !matrix ? (
          <Loading />
        ) : matrix.rows.length === 0 ? (
          <Empty>В этой выборке нет строк</Empty>
        ) : (
          <>
            <div className="scroll">
              <table className="matrix">
                <thead>
                  <tr>
                    <th>Позиция заявки</th>
                    <th>Нужно, {unit(h)}</th>
                    {h.suppliers.map((s, i) => (
                      <th key={s}>
                        <span className={"letter c" + (i % 4)}>{s[0]}</span>
                        Поставщик {s}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {matrix.rows.map((row) => (
                    <tr key={row.code}>
                      <td>
                        <button
                          className="link item"
                          disabled={!has(user, "buyer", "manager", "expert")}
                          onClick={() => show({ row })}
                        >
                          <span className="muted">{row.code}</span>
                          <strong>{row.body.name}</strong>
                        </button>
                        <span className="muted">
                          {"properties" in row.body.spec ? (
                            row.body.spec.properties
                              .map(([key, v]) => key + " " + v)
                              .join(" · ")
                          ) : (
                            <>
                              Класс {row.body.spec.strength} · Ø
                              {row.body.spec.diameter} мм
                            </>
                          )}
                        </span>
                      </td>
                      <td>
                        <div className="actions">
                          <strong>{qty(row.body.quantity)}</strong>
                          {has(user, "buyer") &&
                            !["exporting", "received", "sent"].includes(
                              h.phase,
                            ) && (
                              <button
                                aria-label={"Изменить количество " + row.code}
                                className="icon"
                                onClick={() => change(row)}
                              >
                                <PenLine />
                              </button>
                            )}
                        </div>
                      </td>
                      {h.suppliers.map((s) => {
                        const options = row.pairs.filter(
                          (p) => p.offer.supplier === s,
                        );
                        return (
                          <td key={s}>
                            {options.length ? (
                              options.map((p) => (
                                <div key={p.offer.id} className="offerbox">
                                  {canReview &&
                                    p.verdict === "exact" &&
                                    p.offer.price && (
                                      <input
                                        type="checkbox"
                                        aria-label={"Выбрать " + p.offer.sku}
                                        checked={checked.includes(p)}
                                        onChange={(e) =>
                                          check(
                                            e.target.checked
                                              ? [...checked, p]
                                              : checked.filter((c) => c !== p),
                                          )
                                        }
                                      />
                                    )}
                                  {has(user, "buyer", "manager", "expert") ? (
                                    <PriceCell
                                      pair={p}
                                      chosen={
                                        !!selected?.body.rows.some(
                                          (r) =>
                                            r.offer === p.offer.id &&
                                            r.code === row.code,
                                        )
                                      }
                                      view={() => show({ row, id: p.offer.id })}
                                    />
                                  ) : (
                                    <div>
                                      {p.offer.sku} · {priceText(p.offer.price)}{" "}
                                      <State name={p.verdict} />
                                    </div>
                                  )}
                                </div>
                              ))
                            ) : (
                              <span className="muted">Нет предложения</span>
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="pager">
              <span>
                {offset + 1}–{offset + matrix.rows.length} из{" "}
                {qty(matrix.count)}
              </span>
              {!!checked.length && (
                <button onClick={() => confirmBatch(true)}>
                  <ClipboardCheck />
                  Подтвердить выбор ({checked.length})
                </button>
              )}
              <div className="actions">
                <button
                  aria-label="Назад"
                  disabled={!offset}
                  onClick={() => setOffset(offset - 50)}
                >
                  <ChevronLeft />
                </button>
                <button
                  aria-label="Вперёд"
                  disabled={offset + 50 >= matrix.count}
                  onClick={() => setOffset(offset + 50)}
                >
                  <ChevronRight />
                </button>
              </div>
            </div>
          </>
        )}
      </section>
      {detail && (
        <ReviewPanel
          key={detail.row.code}
          ctx={ctx}
          row={detail.row}
          initial={detail.id}
          close={() => show(undefined)}
          advance={matrix && matrix.rows.length > 1 ? next : undefined}
        />
      )}
      {edit && (
        <Modal title="Изменить количество" close={() => change(undefined)}>
          <form
            className="modalbody stack"
            onSubmit={(e) => {
              e.preventDefault();
              const quantity = Number(
                new FormData(e.currentTarget).get("quantity"),
              );
              change(undefined);
              run(async () => {
                await api("/requests", "PATCH", {
                  ...version(work),
                  code: edit.code,
                  quantity,
                });
                await refresh();
              }, "Количество сохранено");
            }}
          >
            <strong>{edit.body.name}</strong>
            <label>
              Количество, {unit(h)}
              <input
                name="quantity"
                type="number"
                required
                min={1}
                max={10000000}
                defaultValue={edit.body.quantity}
              />
            </label>
            <p className="notice">
              <Info />
              Изменение создаст новую версию. Расчёт и согласование потребуется
              повторить.
            </p>
            <button disabled={busy} className="primary">
              Сохранить количество
            </button>
          </form>
        </Modal>
      )}
      {batchConfirm && (
        <Modal
          title="Подтверждение проверенных пар"
          close={() => confirmBatch(false)}
        >
          <div className="modalbody stack">
            <p>
              Выбрано {checked.length}. Сверьте поставщика, валюту и
              спецификацию.
            </p>
            <label>
              Основание
              <input
                value={batchNote}
                onChange={(e) => setBatchNote(e.target.value)}
              />
            </label>
            <button
              className="primary"
              disabled={!batchNote.trim()}
              onClick={() => {
                confirmBatch(false);
                run(async () => {
                  await api("/reviews", "POST", {
                    ...version(work),
                    choices: checked.map((p) => ({
                      code: p.code,
                      offer: p.offer.id,
                      verdict: "exact",
                      note: batchNote,
                    })),
                  });
                  await refresh();
                }, "Решения записаны");
              }}
            >
              Подтвердить
            </button>
          </div>
        </Modal>
      )}
    </>
  );
}
