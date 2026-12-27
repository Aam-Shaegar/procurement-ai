import { useState } from "react";
import {
  Archive,
  ArchiveRestore,
  Boxes,
  CircleCheck,
  Plus,
  Star,
} from "lucide-react";
import { api, categories, type Assortment, type Category } from "./api";
import type { Settings } from "./company";
import { EditForm } from "./common";
import { TemplateDownload } from "./templates";

const examples: Omit<Category, "code">[] = [
  {
    name: "Офисная бумага",
    unit: "пачка",
    fields: ["Формат", "Плотность, г/м²", "Листов в пачке"],
  },
  { name: "Кабель", unit: "м", fields: ["Сечение, мм²", "Материал"] },
  {
    name: "Строительные смеси",
    unit: "кг",
    fields: ["Состав", "Марка", "Назначение"],
  },
  {
    name: "Рабочие перчатки",
    unit: "пара",
    fields: ["Размер", "Материал", "Покрытие"],
  },
];

function CategoryFields({ item }: { item?: Category }) {
  const [template, preset] = useState(-1);
  const selected = item || examples[template];
  return (
    <>
      {!item && (
        <label>
          Взять за основу
          <select
            value={template}
            onChange={(e) => preset(Number(e.target.value))}
          >
            <option value="-1">Своя структура</option>
            {examples.map((ex, i) => (
              <option value={i} key={ex.name}>
                {ex.name}
              </option>
            ))}
          </select>
        </label>
      )}
      <div className="stack" key={String(template)}>
        <div className="formgrid">
          <label>
            Название категории
            <input
              name="name"
              required
              maxLength={96}
              defaultValue={item ? "" : selected?.name}
              placeholder="Например, Трубы"
            />
          </label>
          <label>
            Базовая единица
            <input
              name="unit"
              required
              maxLength={24}
              defaultValue={selected?.unit}
              placeholder="м, кг, шт, комплект"
            />
          </label>
        </div>
        <label>
          Обязательные характеристики
          <textarea
            name="fields"
            rows={5}
            required
            defaultValue={selected?.fields.join("\n")}
            placeholder={"Материал\nДиаметр, мм\nТолщина стенки, мм"}
          />
        </label>
      </div>
      <small>
        От 1 до 8 характеристик, каждая с новой строки. Эти заголовки появятся в
        обоих бланках Excel. Код, название, количество, единица и цены уже
        предусмотрены.
      </small>
      <label className="check">
        <input type="checkbox" name="default" defaultChecked />
        Выбирать эту категорию в новых заявках
      </label>
      <p className="notice">
        Укажите единицу, в которой можно задавать целые количества. Например,
        для отрезков по полметра используйте сантиметры. После сохранения
        структуру можно скопировать в новую категорию.
      </p>
    </>
  );
}

type Action = "add" | "default" | "archive" | "restore";

