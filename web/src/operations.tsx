import { useEffect, useRef, useState } from "react";
import { Bell, RefreshCw } from "lucide-react";
import { api, day, qty, rub, when } from "./api";
import { Modal, Loading, Empty } from "./common";

type InboxData = {
  unread: number;
  items: {
    id: number;
    kind: string;
    subject: string;
    recorded: string;
    seen: string | null;
    state: string | null;
  }[];
};
const labels: Record<string, string> = {
  pending: "Ожидает согласования",
  approved: "Корзина утверждена",
  review: "Возврат на доработку",
  revision: "Новая версия заявки",
  job_failed: "Ошибка обработки",
  receipt: "Ответ по заказу",
  sent: "Передача завершена",
  arrival: "Внесены данные поставки",
  received: "Приёмка сверена",
  limit: "Использовано 90% лимита",
  contract: "Изменились условия тарифа",
  connector_rotated: "Токен обмена перевыпущен",
  credentials_rotated: "Изменены данные входа",
  recovery_issued: "Выдан код восстановления",
  rights: "Изменены права доступа",
};
export function Notifications({
  go,
}: {
  go: (page: string, id: string) => void;
}) {
  const [data, set] = useState<InboxData>();
  const [error, fail] = useState("");
  const [open, show] = useState(false);
  const sequence = useRef(0);
  const [marking, pending] = useState(false);
  const load = async () => {
    const current = ++sequence.current;
    try {
      const result = await api<InboxData>("/notices");
      if (current === sequence.current) {
        set(result);
        fail("");
      }
    } catch (e) {
      if (current === sequence.current) fail((e as Error).message);
    }
  };
  useEffect(() => {
    if (marking) return;
    load();
    const timer = setInterval(
      () => {
        if (!document.hidden) load();
      },
      open ? 3000 : 30000,
    );
    return () => clearInterval(timer);
  }, [open, marking]);
  const mark = async () => {
    if (!data?.items.length || marking) return;
    sequence.current++;
    pending(true);
    try {
      set(await api("/notices/" + data.items[0].id, "POST"));
    } catch (e) {
      fail((e as Error).message);
    } finally {
      pending(false);
    }
  };
  return (
    <>
      <button
        aria-label={"Уведомления · " + (data?.unread || 0)}
        className="bell icon"
        onClick={() => {
          set(undefined);
          show(true);
        }}
      >
        <Bell />
        {!!data?.unread && (
          <span>{data.unread > 99 ? "99+" : data.unread}</span>
        )}
      </button>
      {open && (
        <Modal title="Уведомления" close={() => show(false)}>
          <div className="modalbody stack">
            {error && (
              <p role="alert" className="error">
                {error}
              </p>
            )}
            <div className="between wrap">
              <button disabled={marking} onClick={load}>
                <RefreshCw />
                Обновить
              </button>
              <button onClick={mark} disabled={!data?.unread || marking}>
                Прочитать все
              </button>
            </div>
            {!data ? (
              <Loading />
            ) : data.items.length ? (
              data.items.map((n) => {
                const page = ["limit", "contract"].includes(n.kind)
                  ? "billing"
                  : ["connector_rotated", "rights"].includes(n.kind)
                    ? "settings"
                    : n.kind === "job_failed"
                      ? "imports"
                      : "approval";
                const link = ["billing", "settings"].includes(page)
                  ? ""
                  : n.subject;
                return (
                  <button
                    key={n.id}
                    className="history"
                    onClick={() => {
                      show(false);
                      go(page, link);
                    }}
                  >
                    <span>
                      {!n.seen ? "● " : ""}
                      {labels[n.kind]}
                      {n.state === "failed" || n.state === "posted"
                        ? " · нужна сверка"
                        : ""}
                      {link ? " · № " + link : ""}
                    </span>
                    <small>{when(n.recorded)}</small>
                  </button>
                );
              })
            ) : (
              <Empty>Обновлений пока нет</Empty>
            )}
          </div>
        </Modal>
      )}
    </>
  );
}
type Statement = {
  period: string;
  name: string;
  capacity: number;
  allowance: number | null;
  quota: number;
  used: number;
  monthly: string;
  setup: string;
  amount: string;
  entries: { job: string; lines: number; recorded: string }[];
  months: { period: string; lines: number }[];
};

function lineCount(n: number) {
  const form = new Intl.PluralRules("ru-RU").select(n);
  return (
    qty(n) +
    (form === "one" ? " строка" : form === "few" ? " строки" : " строк")
  );
}

function usage({ capacity, used }: Statement) {
  if (!capacity) return "—";
  const share = (100 * used) / capacity;
  if (share > 0 && share < 0.1) return "< 0,1 %";
  if (share > 99.9 && share < 100) return "> 99,9 %";
  return share.toLocaleString("ru-RU", { maximumFractionDigits: 1 }) + " %";
}

