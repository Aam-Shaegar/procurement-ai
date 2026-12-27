import assert from "node:assert/strict";
import test from "node:test";
import { previewSuppliers, columnNames } from "./src/suppliers.ts";

const row = "Материалы, центр\trub\t20 %\tНет\t1\u00a0230,55\t2000";

test("Вставка из таблицы сохраняет копейки, условие НДС и порядок", () => {
  const result = previewSuppliers(
    columnNames +
      "\r\n" +
      row +
      '\r\n"ООО ""Запад"""\tCNY\t0\tда\t0\t\r\nВосток\tEUR\t0\tда\t\t0',
    [],
  );
  assert.deepEqual(result.errors, []);
  assert.equal(result.simple, false);
  assert.deepEqual(result.rows[0], {
    line: 2,
    supplier: {
      name: "Материалы, центр",
      currency: "RUB",
      vat: 20,
      included: false,
      freight: "1230.55",
      order_min: "2000",
    },
  });
  assert.equal(result.rows[1].supplier.name, 'ООО "Запад"');
  assert.equal(result.rows[1].supplier.freight, "0");
  assert.equal(result.rows[2].supplier.freight, null);
});

test("Список названий оставляет доставку неизвестной и обнаруживает дубли до записи", () => {
  const existing = previewSuppliers(row, []).rows.map((r) => r.supplier);
  const result = previewSuppliers(
    "Склад\n\nСКЛАД \nматериалы,    центр",
    existing,
  );
  assert.equal(result.simple, true);
  assert.equal(result.rows.length, 1);
  assert.equal(result.rows[0].supplier.freight, null);
  assert.match(result.errors[0], /Строка 3 .*повтор строки 1/);
  assert.match(result.errors[1], /Строка 4 .*уже есть/);
  assert.equal(existing.length, 1);
});

test("Ошибочные суммы, формулы, число колонок и условия не принимаются", () => {
  for (const text of [
    "",
    columnNames,
    "=A1",
    "Склад\tрубль",
    row.replace("rub", "xyz"),
    row.replace("20 %", "101"),
    row.replace("Нет", ""),
    row.replace("2000", "1 5"),
    row.replace("2000", "-1"),
    row.replace("2000", "1.003"),
    row.replace("2000", "10000000000000"),
    row + "\nСклад",
    '"Название с\nпереносом"',
    "\t" + row.slice(row.indexOf("rub")),
    "а".repeat(256001),
  ])
    assert.ok(previewSuppliers(text, []).errors.length > 0);
});

test("Лимит учитывает весь справочник компании", () => {
  const names = Array.from({ length: 500 }, (_, i) => "Группа " + i).join("\n");
  assert.equal(previewSuppliers(names, []).rows.length, 500);
  assert.match(
    previewSuppliers(names, [{ name: "Уже есть" }]).errors[0],
    /500/,
  );
});
