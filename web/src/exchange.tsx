import { useEffect, useState } from "react";
import { Download, FileSpreadsheet, RefreshCw, Send } from "lucide-react";
import {
  api,
  has,
  request as cabinetRequest,
  version,
  when,
  type Context,
  type Workspace,
} from "./api";
import { Loading, Modal } from "./common";

type Channel = "file" | "onec";
type Order = {
  id: string;
  channel: Channel;
  supplier: string;
  number: string | null;
  state: "pending" | "received" | "failed" | "posted";
  issue: string | null;
  updated: string;
  export_id: string;
};
const status = {
  pending: "Ожидает квитанцию",
  received: "Черновик подтверждён",
  failed: "Ошибка записи",
  posted: "Уже проведён · требуется сверка в 1С",
};

export function Attachments({ work }: { work: Workspace }) {
  if (!work.attachments.length) return null;
  return (
    <section className="card panel stack">
      <h2>Исходные файлы версии</h2>
      {work.attachments.map((f) => (
        <details key={f.label}>
          <summary>
            <b>{f.label}</b> · {f.original} · {Math.ceil(f.length / 1024)} КБ
          </summary>
          <small className="checksum">SHA-256 · {f.digest}</small>
          {f.preview.map((sheet) => (
            <div key={sheet.sheet}>
              <h3>{sheet.sheet} · начало листа</h3>
              <div className="sample">
                <table>
                  <tbody>
                    {sheet.sample.map((row, i) => (
                      <tr key={i}>
                        {row.map((cell, j) => (
                          <td key={j}>{cell}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
        </details>
      ))}
    </section>
  );
}

export function Transfer({ ctx }: { ctx: Context }) {
  const { work, run, busy, user, refresh } = ctx;
  const request = work.request;
  const [rows, setRows] = useState<Order[]>();
  const [error, setError] = useState("");
  const [choice, choose] = useState<Channel>();
  const authorized = has(user, "accountant");
  const integrated =
    user.preferences?.onec === true && request.category === "fasteners";
  const allowed =
    ["approved", "exporting", "sent", "received"].includes(request.phase) &&
    has(user, "accountant", "buyer", "manager");
  const path = "/exports?request_id=" + encodeURIComponent(request.id);
  useEffect(() => {
    if (!allowed) return;
    const controller = new AbortController();
    setError("");
    api<Order[]>(path, "GET", undefined, controller.signal)
      .then((fresh) => {
        if (!controller.signal.aborted) setRows(fresh);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(e.message);
      });
    return () => controller.abort();
  }, [allowed, path, request.updated]);
  if (!allowed || !request.selected) return null;
  const scenario = request.selected;
  const send = (channel: Channel) =>
    run(
      async () => {
        const confirmed = await api<Order[]>("/exports", "POST", {
          ...version(work),
          scenario,
          channel,
          key: rows?.[0]?.export_id || crypto.randomUUID(),
        });
        choose(undefined);
        setRows(confirmed);
        await refresh();
      },
      channel === "onec"
        ? "Передача в очередь 1С подтверждена"
        : "Открыта сверка файловых заказов",
    );
  const download = (supplier?: string) =>
    run(async () => {
      const query = new URLSearchParams({
        request_id: request.id,
        revision: String(request.number),
        scenario,
        ...(supplier ? { supplier } : {}),
      });
      const response = await cabinetRequest("/orders.xlsx?" + query);
      if (!response.ok)
        throw new Error(
          (await response.json()).message || "Выгрузка недоступна",
        );
      const a = document.createElement("a");
      a.href = URL.createObjectURL(await response.blob());
      a.download =
        ["Заказ", request.id, request.number, supplier]
          .filter(Boolean)
          .join("-") + ".xlsx";
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    });
  return (
    <section className="card panel stack">
      <div className="between wrap">
        <h2>Заказы поставщикам</h2>
        <button onClick={() => download()} disabled={busy}>
          <Download />
          Скачать XLSX
        </button>
      </div>
      {error ? (
        <p role="alert" className="error">
          {error}
        </p>
      ) : !rows ? (
        <Loading />
      ) : rows.length ? (
        <>
          <div className="between wrap">
            <b>
              {rows[0].channel === "onec" ? "Обмен с 1С" : "Передача файлами"}
            </b>
            <button
              disabled={busy}
              onClick={() =>
                run(async () => {
                  setRows(await api(path));
                  await refresh();
                })
              }
            >
              <RefreshCw />
              Сверить статусы
            </button>
          </div>
          {rows.map((r) => (
            <div className="comment stack" key={r.id}>
              <div className="between wrap">
                <strong>
                  {r.supplier} {r.number ? " · № " + r.number : ""}
                </strong>
                <span>{status[r.state]}</span>
              </div>
              <small>
                {when(r.updated)} · {r.id}
              </small>
              {r.issue && <p className="warning">{r.issue}</p>}
              {r.channel === "file" && (
                <>
                  <button disabled={busy} onClick={() => download(r.supplier)}>
                    <FileSpreadsheet />
                    Скачать заказ для {r.supplier}
                  </button>
                  {authorized && r.state === "pending" && (
                    <form
                      className="actions wrap"
                      onSubmit={(e) => {
                        e.preventDefault();
                        const number = new FormData(e.currentTarget).get(
                          "number",
                        );
                        run(async () => {
                          await api("/file-receipts", "POST", {
                            key: r.id,
                            number,
                          });
                          setRows(await api(path));
                          await refresh();
                        }, "Квитанция сохранена");
                      }}
                    >
                      <label>
                        Номер черновика у поставщика {r.supplier}
                        <input required maxLength={80} name="number" />
                      </label>
                      <button disabled={busy}>Подтвердить номер</button>
                    </form>
                  )}
                </>
              )}
            </div>
          ))}
          {authorized &&
            integrated &&
            rows.some((r) => r.state === "failed") && (
              <button disabled={busy} onClick={() => send("onec")}>
                <RefreshCw />
                Повторить незавершённые
              </button>
            )}
        </>
      ) : authorized ? (
        <div className="actions wrap">
          {integrated && (
            <button className="primary" onClick={() => choose("onec")}>
              <Send />
              Передать в 1С
            </button>
          )}
          <button
            className={integrated ? "" : "primary"}
            onClick={() => choose("file")}
          >
            <FileSpreadsheet />
            Оформить файлами
          </button>
        </div>
      ) : (
        <p className="muted">Способ передачи выберет бухгалтер.</p>
      )}
      {choice && (
        <Modal
          title={
            choice === "onec"
              ? "Отправить в очередь 1С?"
              : "Оформить заказы файлами?"
          }
          close={() => choose(undefined)}
        >
          <div className="modalbody stack">
            <p>
              Заявка {request.id} · версия {request.number}. После подтверждения
              изменить заявку или канал передачи нельзя.
            </p>
            <p>
              {choice === "onec"
                ? "Настройте коннектор до передачи. Будут запрошены только непроведённые черновики."
                : "Скачайте файлы по поставщикам. После передачи вручную укажите номера полученных черновиков."}
            </p>
            <button
              disabled={busy}
              className="primary"
              onClick={() => send(choice)}
            >
              Подтвердить передачу
            </button>
          </div>
        </Modal>
      )}
    </section>
  );
}
