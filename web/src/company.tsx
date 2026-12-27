import { useState, type ReactNode } from "react";
import {
  Building2,
  Boxes,
  CheckCircle2,
  ChevronRight,
  Circle,
  FileSpreadsheet,
  Pencil,
  Plus,
  Search,
  Settings2,
  SlidersHorizontal,
  Trash2,
  Truck,
  UsersRound,
  Warehouse as WarehouseIcon,
  type LucideIcon,
} from "lucide-react";
import {
  api,
  objective,
  qty,
  roleName,
  rub,
  type Preferences,
  type Assortment,
  type Role,
  type Supplier,
  type Warehouse,
} from "./api";
import { Modal, Empty } from "./common";
import { readPolicy, PolicyFields, SupplierFields } from "./defaults";

export type Member = {
  login: string;
  roles: Role[];
  max_amount: string;
  enabled: boolean;
  needs_factor?: boolean;
  category: string;
};
export type Settings = {
  organization: {
    name: string;
    separate: boolean;
    quota: number;
    config_version: number;
  };
  members: Member[];
  invitations: (Member & {
    expires: string;
    issuer: string | null;
    recovery?: boolean;
  })[];
  warehouses: Warehouse[];
  preferences: Preferences;
  assortment: Assortment;
};
export type Section = "company" | "team" | "suppliers" | "catalog";
type Change = { data: Settings; refresh: () => Promise<void> };
type Navigation = {
  section: Section;
  go: (section: Section) => void;
  data: Settings;
};

export function Sections({ data, section, go }: Navigation) {
  const pages: [Section, string, LucideIcon, number?][] = [
    ["company", "Компания", Building2],
    ["catalog", "Категории", Boxes, data.assortment.active.length],
    ["team", "Команда", UsersRound, data.members.length],
    ["suppliers", "Поставщики", Truck, data.preferences.suppliers.length],
  ];
  return (
    <div className="settings-nav" role="group" aria-label="Разделы настроек">
      {pages.map(([id, text, Icon, count]) => (
        <button key={id} onClick={() => go(id)} aria-pressed={section === id}>
          <Icon />
          {text}
          {count !== undefined && <span>{count}</span>}
        </button>
      ))}
    </div>
  );
}

export function remaining(data: Settings) {
  const active = data.members.filter((m) => m.enabled && !m.needs_factor);
  const buyers = active.filter((m) => m.roles.includes("buyer"));
  const canSign = active.some(
    (m) =>
      m.roles.includes("manager") &&
      Number(m.max_amount) > 0 &&
      (m.category === "all" || data.assortment.active.includes(m.category)) &&
      (!data.organization.separate ||
        !buyers.length ||
        buyers.some((b) => b.login !== m.login)),
  );
  const needed: Role[] = ["buyer", "expert", "manager", "accountant"];
  return needed.filter((role) =>
    role === "manager" ? !canSign : !active.some((m) => m.roles.includes(role)),
  );
}

function Checklist({ data, go }: { data: Settings; go: Navigation["go"] }) {
  const missing = remaining(data);
  const points: [boolean, string, string, Section][] = [
    [
      !!data.warehouses.length,
      "Склад",
      data.warehouses[0]?.name || "Добавьте место поставки",
      "company",
    ],
    [
      missing.length === 0,
      "Команда",
      missing.length
        ? missing.map((r) => roleName[r]).join(", ")
        : "Основные роли назначены",
      "team",
    ],
    [
      !!data.preferences.suppliers.length,
      "Поставщики",
      data.preferences.suppliers.length
        ? "В справочнике · " + qty(data.preferences.suppliers.length)
        : "Можно указать в заявке",
      "suppliers",
    ],
  ];
  if (points.every(([ready]) => ready)) return null;
  return (
    <section className="setup-guide">
      <div className="guide-title">
        <h2>Подготовка к первой закупке</h2>
        <p>
          {missing.length
            ? "Назначьте недостающие роли. Для согласования нужен руководитель с подходящей категорией и лимитом."
            : "Команда собрана. Сохраните условия постоянных поставщиков для следующей загрузки."}
        </p>
      </div>
      <div className="guide-list">
        {points.map(([ready, name, detail, section]) => (
          <button
            key={name}
            onClick={() => {
              if (section === "company")
                document
                  .getElementById("warehouses")
                  ?.scrollIntoView({ block: "center" });
              else go(section);
            }}
          >
            {ready ? <CheckCircle2 /> : <Circle />}
            <span>
              <b>{name}</b>
              <small>{detail}</small>
            </span>
            <ChevronRight />
          </button>
        ))}
      </div>
    </section>
  );
}

