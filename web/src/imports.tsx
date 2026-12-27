import { useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowUpFromLine,
  FileSpreadsheet,
  FolderOpen,
  RefreshCw,
  UploadCloud,
  X,
} from "lucide-react";
import {
  api,
  categories,
  ApiError,
  jobs,
  qty,
  version,
  when,
  type Context,
  type Job,
  type Layout,
  type Profile,
  type Uploaded,
} from "./api";
import { Empty, Modal } from "./common";
import { SupplierFields, SupplierPicker } from "./defaults";
import { TemplateDownload } from "./templates";

const metricColumns: Record<string, string> = {
  sku: "Артикул / код",
  name: "Наименование",
  quantity: "Количество",
  pack: "Фасовка",
  price: "Цена",
  stock: "Остаток",
  unit: "Единица",
  strength: "Класс",
  diameter: "Диаметр",
  length: "Длина",
  standard: "Стандарт",
  coating: "Покрытие",
  pitch: "Шаг",
  minimum: "Минимум",
  step: "Кратность",
};
const future = (days: number) =>
  new Date(Date.now() + days * 86400000).toISOString().slice(0, 10);
type ImportProps = {
  user: Profile;
  ctx?: Context;
  created?: (id: string) => void;
  initial?: { file: Uploaded; supplier: string };
};
type Template = Pick<Layout, "mapping"> & {
  headers: string[];
  version: number;
};

function suggested(
  page: Uploaded["preview"][number],
  template?: Template,
): Layout {
  const { sheet, header, mapping } = page;
  const match =
    template &&
    page.sample
      .slice(0, 25)
      .findIndex(
        (row) => JSON.stringify(row) === JSON.stringify(template.headers),
      );
  if (template && match !== undefined && match >= 0)
    return { sheet, header: match + 1, mapping: template.mapping };
  return { sheet, header, mapping };
}

