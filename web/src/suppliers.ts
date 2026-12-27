import type { Supplier } from "./api";

export const columns = [
  "Поставщик",
  "Валюта",
  "НДС, %",
  "НДС включён",
  "Доставка",
  "Минимум заказа",
];
export const columnNames = columns.join("\t");

export type SupplierRow = { line: number; supplier: Supplier };
type Sheet = { rows: SupplierRow[]; errors: string[]; simple: boolean };

function key(name: string) {
  return name.normalize("NFC").toLowerCase().replace(/\s+/g, " ").trim();
}

function value(cell: string) {
  const clean = cell.trim();
  if (!clean.startsWith('"')) return clean;
  if (!/^"(?:[^"]|"")*"$/.test(clean))
    throw new Error("Проверьте кавычки или перенос строки в ячейке");
  return clean.slice(1, -1).replaceAll('""', '"').trim();
}

function amount(input: string, title: string) {
  if (
    !/^(?:\d{1,13}|\d{1,3}(?:[ \u00a0\u202f]\d{3}){1,4})(?:[,.]\d{1,2})?$/.test(
      input,
    )
  ) {
    throw new Error(
      title + " — укажите сумму от нуля, не более двух цифр после запятой",
    );
  }
  const normalized = input.replace(/[ \u00a0\u202f]/g, "").replace(",", ".");
  if (normalized.split(".")[0].length > 13)
    throw new Error(title + " — сумма превышает лимит");
  return normalized;
}

function read(cells: string[]): Supplier {
  const [
    name,
    currency = "RUB",
    vat = "0",
    included = "да",
    freight = "",
    minimum = "",
  ] = cells.map(value);
  if (!name || name.length > 96 || /\p{C}/u.test(name) || /^[=+@]/.test(name)) {
    throw new Error(
      "Нужно название до 96 знаков без формул и служебных символов",
    );
  }
  if (!["RUB", "USD", "EUR", "CNY"].includes(currency.toUpperCase())) {
    throw new Error("Валюта должна быть RUB, USD, EUR или CNY");
  }
  const rate = vat.replace(/\s*%$/, "");
  if (!/^\d{1,3}$/.test(rate) || Number(rate) > 100)
    throw new Error("НДС — целое число от 0 до 100");
  const tax = key(included).replaceAll("ё", "е");
  if (!["да", "нет"].includes(tax))
    throw new Error("В столбце «НДС включён» нужно «да» или «нет»");
  return {
    name,
    currency: currency.toUpperCase(),
    vat: Number(rate),
    included: tax === "да",
    freight: freight ? amount(freight, "Доставка") : null,
    order_min: minimum ? amount(minimum, "Минимум заказа") : "0",
  };
}

export function previewSuppliers(text: string, existing: Supplier[]): Sheet {
  const rows: SupplierRow[] = [];
  const errors: string[] = [];
  const existingKeys = new Set(existing.map((s) => key(s.name)));
  const seen = new Map<string, number>();
  if (text.length > 256000)
    return {
      rows,
      errors: [
        "Список слишком большой. Вставьте до 500 строк и 256 000 знаков.",
      ],
      simple: false,
    };
  const lines = text.split(/\r\n?|\n/);
  let width = 0;
  let count = 0;
  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i];
    if (!raw.trim()) continue;
    const line = i + 1;
    const cells = raw.split("\t");
    if (!width) {
      width = cells.length;
      if (width !== 1 && width !== columns.length)
        return {
          rows,
          errors: [
            "Скопируйте один столбец с названиями или шесть столбцов с условиями. Разделитель — табуляция.",
          ],
          simple: false,
        };
      if (cells.every((cell, j) => key(cell) === key(columns[j]))) continue;
    }
    count++;
    if (count + existing.length > 500) {
      errors.push(
        "С учётом уже сохранённых записей допускается до 500 поставщиков.",
      );
      break;
    }
    try {
      if (cells.length !== width)
        throw new Error("Проверьте число столбцов и переносы строк");
      const supplier = read(cells);
      const identity = key(supplier.name);
      if (existingKeys.has(identity))
        throw new Error(
          "Поставщик уже есть в справочнике. Измените условия в его карточке",
        );
      const first = seen.get(identity);
      if (first !== undefined) throw new Error("Это повтор строки " + first);
      seen.set(identity, line);
      rows.push({ line, supplier });
    } catch (error) {
      errors.push("Строка " + line + " · " + (error as Error).message);
    }
  }
  if (!count) errors.push("Добавьте хотя бы одну строку с поставщиком");
  return { rows, errors, simple: width === 1 };
}