export function EditForm({
  title,
  children,
  close,
  submit,
  button = "Сохранить",
  wide = false,
}: {
  title: string;
  children: ReactNode;
  close: () => void;
  submit: (fields: FormData) => Promise<void>;
  button?: string;
  wide?: boolean;
}) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const cancel = () => {
    if (!saving) close();
  };
  return (
    <Modal title={title} close={cancel} wide={wide}>
      <form
        className="modalbody stack"
        onSubmit={async (e) => {
          e.preventDefault();
          if (saving) return;
          const fields = new FormData(e.currentTarget);
          setSaving(true);
          setError("");
          try {
            await submit(fields);
            close();
          } catch (err) {
            setError((err as Error).message);
          } finally {
            setSaving(false);
          }
        }}
      >
        {children}
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
        <div className="actions end">
          <button type="button" disabled={saving} onClick={cancel}>
            Отмена
          </button>
          <button type="submit" className="primary" disabled={saving}>
            {saving ? "Сохраняем…" : button}
          </button>
        </div>
      </form>
    </Modal>
  );
}

function putCompany(
  data: Settings,
  values: Partial<Preferences>,
  name = data.organization.name,
) {
  return api<void>("/settings/company", "PUT", {
    config_version: data.organization.config_version,
    name,
    ...data.preferences,
    ...values,
  });
}