export function Billing() {
  const [d, set] = useState<Statement>();
  const [error, fail] = useState("");
  const load = () =>
    api<Statement>("/billing")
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
        <h1>Расход строк</h1>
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
      {d ? (
        <>
          <section className="kpis">
            <article>
              <span>{d.allowance === null ? "Обработано строк" : d.name}</span>
              <strong>{qty(d.used)}</strong>
              <small>Строк с {day(d.period)}</small>
            </article>
            <article>
              <span>Осталось строк</span>
              <strong>{qty(Math.max(0, d.capacity - d.used))}</strong>
              <small>Лимит {qty(d.capacity)}</small>
            </article>
            {d.allowance !== null ? (
              <>
                <article>
                  <span>Подписка</span>
                  <strong>{rub(d.monthly)}</strong>
                  <small>Настройка · {rub(d.setup)}</small>
                </article>
                <article className="savings">
                  <span>За месяц</span>
                  <strong>{rub(d.amount)}</strong>
                  <small>По условиям договора</small>
                </article>
              </>
            ) : (
              <>
                <article>
                  <span>За последний импорт</span>
                  <strong>
                    {d.entries.length ? qty(d.entries[0].lines) : "—"}
                  </strong>
                  <small>
                    {d.entries.length
                      ? when(d.entries[0].recorded)
                      : "Прайсов пока нет"}
                  </small>
                </article>
                <article className="savings">
                  <span>Использовано</span>
                  <strong>{usage(d)}</strong>
                  <small>
                    {d.capacity ? "От лимита компании" : "Лимит равен нулю"}
                  </small>
                </article>
              </>
            )}
          </section>
          <section className="card panel stack">
            <h2>Строки по месяцам</h2>
            <p className="muted">
              Учитываются успешно обработанные строки прайсов. Ошибки, отмены и
              повторы задания исключены. Внутренний предел {qty(d.quota)}
              {d.allowance !== null ? " · по договору " + qty(d.allowance) : ""}
              .
            </p>
            {d.months.length ? (
              d.months.map((m) => (
                <div key={m.period} className="history">
                  <b>{day(m.period)}</b>
                  <span>{lineCount(m.lines)}</span>
                </div>
              ))
            ) : (
              <Empty>Обработанных строк пока нет</Empty>
            )}
          </section>
          <section className="card panel">
            <h2>Последние импорты месяца</h2>
            {!d.entries.length && (
              <Empty>
                После обработки прайса здесь появятся дата и число строк.
              </Empty>
            )}
            {d.entries.map((e) => (
              <div key={e.job} className="history">
                <b>{lineCount(e.lines)}</b>
                <span className="checksum">{e.job}</span>
                <small>{when(e.recorded)}</small>
              </div>
            ))}
          </section>
        </>
      ) : (
        !error && <Loading />
      )}
    </>
  );
}
export type Health = {
  queued: number;
  running: number;
  failed: number;
  abandoned: number;
  age: number;
  solver_p95: number;
  processed: number;
  errors: number;
  backlog: number;
  reconciliation: number;
  last_receipt: string | null;
  last_prediction: string | null;
  model_failures: number;
  predictions: number;
  object_bytes: number;
  last_contact: string | null;
};
export function Diagnostics({ d }: { d: Health }) {
  return (
    <>
      <section className="kpis">
        <article>
          <span>В очереди</span>
          <strong>{qty(d.queued)}</strong>
          <small>В работе · {d.running}</small>
        </article>
        <article>
          <span>Возраст очереди</span>
          <strong>{qty(d.age)} с</strong>
          <small>Без обработчика · {d.abandoned}</small>
        </article>
        <article>
          <span>Расчёты · p95</span>
          <strong>{d.solver_p95.toFixed(2)} с</strong>
          <small>За 24 часа, с ожиданием</small>
        </article>
        <article>
          <span>Сбоев за сутки</span>
          <strong>{qty(d.failed)}</strong>
          <small>Событий в очереди · {d.backlog}</small>
        </article>
      </section>
      <section className="card panel stack">
        <h2>Состояние обмена</h2>
        <p>
          Коннектор · {d.last_contact ? when(d.last_contact) : "нет обращений"}{" "}
          · {d.reconciliation} на сверке
        </p>
        <p>
          Последняя квитанция ·{" "}
          {d.last_receipt ? when(d.last_receipt) : "нет данных"}
        </p>
        <p>
          Обращения к подбору за сутки · {d.predictions} · модель недоступна{" "}
          {d.model_failures} раз
        </p>
        <p>
          Ошибки прайсов за сутки · {qty(d.errors)} из {qty(d.processed)} строк
          · файлы {(d.object_bytes / 1048576).toFixed(2)} МиБ
        </p>
      </section>
    </>
  );
}
