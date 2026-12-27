import { useState } from "react";
import { ArrowDown, ArrowUp, Plus, X } from "lucide-react";
import { objective, type Supplier, type Policy, type Preferences } from "./api";

export function readPolicy(form: FormData): Policy {
  return {
    tolerance: Number(form.get("tolerance")),
    penalty: String(form.get("penalty")),
    split: form.has("split"),
    objective: String(form.get("objective")),
    seconds: Number(form.get("seconds")),
  };
}

export function PolicyFields({
  policy,
  unit = "шт.",
}: {
  policy?: Policy;
  unit?: string;
}) {
  return (
    <>
      <label>
        Цель расчёта
        <select name="objective" defaultValue={policy?.objective ?? "cost"}>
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
            defaultValue={policy?.tolerance ?? 5}
            min={0}
            max={100}
            required
          />
        </label>
        <label>
          Штраф, ₽ за {unit}
          <input
            type="number"
            name="penalty"
            step=".01"
            defaultValue={policy?.penalty ?? 0}
            min={0}
            max={1000000}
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
          defaultValue={policy?.seconds ?? 15}
          required
        />
      </label>
      <label className="check">
        <input
          name="split"
          type="checkbox"
          defaultChecked={policy?.split ?? false}
        />
        Разрешить дробление строки
      </label>
    </>
  );
}

export function SupplierFields({
  supplier,
  creating = false,
}: {
  supplier?: Supplier;
  creating?: boolean;
}) {
  const [unknown, setUnknown] = useState(
    creating || supplier?.freight === null,
  );
  return (
    <>
      <label>
        Валюта
        <select name="currency" defaultValue={supplier?.currency ?? "RUB"}>
          {["RUB", "USD", "EUR", "CNY"].map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
      </label>
      <label>
        НДС, %
        <input
          type="number"
          name="vat"
          min={0}
          max={100}
          defaultValue={supplier?.vat ?? 0}
          required
        />
      </label>
      <label>
        Доставка за заказ
        <input
          type="number"
          name="freight"
          disabled={unknown}
          placeholder={unknown ? "Нужно уточнить" : "0, если включена"}
          defaultValue={supplier?.freight ?? ""}
          min={0}
          step=".01"
          required
        />
      </label>
      <label>
        Минимум заказа
        <input
          type="number"
          name="order_min"
          min={0}
          step=".01"
          defaultValue={supplier?.order_min ?? 0}
          required
        />
      </label>
      <label className="check">
        <input
          type="checkbox"
          name="included"
          defaultChecked={supplier?.included ?? true}
        />
        Налог включён в цену
      </label>
      <label className="check">
        <input
          type="checkbox"
          name="unknown"
          checked={unknown}
          onChange={(e) => setUnknown(e.target.checked)}
        />
        Доставка неизвестна
      </label>
    </>
  );
}

export function SupplierPicker({ preferences }: { preferences?: Preferences }) {
  const [chosen, setChosen] = useState<string[]>([]);
  const [extra, setExtra] = useState("");
  const suppliers = preferences?.suppliers || [];
  const available = suppliers.filter((s) => !chosen.includes(s.name));
  const trimmed = extra.trim();
  function reorder(index: number, change: number) {
    const updated = [...chosen];
    updated.splice(index, 1);
    updated.splice(index + change, 0, chosen[index]);
    setChosen(updated);
  }
  if (!suppliers.length)
    return (
      <label>
        Поставщики по приоритету
        <input name="suppliers" required placeholder="Через запятую" />
      </label>
    );
  return (
    <div className="supplier-picker stack">
      <div className="formgrid">
        <label>
          Поставщики по приоритету
          <select
            aria-label="Добавить из справочника"
            value=""
            required={!chosen.length && preferences?.restricted}
            disabled={chosen.length >= 50}
            onChange={(e) => {
              if (e.target.value) setChosen([...chosen, e.target.value]);
            }}
          >
            <option value="" disabled>
              {available.length ? "Выберите поставщика" : "Все добавлены"}
            </option>
            {available.map((s) => (
              <option key={s.name} value={s.name}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
        {!preferences?.restricted && (
          <label>
            Другой поставщик
            <div className="actions">
              <input
                value={extra}
                maxLength={96}
                onChange={(e) => setExtra(e.target.value)}
                placeholder="Название"
              />
              <button
                type="button"
                className="icon"
                aria-label="Добавить к заявке"
                disabled={
                  !trimmed || chosen.includes(trimmed) || chosen.length >= 50
                }
                onClick={() => {
                  setChosen([...chosen, trimmed]);
                  setExtra("");
                }}
              >
                <Plus />
              </button>
            </div>
          </label>
        )}
      </div>
      {chosen.length > 0 ? (
        <ol className="priority">
          {chosen.map((s, i) => (
            <li className="between" key={s}>
              <b>
                {i + 1}. {s}
              </b>
              <input type="hidden" name="supplier" value={s} />
              <div className="actions">
                <button
                  type="button"
                  className="icon"
                  disabled={i === 0}
                  aria-label={"Поднять " + s}
                  onClick={() => reorder(i, -1)}
                >
                  <ArrowUp />
                </button>
                <button
                  type="button"
                  className="icon"
                  disabled={i === chosen.length - 1}
                  aria-label={"Опустить " + s}
                  onClick={() => reorder(i, 1)}
                >
                  <ArrowDown />
                </button>
                <button
                  type="button"
                  className="icon"
                  aria-label={"Убрать " + s}
                  onClick={() => setChosen(chosen.filter((name) => name !== s))}
                >
                  <X />
                </button>
              </div>
            </li>
          ))}
        </ol>
      ) : (
        <small>
          Выберите хотя бы одного поставщика. Порядок задаёт приоритет в текущей
          схеме закупки.
        </small>
      )}
    </div>
  );
}