export function Company({
  data,
  go,
  refresh,
  org,
}: { go: Navigation["go"]; org: string } & Change) {
  const [edit, show] = useState<"company" | "policy" | "rules" | "warehouse">();
  const close = () => show(undefined);
  const {
    organization,
    warehouses,
    preferences: { policy, onec },
  } = data;
  const { name, separate, quota, config_version } = organization;
  const save = async (change: Promise<void>) => {
    await change;
    await refresh();
  };
  return (
    <>
      <Checklist data={data} go={go} />
      <div className="company-grid">
        <article className="card panel stack">
          <div className="between">
            <h2 className="settings-title">
              <Building2 />
              Профиль компании
            </h2>
            <button
              className="icon"
              aria-label="Изменить профиль компании"
              onClick={() => show("company")}
            >
              <Pencil />
            </button>
          </div>
          <dl className="facts">
            <div>
              <dt>Название</dt>
              <dd>{name}</dd>
            </div>
            <div>
              <dt>Код для входа</dt>
              <dd>{org}</dd>
            </div>
            <div>
              <dt>Передача заказов</dt>
              <dd>
                <FileSpreadsheet />
                {onec ? "XLSX и 1С" : "Только XLSX"}
              </dd>
            </div>
          </dl>
        </article>
        <article className="card panel stack">
          <div className="between">
            <h2 className="settings-title">
              <SlidersHorizontal />
              Расчёт корзины
            </h2>
            <button
              className="icon"
              aria-label="Настроить расчёт"
              onClick={() => show("policy")}
            >
              <Pencil />
            </button>
          </div>
          <dl className="facts">
            <div>
              <dt>Цель</dt>
              <dd>{objective[policy.objective]}</dd>
            </div>
            <div>
              <dt>Излишек</dt>
              <dd>
                До {policy.tolerance}% · {rub(policy.penalty)} за единицу
              </dd>
            </div>
            <div>
              <dt>Дробление</dt>
              <dd>{policy.split ? "Разрешено" : "Отключено"}</dd>
            </div>
            <div>
              <dt>Время расчёта</dt>
              <dd>{qty(policy.seconds)} с</dd>
            </div>
          </dl>
        </article>
        <article id="warehouses" className="card panel stack">
          <div className="between">
            <h2 className="settings-title">
              <WarehouseIcon />
              Склады
            </h2>
            <button
              aria-label="Добавить склад"
              onClick={() => show("warehouse")}
            >
              <Plus />
              Добавить
            </button>
          </div>
          <ul className="location-list">
            {warehouses.map((w) => (
              <li key={w.id}>
                <span>
                  {w.name} · {w.division}
                </span>
                <code>{w.id}</code>
              </li>
            ))}
          </ul>
        </article>
        <article className="card panel stack">
          <div className="between">
            <h2 className="settings-title">
              <Settings2 />
              Правила организации
            </h2>
            <button
              className="icon"
              aria-label="Изменить правила организации"
              onClick={() => show("rules")}
            >
              <Pencil />
            </button>
          </div>
          <dl className="facts">
            <div>
              <dt>Согласование</dt>
              <dd>
                {separate
                  ? "Отдельный руководитель"
                  : "Можно согласовать свою заявку"}
              </dd>
            </div>
            <div>
              <dt>Строк в месяц</dt>
              <dd>{qty(quota)}</dd>
            </div>
          </dl>
          <small>Лимит учитывает обработанные строки прайсов.</small>
        </article>
      </div>
      {edit === "company" && (
        <EditForm
          title="Профиль компании"
          close={close}
          submit={(f) =>
            save(
              putCompany(
                data,
                { onec: f.has("onec") },
                String(f.get("name")).trim(),
              ),
            )
          }
        >
          <label>
            Название компании
            <input name="name" defaultValue={name} required maxLength={96} />
          </label>
          <div className="notice">
            Код для входа <b>{org}</b> сохраняется после переименования.
          </div>
          <h3>Передача заказов</h3>
          <label className="check">
            <input type="checkbox" name="onec" defaultChecked={onec} />
            Разрешить обмен с 1С
          </label>
          <p className="muted">
            XLSX доступен всегда. Для 1С нужны отдельная учётная запись
            коннектора и проверенная интеграция. После отключения потребуется
            новый ключ.
          </p>
        </EditForm>
      )}
      {edit === "policy" && (
        <EditForm
          title="Расчёт корзины"
          close={close}
          submit={(f) => save(putCompany(data, { policy: readPolicy(f) }))}
        >
          <p className="muted">
            Закупщик увидит эти значения перед новым расчётом и сможет уточнить
            их для конкретной заявки.
          </p>
          <PolicyFields policy={policy} unit="единицу" />
        </EditForm>
      )}
      {edit === "rules" && (
        <EditForm
          title="Правила организации"
          close={close}
          submit={(f) =>
            save(
              api("/settings", "PUT", {
                config_version,
                quota: Number(f.get("quota")),
                separate: f.has("separate"),
              }),
            )
          }
        >
          <label>
            Лимит строк за месяц
            <input
              name="quota"
              defaultValue={quota}
              type="number"
              min={0}
              max={100000000}
              required
            />
          </label>
          <label className="check">
            <input type="checkbox" name="separate" defaultChecked={separate} />
            Запретить согласование инициатором
          </label>
          <p className="muted">
            При снятом запрете сотрудник с правами руководителя и достаточным
            лимитом может согласовать свою заявку.
          </p>
        </EditForm>
      )}
      {edit === "warehouse" && (
        <EditForm
          title="Новый склад"
          close={close}
          button="Добавить склад"
          submit={(f) =>
            save(
              api("/settings", "PUT", {
                config_version,
                quota,
                separate,
                warehouse: {
                  id: f.get("id"),
                  name: f.get("name"),
                  division: f.get("division"),
                },
              }),
            )
          }
        >
          <label>
            Код склада
            <input
              name="id"
              required
              maxLength={96}
              placeholder="Например, north"
            />
          </label>
          <label>
            Название
            <input name="name" required maxLength={96} />
          </label>
          <label>
            Подразделение
            <input name="division" required maxLength={96} />
          </label>
          <p className="muted">
            Код связывает заявки и заказы с местом поставки. Проверьте его перед
            добавлением.
          </p>
        </EditForm>
      )}
    </>
  );
}

