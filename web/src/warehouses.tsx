import { useState } from "react";
import {
  Archive,
  ArchiveRestore,
  Pencil,
  Plus,
  Star,
  Warehouse as WarehouseIcon,
} from "lucide-react";
import { api, type Warehouse } from "./api";
import type { Settings } from "./company";
import { EditForm } from "./common";

type Action =
  | { kind: "create"; item?: undefined }
  | { kind: "edit" | "archive" | "restore"; item: Warehouse };

const titles = {
  create: "Новый склад",
  edit: "Редактирование склада",
  archive: "Скрыть склад из новых заявок?",
  restore: "Вернуть склад в работу?",
};
const buttons = {
  create: "Добавить склад",
  edit: "Сохранить",
  archive: "Перенести в архив",
  restore: "Восстановить склад",
};

export function Warehouses({
  data,
  refresh,
}: {
  data: Settings;
  refresh: () => Promise<void>;
}) {
  const [dialog, show] = useState<Action>();
  const {
    warehouses,
    default_warehouse: preferred,
    archived_warehouses: archived = [],
  } = data;
  const item = dialog?.item;
  const primary = !!item && item.id === preferred;
  async function submit(form: FormData) {
    if (!dialog) return;
    const editing = dialog.kind === "create" || dialog.kind === "edit";
    const field = (key: string) => String(form.get(key)).trim();
    await api("/settings/warehouse", "PUT", {
      config_version: data.organization.config_version,
      warehouse: editing
        ? {
            id: item?.id ?? field("id"),
            name: field("name"),
            division: field("division"),
          }
        : item,
      active: dialog.kind !== "archive",
      preferred: primary || form.has("primary"),
      create: dialog.kind === "create",
    });
    await refresh();
  }
  const row = (w: Warehouse, hidden: boolean) => (
    <li key={w.id}>
      <div>
        <span>
          {w.name} · {w.division}
        </span>
        <div className="actions wrap">
          <code>{w.id}</code>
          {w.id === preferred && (
            <small className="preferred">
              <Star />
              Основной
            </small>
          )}
        </div>
      </div>
      <div className="actions">
        {hidden ? (
          <button
            className="icon"
            title="Восстановить"
            aria-label={"Восстановить склад " + w.name}
            onClick={() => show({ kind: "restore", item: w })}
          >
            <ArchiveRestore />
          </button>
        ) : (
          <>
            <button
              className="icon"
              title="Изменить"
              aria-label={"Изменить склад " + w.name}
              onClick={() => show({ kind: "edit", item: w })}
            >
              <Pencil />
            </button>
            {w.id !== preferred && (
              <button
                className="icon"
                title="В архив"
                aria-label={"В архив склад " + w.name}
                onClick={() => show({ kind: "archive", item: w })}
              >
                <Archive />
              </button>
            )}
          </>
        )}
      </div>
    </li>
  );
  return (
    <article id="warehouses" className="card panel stack">
      <div className="between wrap">
        <h2 className="settings-title">
          <WarehouseIcon />
          Склады
        </h2>
        <button
          aria-label="Добавить склад"
          onClick={() => show({ kind: "create" })}
        >
          <Plus />
          Добавить
        </button>
      </div>
      <ul className="location-list">{warehouses.map((w) => row(w, false))}</ul>
      {!!archived.length && (
        <details>
          <summary>Склады в архиве · {archived.length}</summary>
          <ul className="location-list">{archived.map((w) => row(w, true))}</ul>
        </details>
      )}
      {dialog && (
        <EditForm
          title={titles[dialog.kind]}
          button={buttons[dialog.kind]}
          close={() => show(undefined)}
          submit={submit}
        >
          {dialog.kind === "create" || dialog.kind === "edit" ? (
            <>
              <label>
                Код склада
                <input
                  name="id"
                  required
                  maxLength={96}
                  readOnly={!!item}
                  defaultValue={item?.id}
                  placeholder="Например, north"
                />
              </label>
              <label>
                Название
                <input
                  name="name"
                  required
                  maxLength={96}
                  defaultValue={item?.name}
                />
              </label>
              <label>
                Подразделение
                <input
                  name="division"
                  required
                  maxLength={96}
                  defaultValue={item?.division}
                />
              </label>
              <label className="check">
                <input
                  type="checkbox"
                  name="primary"
                  defaultChecked={primary}
                  disabled={primary}
                />
                Выбирать этот склад в новых заявках
              </label>
              <p className="muted">
                {item
                  ? "Код сохраняется для связи с учётной системой. Прежние заявки сохранят исходное название и подразделение. Для нового места поставки создайте отдельный склад."
                  : "Код связывает заявки и заказы с местом поставки. После создания его нельзя изменить."}
              </p>
              {primary && (
                <p className="notice">
                  Чтобы убрать этот склад в архив, сначала назначьте другой
                  основным.
                </p>
              )}
            </>
          ) : (
            <>
              <p>
                <b>{item?.name}</b> · {item?.division}
              </p>
              <p>
                {dialog.kind === "archive"
                  ? "Склад останется в фильтре и в ранее созданных заявках. После переноса в архив выбрать его для новой закупки будет нельзя."
                  : "Склад снова станет доступен для новых закупок. Код для связи с учётной системой останется прежним."}
              </p>
            </>
          )}
        </EditForm>
      )}
    </article>
  );
}
