import { useState } from "react";
import { ShieldCheck, UserRoundCheck } from "lucide-react";
import { categories, roleName, rub, type Role } from "./api";
import type { Member, Settings } from "./company";

export function readiness(data: Settings) {
  const active = data.members.filter((m) => m.enabled && !m.needs_factor);
  const buyers = new Set(
    active.filter((m) => m.roles.includes("buyer")).map((m) => m.login),
  );
  const managers = active.filter(
    (m) => m.roles.includes("manager") && Number(m.max_amount) > 0,
  );
  const coverage = categories(data.assortment)
    .filter((category) => data.assortment.active.includes(category.code))
    .map((category) => {
      const qualified = managers
        .filter((m) => m.category === "all" || m.category === category.code)
        .sort((a, b) => Number(b.max_amount) - Number(a.max_amount));
      const first = qualified[0];
      const available = Number(first?.max_amount ?? 0);
      const second =
        data.organization.separate && first && buyers.has(first.login);
      const limit = second ? Number(qualified[1]?.max_amount ?? 0) : available;
      return { category, limit, partial: available > 0 && buyers.size > 1 };
    });
  const required: Role[] = ["buyer", "expert", "manager", "accountant"];
  const missing = required.filter((role) =>
    role === "manager"
      ? coverage.some((item) => !item.limit)
      : !active.some((m) => m.roles.includes(role)),
  );
  return { missing, coverage };
}

export function Coverage({ data }: { data: Settings }) {
  const { missing, coverage } = readiness(data);
  const incomplete = coverage.some((row) => row.limit === 0);
  return (
    <section className="permissions">
      <div className="permission-status">
        <UserRoundCheck />
        <div>
          <b>
            {missing.length
              ? "Проверьте состав команды"
              : "Основные роли назначены"}
          </b>
          <p>
            {missing.length
              ? "Для закупки ещё нужны · " +
                missing.map((r) => roleName[r]).join(", ")
              : "В каждой активной категории есть согласующий для каждого закупщика."}
          </p>
        </div>
      </div>
      <details open={incomplete}>
        <summary>Согласование по категориям</summary>
        <div className="permission-details">
          {coverage.map(({ category, limit, partial }) => (
            <div className="between wrap" key={category.code}>
              <b>{category.name}</b>
              <span className={limit ? "covered" : "uncovered"}>
                {limit
                  ? "До " + rub(limit)
                  : partial
                    ? "Часть закупщиков без согласующего"
                    : "Нет согласующего с лимитом"}
              </span>
            </div>
          ))}
        </div>
        <p>
          Показана сумма, для которой у каждого закупщика есть подходящий
          руководитель. При разделении ролей автор и отправитель заявки не могут
          её утвердить. Для окончательного решения учитываются участники
          конкретной заявки.
        </p>
      </details>
    </section>
  );
}

const descriptions: Record<Role, string> = {
  buyer: "Заявки и расчёт заказа",
  operator: "Прайсы и проверка колонок",
  expert: "Сверка и допуск предложений",
  manager: "Согласование и возврат",
  accountant: "Выгрузка и приёмка",
  owner: "Настройки и управление доступом",
  analyst: "Сводные показатели",
  support: "Диагностика без цен",
  connector: "Обмен с 1С",
};

const presets: [string, Role[]][] = [
  ["Закупка и сверка", ["buyer", "operator", "expert"]],
  ["Только согласование", ["manager"]],
  ["Документы и приёмка", ["accountant"]],
];

const separate: Role[] = ["analyst", "support", "connector"];

export function Permissions({
  data,
  user,
  inviting,
}: {
  data: Settings;
  user: Member;
  inviting: boolean;
}) {
  const [rights, select] = useState(user.roles);
  const [category, choose] = useState(user.category);
  const isolated = rights.some((r) => separate.includes(r));
  const manager = rights.includes("manager");
  return (
    <>
      {inviting && (
        <div className="preset-list">
          <h3>Наборы прав</h3>
          <div className="actions wrap">
            {presets.map(([label, roles]) => (
              <button
                type="button"
                key={label}
                aria-pressed={
                  rights.length === roles.length &&
                  roles.every((r) => rights.includes(r))
                }
                onClick={() => select(roles)}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
      )}
      <fieldset className="permission-choices">
        <legend>Права сотрудника</legend>
        <div className="formgrid">
          {(Object.keys(roleName) as Role[])
            .filter(
              (r) =>
                r !== "connector" ||
                (!inviting &&
                  (data.preferences.onec || user.roles.includes("connector"))),
            )
            .map((r) => (
              <label key={r} className="check">
                <input
                  type="checkbox"
                  name="roles"
                  value={r}
                  aria-label={roleName[r]}
                  checked={rights.includes(r)}
                  required={rights.length === 0}
                  onChange={(e) => {
                    if (!e.target.checked)
                      select(rights.filter((role) => role !== r));
                    else if (isolated || separate.includes(r)) select([r]);
                    else select([...rights, r]);
                  }}
                />
                <span>
                  {roleName[r]}
                  <small>{descriptions[r]}</small>
                </span>
              </label>
            ))}
        </div>
      </fieldset>
      <small>
        При выборе аналитика, поддержки или коннектора остальные права
        снимаются. Для них нужны отдельные учётные записи.
      </small>
      {rights.includes("owner") && (
        <p className="warning">
          Владелец сможет выдавать права другим сотрудникам, менять правила
          компании и восстанавливать доступ. Назначайте эту роль только
          ответственным за администрирование.
        </p>
      )}
      {manager ? (
        <>
          <div className="formgrid">
            <label>
              Лимит согласования, ₽
              <input
                type="number"
                name="limit"
                step=".01"
                min={category === "none" ? 0 : 0.01}
                max="9999999999999.99"
                defaultValue={Number(user.max_amount) ? user.max_amount : ""}
                required
                placeholder="Укажите сумму"
              />
            </label>
            <label>
              Категория для согласования
              <select
                name="category"
                value={category}
                onChange={(e) => choose(e.target.value)}
              >
                {categories(data.assortment)
                  .filter(
                    (c) =>
                      data.assortment.active.includes(c.code) ||
                      c.code === user.category,
                  )
                  .map((c) => (
                    <option key={c.code} value={c.code}>
                      {c.name}
                      {data.assortment.active.includes(c.code)
                        ? ""
                        : " · в архиве"}
                    </option>
                  ))}
                <option value="all">Все категории, включая будущие</option>
                <option value="none">Не разрешена</option>
              </select>
            </label>
          </div>
          {category === "all" && (
            <p className="warning">
              Руководитель сможет согласовывать и категории, которые вы добавите
              позже.
            </p>
          )}
          {data.organization.separate && rights.includes("buyer") && (
            <p className="notice">
              <ShieldCheck />
              Заявки этого закупщика должен согласовать другой руководитель.
            </p>
          )}
        </>
      ) : (
        <>
          <input type="hidden" name="limit" value={user.max_amount} />
          <input type="hidden" name="category" value={user.category} />
        </>
      )}
    </>
  );
}