export function Suppliers({ data, refresh }: Change) {
  const { suppliers, restricted } = data.preferences;
  const [query, search] = useState("");
  const [edit, show] = useState<number | "restriction" | "remove">();
  const [remove, select] = useState<Supplier>();
  const selected = typeof edit === "number" ? suppliers[edit] : undefined;
  const close = () => {
    show(undefined);
    select(undefined);
  };
  const save = async (change: Partial<Preferences>) => {
    await putCompany(data, change);
    await refresh();
  };
  const results = suppliers
    .map((s, i) => [s, i] as const)
    .filter(([s]) => s.name.toLowerCase().includes(query.trim().toLowerCase()));
  return (
    <>
      <section className="card panel stack">
        <div className="between wrap">
          <h2>Справочник поставщиков</h2>
          <button className="primary" onClick={() => show(-1)}>
            <Plus />
            Добавить поставщика
          </button>
        </div>
        <p className="muted">
          Условия подставятся в форму импорта. Срок и дату поставки проверяйте
          для каждого прайса. Изменения справочника сохраняют старые заявки и
          загруженные цены.
        </p>
        <div className="between wrap">
          <div className="actions">
            <Search />
            <input
              type="search"
              value={query}
              aria-label="Поиск поставщика"
              onChange={(e) => search(e.target.value)}
              placeholder="Найти по названию"
            />
          </div>
          <button onClick={() => show("restriction")}>
            <SlidersHorizontal />
            {restricted ? "Только из справочника" : "Свободный выбор"}
          </button>
        </div>
        {results.length ? (
          <ul className="supplier-list">
            {results.map(([s, i]) => (
              <li key={s.name}>
                <div>
                  <h3>{s.name}</h3>
                  <small>
                    {s.currency} · НДС {s.vat}%{" "}
                    {s.included ? "включён" : "сверх цены"}
                  </small>
                </div>
                <div>
                  <small>Доставка</small>
                  <b>
                    {s.freight === null
                      ? "Уточнить"
                      : qty(s.freight) + " " + s.currency}
                  </b>
                </div>
                <div>
                  <small>Минимум заказа</small>
                  <b>
                    {qty(s.order_min)} {s.currency}
                  </b>
                </div>
                <div className="actions">
                  <button
                    className="icon"
                    aria-label={"Изменить " + s.name}
                    onClick={() => show(i)}
                  >
                    <Pencil />
                  </button>
                  <button
                    className="icon"
                    aria-label={"Убрать " + s.name}
                    onClick={() => {
                      select(s);
                      show("remove");
                    }}
                  >
                    <Trash2 />
                  </button>
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <Empty>
            {suppliers.length
              ? "Нет совпадений. Проверьте название."
              : "Сохраните условия первого поставщика или укажите его прямо в заявке."}
          </Empty>
        )}
      </section>
      {typeof edit === "number" && (
        <EditForm
          title={selected ? "Условия поставщика" : "Новый поставщик"}
          close={close}
          submit={async (f) => {
            const row: Supplier = {
              name: String(f.get("name")).trim(),
              vat: Number(f.get("vat")),
              included: f.has("included"),
              currency: String(f.get("currency")),
              freight: f.has("unknown") ? null : String(f.get("freight")),
              order_min: String(f.get("order_min")),
            };
            const next = selected
              ? suppliers.map((s, i) => (i === edit ? row : s))
              : [...suppliers, row];
            await save({ suppliers: next });
            search("");
          }}
        >
          <label>
            Название поставщика
            <input
              required
              name="name"
              maxLength={96}
              defaultValue={selected?.name}
              readOnly={!!selected}
            />
          </label>
          <div className="formgrid">
            <SupplierFields supplier={selected} creating={!selected} />
          </div>
          <small>
            Нулевая доставка означает, что она включена в стоимость. Если цена
            доставки неизвестна, полную сумму нужно будет уточнить до
            согласования.
          </small>
        </EditForm>
      )}
      {edit === "restriction" && (
        <EditForm
          title="Выбор поставщиков"
          close={close}
          submit={(f) => save({ restricted: f.has("restricted") })}
        >
          <label className="check">
            <input
              name="restricted"
              type="checkbox"
              defaultChecked={restricted}
            />
            Разрешить в новых заявках только поставщиков из справочника
          </label>
          <p>
            Если ограничение отключено, закупщик сможет вписать нового
            поставщика в заявке.
          </p>
        </EditForm>
      )}
      {edit === "remove" && remove && (
        <EditForm
          title="Убрать поставщика?"
          close={close}
          button="Убрать из справочника"
          submit={() =>
            save({ suppliers: suppliers.filter((s) => s !== remove) })
          }
        >
          <p>
            Условия <b>{remove.name}</b> перестанут подставляться при загрузке
            прайса. Уже созданные заявки останутся доступными.
          </p>
        </EditForm>
      )}
    </>
  );
}