export function FileForm({ user, ctx, created, initial }: ImportProps) {
  const [pilot, selectPilot] = useState(false);
  const historical = ctx ? Boolean(ctx.work.request.pilot_date) : pilot;
  const [picked, chooseCategory] = useState(
    user.assortment?.default ?? "fasteners",
  );
  const category = ctx?.work.request.category ?? picked;
  const options = categories(user.assortment).filter(
    (c) => !user.assortment || user.assortment.active.includes(c.code),
  );
  const definition = ctx
    ? ctx.work.request.definition
    : user.assortment?.categories.find((c) => c.code === category);
  const properties = definition?.fields.map((_, i) => "field_" + (i + 1)) ?? [];
  const columns: Record<string, string> = definition
    ? {
        sku: ctx ? "Артикул поставщика" : "Код",
        name: "Наименование",
        unit: "Единица",
        ...(ctx
          ? {
              reference: "Код заказчика",
              pack: "Фасовка",
              price: "Цена",
              stock: "Остаток",
              minimum: "Минимум",
              step: "Кратность",
            }
          : { quantity: "Количество" }),
        ...Object.fromEntries(
          definition.fields.map((name, i) => [properties[i], name]),
        ),
      }
    : metricColumns;
  const [file, setFile] = useState<Uploaded | undefined>(initial?.file);
  const [index, select] = useState(0);
  const page = file?.preview[index];
  const [manual, setLayout] = useState<Layout>();
  const [error, setError] = useState("");
  const [busy, working] = useState(false);
  const [supplier, setSupplier] = useState(
    initial?.supplier || ctx?.work.request.suppliers[0] || "",
  );
  const [template, setTemplate] = useState<Template>();
  const layout = manual ?? (page && suggested(page, template));
  const [accept, setAccept] = useState(false);
  const preset = historical
    ? undefined
    : user.preferences?.suppliers.find((v) => v.name === supplier);
  const [confirm, setConfirm] = useState(false);
  const [success, inform] = useState("");
  const headers = page?.sample[(layout?.header || 1) - 1] || [];
  const changed =
    template &&
    layout &&
    (JSON.stringify(template.headers) !== JSON.stringify(headers) ||
      Object.keys(template.mapping).length !==
        Object.keys(layout.mapping).length ||
      Object.entries(template.mapping).some(
        ([k, v]) => layout.mapping[k] !== v,
      ));
  const required = ctx
    ? ["sku", "name", "pack", "price", "stock"]
    : ["sku", "name", "quantity"];
  if (definition) required.push("unit", ...properties);
  function resetLayout() {
    setLayout(undefined);
    setAccept(false);
    setConfirm(false);
    setError("");
  }
  useEffect(() => {
    const ctrl = new AbortController();
    if (supplier && !historical)
      api<Template | null>(
        "/templates?" + new URLSearchParams({ supplier, category }),
        "GET",
        undefined,
        ctrl.signal,
      )
        .then((result) => {
          if (result && !ctrl.signal.aborted) setTemplate(result);
        })
        .catch((e) => {
          if (!ctrl.signal.aborted) setError(e.message);
        });
    return () => ctrl.abort();
  }, [supplier, category, historical]);
  const upload = async (data: File) => {
    const form = new FormData();
    form.append("file", data);
    setError("");
    inform("");
    working(true);
    try {
      const r = await api<Uploaded>(
        "/files?" + new URLSearchParams({ category, demand: String(!ctx) }),
        "POST",
        form,
      );
      resetLayout();
      setFile(r);
      select(0);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      working(false);
    }
  };
  async function save(form: FormData) {
    if (!file || !layout) return;
    setError("");
    working(true);
    try {
      if (ctx) {
        const currency = form.get("currency");
        const freight = form.has("unknown")
          ? null
          : { amount: String(form.get("freight")), currency };
        const response = await api<{ job: string }>("/imports", "POST", {
          ...version(ctx.work),
          file_id: file.id,
          digest: file.digest,
          layout,
          accept_changes: accept,
          terms: {
            supplier,
            currency,
            freight,
            arrival: form.get("arrival"),
            valid: form.get("valid"),
            vat: Number(form.get("vat")),
            included: form.has("included"),
            order_min: String(form.get("order_min")),
          },
        });
        inform("Задание " + response.job.slice(0, 8) + " добавлено в журнал");
        await ctx.refresh();
        setFile(undefined);
        setConfirm(false);
      } else {
        const vendors = form.getAll("supplier").map(String);
        const suppliers = vendors.length
          ? vendors
          : String(form.get("suppliers") || "")
              .split(",")
              .map((s) => s.trim())
              .filter(Boolean);
        if (!suppliers.length) throw new Error("Добавьте поставщика к заявке");
        const response = await api<{ id: string }>("/requests", "POST", {
          category,
          id: form.get("id"),
          title: form.get("title"),
          warehouse: form.get("warehouse"),
          due: form.get("due"),
          pilot_date: form.get("pilot_date") || null,
          suppliers,
          budget: form.get("budget") || null,
          file_id: file.id,
          layout,
        });
        created?.(response.id);
      }
    } catch (e) {
      if (e instanceof ApiError && e.details.template) setConfirm(true);
      setError((e as Error).message);
    } finally {
      working(false);
    }
  }
  return (
    <form
      className="stack"
      onSubmit={(e) => {
        e.preventDefault();
        save(new FormData(e.currentTarget));
      }}
    >
      {!ctx && (
        <div className="formgrid">
          <div className="grid-full">
            <label className="check">
              <input
                type="checkbox"
                checked={pilot}
                disabled={busy}
                onChange={(e) => selectPilot(e.target.checked)}
              />
              Разбор закрытой закупки
            </label>
            {pilot && (
              <p className="notice">
                Сверим цены на исходную дату. Согласование и заказ отключены.
                Загруженные прайсы входят в расход строк. Режим нельзя изменить
                после создания.
              </p>
            )}
          </div>
          <label>
            Номер заявки
            <input
              required
              name="id"
              placeholder="Например, 18"
              maxLength={96}
            />
          </label>
          <label>
            Название
            <input
              name="title"
              placeholder="Материалы для цеха"
              required
              maxLength={96}
            />
          </label>
          <label>
            Склад поставки
            <select
              aria-label="Склад поставки"
              name="warehouse"
              required
              defaultValue={user.default_warehouse ?? undefined}
            >
              {user.warehouses.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name} · {w.id}
                </option>
              ))}
            </select>
          </label>
          <label>
            {pilot ? "Исходный срок поставки" : "Срок поставки"}
            <input
              type="date"
              name="due"
              key={String(pilot)}
              required
              defaultValue={pilot ? "" : future(14)}
            />
          </label>
          {pilot && (
            <label>
              Дата сравнения цен
              <input type="date" min="1900-01-01" name="pilot_date" required />
            </label>
          )}
          <label>
            Бюджет, ₽
            <input
              name="budget"
              type="number"
              step=".01"
              min={0}
              placeholder="Без лимита"
            />
          </label>
          <label>
            Категория товаров
            <select
              value={category}
              disabled={!!file || busy}
              onChange={(e) => {
                chooseCategory(e.target.value);
                resetLayout();
              }}
            >
              {options.map((c) => (
                <option key={c.code} value={c.code}>
                  {c.name} · {c.unit}
                </option>
              ))}
            </select>
          </label>
          <SupplierPicker preferences={user.preferences} />
        </div>
      )}
      {ctx && (
        <label>
          Поставщик
          <select
            value={supplier}
            disabled={busy}
            onChange={(e) => {
              resetLayout();
              setTemplate(undefined);
              setSupplier(e.target.value);
            }}
          >
            {ctx.work.request.suppliers.map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
        </label>
      )}
      {success && (
        <div className="notice" role="status">
          {success}
        </div>
      )}
      {!file && (
        <div className="file-guide">
          <div>
            <b>
              {definition
                ? definition.name + " · " + definition.unit
                : "Метрический крепёж · шт."}
            </b>
            <p>
              {definition
                ? "Обязательные свойства · " + definition.fields.join(" · ")
                : "Укажите болт, размер и класс прочности в наименовании."}
            </p>
            {ctx && (
              <small>
                В бланке есть отдельный лист с позициями этой заявки.
              </small>
            )}
          </div>
          <TemplateDownload
            category={category}
            demand={!ctx}
            source={ctx?.work.request}
            label={ctx ? "Скачать бланк прайса" : "Скачать бланк потребности"}
          />
        </div>
      )}
      {!file ? (
        <label
          className="drop"
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            if (e.dataTransfer.files[0] && !busy)
              upload(e.dataTransfer.files[0]);
          }}
        >
          <UploadCloud />
          <b>
            {busy
              ? "Загрузка…"
              : ctx
                ? "Выберите прайс поставщика"
                : "Выберите файл потребности"}
          </b>
          <span>Перетащите CSV или XLSX · до 16 МиБ</span>
          <input
            disabled={busy}
            type="file"
            accept=".csv,.xlsx"
            onChange={(e) => {
              if (e.target.files?.[0]) upload(e.target.files[0]);
            }}
          />
        </label>
      ) : (
        layout &&
        page && (
          <>
            <div className="between">
              <b>
                <FileSpreadsheet /> {file.original}
              </b>
              <button
                type="button"
                className="icon"
                aria-label="Сменить файл"
                disabled={busy}
                onClick={() => {
                  resetLayout();
                  setFile(undefined);
                }}
              >
                <X />
              </button>
            </div>
            <div className="formgrid">
              <label>
                Лист
                <select
                  value={index}
                  onChange={(e) => {
                    resetLayout();
                    select(Number(e.target.value));
                  }}
                >
                  {file.preview.map((p, i) => (
                    <option value={i} key={p.sheet}>
                      {p.sheet}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Строка заголовков
                <input
                  type="number"
                  min={1}
                  max={Math.min(25, page.sample.length)}
                  value={layout.header}
                  onChange={(e) => {
                    setAccept(false);
                    setLayout({
                      ...layout,
                      header: Number(e.target.value),
                      mapping: {},
                    });
                  }}
                />
              </label>
            </div>
            {(changed || confirm) && (
              <div className="warning">
                <p>
                  <AlertTriangle /> Шапка или привязка изменились. Проверьте
                  колонки.
                </p>
                <label className="check">
                  <input
                    type="checkbox"
                    checked={accept}
                    onChange={(e) => setAccept(e.target.checked)}
                  />
                  Подтверждаю новую схему
                </label>
              </div>
            )}
            <div className="scroll">
              <table className="preview">
                <thead>
                  <tr>
                    {headers.map((value, i) => (
                      <th key={i}>{value || "Колонка " + (i + 1)}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    {headers.map((_, i) => (
                      <td key={i}>
                        <select
                          aria-label={"Назначение колонки " + (i + 1)}
                          value={
                            Object.keys(layout.mapping).find(
                              (k) => layout.mapping[k] === i,
                            ) || ""
                          }
                          onChange={(e) => {
                            const mapping = Object.fromEntries(
                              Object.entries(layout.mapping).filter(
                                ([, n]) => n !== i,
                              ),
                            );
                            if (e.target.value) mapping[e.target.value] = i;
                            setLayout({ ...layout, mapping });
                            setAccept(false);
                          }}
                        >
                          <option value="">Не загружать</option>
                          {Object.entries(columns).map(([field, label]) => (
                            <option key={field} value={field}>
                              {label}
                              {required.includes(field) ? " *" : ""}
                            </option>
                          ))}
                        </select>
                      </td>
                    ))}
                  </tr>
                  {page.sample
                    .slice(layout.header, layout.header + 3)
                    .map((row, i) => (
                      <tr key={i}>
                        {headers.map((_, k) => (
                          <td key={k}>{row[k]}</td>
                        ))}
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
            {ctx && (
              <div className="formgrid" key={supplier}>
                <label>
                  Цена действует до
                  <input
                    type="date"
                    name="valid"
                    required
                    defaultValue={historical ? "" : ctx.work.request.due}
                  />
                </label>
                <label>
                  Прибытие на склад
                  <input
                    type="date"
                    name="arrival"
                    min={ctx.work.request.pilot_date ?? undefined}
                    required
                    defaultValue={historical ? "" : ctx.work.request.due}
                  />
                </label>
                {preset && (
                  <p className="muted grid-full">
                    Условия взяты из справочника. Сверьте их с этим прайсом
                    перед загрузкой.
                  </p>
                )}
                {historical && (
                  <p className="muted grid-full">
                    Введите условия из исходного предложения. Этот импорт не
                    изменит рабочий шаблон поставщика.
                  </p>
                )}
                <SupplierFields supplier={preset} />
              </div>
            )}
            {ctx && definition && layout.mapping.reference === undefined && (
              <p className="notice">
                Без кода заказчика система предложит только единственное точное
                совпадение всех свойств и единицы. Проверьте неоднозначные
                строки в отчёте.
              </p>
            )}
            {required.some((k) => layout.mapping[k] === undefined) && (
              <p className="warning">
                Назначьте обязательные поля ·{" "}
                {required
                  .filter((k) => layout.mapping[k] === undefined)
                  .map((k) => columns[k])
                  .join(", ")}
              </p>
            )}
            <button
              type="submit"
              className="primary"
              disabled={
                busy ||
                !!((changed || confirm) && !accept) ||
                required.some((k) => layout.mapping[k] === undefined)
              }
            >
              <ArrowUpFromLine />
              {ctx
                ? "Начать импорт"
                : pilot
                  ? "Начать разбор"
                  : "Создать заявку"}
            </button>
          </>
        )
      )}
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
    </form>
  );
}

export function ImportCenter({ ctx }: { ctx: Context }) {
  const { user, work, run, refresh } = ctx;
  const [job, choose] = useState<Job>();
  const [saved, edit] = useState<{
    file: Uploaded;
    supplier: string;
    key: number;
  }>();
  const [offset, setOffset] = useState(0);
  const report = (id: string, n = 0) =>
    run(async () => {
      choose(await api<Job>("/jobs/" + id + "?offset=" + n));
      setOffset(n);
    });
  const manage = (id: string, action: string) =>
    run(async () => {
      await api("/jobs/" + id + "/" + action, "POST");
      await refresh();
    });
  return (
    <>
      <section className="card panel stack">
        <h2>Прайсы поставщиков</h2>
        <FileForm
          key={saved?.key || "new"}
          user={user}
          ctx={ctx}
          initial={saved}
        />
      </section>
      <section className="card">
        <div className="blockhead">
          <h2>Журнал импорта</h2>
          <button onClick={() => run(refresh)}>
            <RefreshCw />
            Обновить
          </button>
        </div>
        {!work.jobs.some((j) => j.kind === "import") ? (
          <Empty>Загрузите первый прайс</Empty>
        ) : (
          work.jobs
            .filter((j) => j.kind === "import")
            .map((j) => (
              <div key={j.id} className="job">
                <button className="link" onClick={() => report(j.id)}>
                  <b>Поставщик {j.supplier}</b>
                  <small>
                    {when(j.updated)} · {j.id.slice(0, 8)}
                  </small>
                </button>
                <span>{jobs[j.state]}</span>
                <span>
                  {qty(j.processed)} строк · {j.errors} ошибок
                </span>
                <div className="actions wrap">
                  <button onClick={() => report(j.id)}>
                    <FolderOpen />
                    Отчёт
                  </button>
                  {j.file_id && j.supplier && (
                    <button
                      onClick={() =>
                        run(async () => {
                          const file = await api<Uploaded>(
                            "/files/" +
                              j.file_id +
                              "?category=" +
                              encodeURIComponent(ctx.work.request.category),
                          );
                          const supplier = j.supplier;
                          if (supplier)
                            edit((previous) => ({
                              file,
                              supplier,
                              key: (previous?.key ?? 0) + 1,
                            }));
                          window.scrollTo(0, 0);
                        })
                      }
                    >
                      Колонки
                    </button>
                  )}
                  {j.state !== "done" &&
                    !j.result.template_changed &&
                    (["failed", "cancelled"].includes(j.state) ? (
                      <button onClick={() => manage(j.id, "retry")}>
                        Повторить
                      </button>
                    ) : (
                      <button onClick={() => manage(j.id, "cancel")}>
                        Отмена
                      </button>
                    ))}
                </div>
              </div>
            ))
        )}
      </section>
      {job && (
        <Modal title="Отчёт импорта" close={() => choose(undefined)}>
          <div className="modalbody stack">
            <strong>
              {jobs[job.state]} · {qty(job.processed)} строк · {job.errors}{" "}
              ошибок
            </strong>
            {job.result.message && (
              <p className="error">{job.result.message}</p>
            )}
            {job.issues?.flatMap((issue) =>
              issue.detail.map((item) => (
                <div className="warning" key={issue.ordinal + item.cell}>
                  <b>
                    {item.sheet}!{item.cell}
                  </b>{" "}
                  · {item.value}
                  <p>{item.message}</p>
                </div>
              )),
            )}
            {job.errors > 100 && (
              <div className="actions">
                <button
                  disabled={offset === 0}
                  onClick={() => report(job.id, offset - 100)}
                >
                  Назад
                </button>
                <button
                  disabled={offset + 100 >= job.errors}
                  onClick={() => report(job.id, offset + 100)}
                >
                  Далее
                </button>
              </div>
            )}
          </div>
        </Modal>
      )}
    </>
  );
}