export function Catalog({
  data,
  refresh,
}: {
  data: Settings;
  refresh: () => Promise<void>;
}) {
  const { assortment } = data;
  const [action, edit] = useState<{ type: Action; item?: Category }>();
  const ordered = categories(assortment).sort(
    (a, b) =>
      Number(b.code === assortment.default) -
        Number(a.code === assortment.default) ||
      Number(assortment.active.includes(b.code)) -
        Number(assortment.active.includes(a.code)),
  );
  const change = async (value: Assortment) => {
    await api("/settings/assortment", "PUT", {
      config_version: data.organization.config_version,
      ...value,
    });
    await refresh();
  };
  async function submit(form: FormData) {
    if (!action) return;
    if (action.type === "add") {
      const item: Category = {
        code: "cat_" + crypto.randomUUID().replaceAll("-", ""),
        name: String(form.get("name")).trim(),
        unit: String(form.get("unit")).trim(),
        fields: String(form.get("fields"))
          .split(/\r?\n/)
          .map((x) => x.trim())
          .filter(Boolean),
      };
      if (
        !item.fields.length ||
        item.fields.length > 8 ||
        item.fields.some((s) => s.length > 64)
      )
        throw new Error(
          "Укажите от 1 до 8 характеристик, не более 64 знаков в каждой.",
        );
      await change({
        categories: [...assortment.categories, item],
        active: [...assortment.active, item.code],
        default: form.has("default") ? item.code : assortment.default,
      });
    } else if (action.item) {
      const key = action.item.code;
      if (action.type === "default")
        await change({ ...assortment, default: key });
      if (action.type === "archive")
        await change({
          ...assortment,
          active: assortment.active.filter((c) => c !== key),
        });
      if (action.type === "restore")
        await change({ ...assortment, active: [...assortment.active, key] });
    }
  }
  const titles: Record<Action, string> = {
    add: "Новая категория",
    default: "Выбирать по умолчанию?",
    archive: "Скрыть из новых заявок?",
    restore: "Вернуть в активные категории?",
  };
  return (
    <>
      <div className="between wrap">
        <div className="category-intro">
          <h2>Категории товаров</h2>
          <p className="muted">
            У каждой категории свои единица измерения и колонки для сверки. Одна
            заявка содержит товары одной категории.
          </p>
        </div>
        <button className="primary" onClick={() => edit({ type: "add" })}>
          <Plus />
          Добавить категорию
        </button>
      </div>
      <div className="company-grid">
        {ordered.map((item) => {
          const active = assortment.active.includes(item.code);
          const main = assortment.default === item.code;
          const metric = item.code === "fasteners";
          const lead = data.members.some(
            (m) =>
              m.enabled &&
              !m.needs_factor &&
              m.roles.includes("manager") &&
              Number(m.max_amount) > 0 &&
              (m.category === "all" || m.category === item.code),
          );
          return (
            <article className="card panel stack category-item" key={item.code}>
              <div className="between wrap">
                <h2 className="settings-title">
                  <Boxes />
                  {item.name}
                </h2>
                {main ? (
                  <span className="badge exact">
                    <CircleCheck />
                    По умолчанию
                  </span>
                ) : !active ? (
                  <span className="badge">Архив</span>
                ) : null}
              </div>
              <p>
                {metric
                  ? "Болты с метрической резьбой. Размер и класс можно определить по наименованию."
                  : "Сверка по коду заказчика или единственному точному набору значений. Каждую новую пару проверяет эксперт."}
              </p>
              <div className="category-fields">
                <b>{item.unit}</b>
                {item.fields.map((field) => (
                  <span key={field}>{field}</span>
                ))}
              </div>
              {active && !lead && (
                <small>
                  Назначьте руководителя с лимитом и правом согласования этой
                  категории.
                </small>
              )}
              {active && (
                <div className="actions wrap">
                  <TemplateDownload category={item.code} demand />
                  <TemplateDownload category={item.code} />
                </div>
              )}
              <div className="category-actions actions wrap">
                {!metric && (
                  <button
                    className="link"
                    onClick={() => edit({ type: "add", item })}
                  >
                    Создать похожую
                  </button>
                )}
                {active && !main && (
                  <button
                    className="link"
                    onClick={() => edit({ type: "default", item })}
                  >
                    <Star />
                    Выбирать по умолчанию
                  </button>
                )}
                {!main && (
                  <button
                    className="link"
                    onClick={() =>
                      edit({ type: active ? "archive" : "restore", item })
                    }
                  >
                    {active ? (
                      <>
                        <Archive />В архив
                      </>
                    ) : (
                      <>
                        <ArchiveRestore />
                        Восстановить
                      </>
                    )}
                  </button>
                )}
                {main && metric && (
                  <small>
                    Чтобы убрать крепёж, выберите другую категорию по умолчанию.
                  </small>
                )}
                {!metric && (
                  <details>
                    <summary>Код для API</summary>
                    <code>{item.code}</code>
                  </details>
                )}
              </div>
            </article>
          );
        })}
      </div>
      {action && (
        <EditForm
          title={titles[action.type]}
          submit={submit}
          close={() => edit(undefined)}
          button={action.type === "add" ? "Создать категорию" : "Подтвердить"}
        >
          {action.type === "add" ? (
            <CategoryFields item={action.item} />
          ) : (
            <p>
              <b>{action.item?.name}</b> · Настройка применяется к новым
              заявкам. Сохранённые документы и полномочия руководителей
              останутся прежними.
            </p>
          )}
        </EditForm>
      )}
    </>
  );
}
