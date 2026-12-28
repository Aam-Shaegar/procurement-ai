import { test, expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { readFileSync } from "node:fs";

async function capture(page: Page, file: string) {
  if (process.env.E2E_SHOTS)
    await page.screenshot({
      path: process.env.E2E_SHOTS + "/" + file + ".png",
      fullPage: true,
    });
}
function activeCode(seed: string) {
  return execFileSync(
    ".venv/bin/python",
    [
      "-c",
      "import sys;from scripts.code import active_code;print(active_code(sys.stdin.read()))",
    ],
    { cwd: "..", input: seed, encoding: "utf8" },
  ).trim();
}

async function enroll(
  page: Page,
  code: string,
  company = false,
  purchase = false,
) {
  await page.goto("/");
  await page.getByRole("button", { name: "Ввести приглашение" }).click();
  await page.getByLabel("Код приглашения").fill(code);
  await page.getByRole("button", { name: "Продолжить" }).click();
  if (company) {
    await page.getByLabel("Название компании").fill("Тестовая мастерская");
    await page.getByLabel("Первый склад").fill("Склад материалов");
    await page.getByLabel("Подразделение").fill("Производство");
    if (purchase) await page.getByLabel(/Я также буду создавать/).check();
    else await capture(page, "company-setup");
    await page.getByRole("button", { name: "Продолжить" }).click();
  }
  await expect(
    page.getByRole("heading", { name: "Защита аккаунта" }),
  ).toBeVisible();
  expect(await page.locator("section.factor svg").count()).toBe(1);
  expect(
    await page.evaluate(() => document.body.scrollWidth <= window.innerWidth),
  ).toBeTruthy();
  const pwd = randomBytes(28).toString("base64url");
  await page.getByLabel("Новый пароль").fill(pwd);
  await page.getByLabel("Повторите пароль").fill(pwd);
  const seed = await page.getByTestId("factor").textContent();
  if (!seed) throw new Error("Нет ключа");
  const otp = activeCode(seed);
  await page.getByLabel("Код из приложения").fill(otp);
  await page.getByRole("button", { name: "Активировать и войти" }).click();
  return { seed, pwd, otp };
}

test("Самостоятельное подключение новой компании и сотрудника", async ({
  browser,
}) => {
  const path = process.env.E2E_INVITE;
  test.setTimeout(90000);
  if (!path) throw new Error("Нужен изолированный запуск scripts.e2e");
  const owner = await browser.newPage({
    viewport: { width: 1440, height: 950 },
  });
  const user = await browser.newPage({
    viewport: { width: 390, height: 844 },
    isMobile: true,
    hasTouch: true,
  });
  const failures: string[] = [];
  for (const page of [owner, user]) {
    page.on("pageerror", (err) => failures.push(err.message));
    page.on("request", (r) => {
      if (new URL(r.url()).origin !== process.env.E2E_URL)
        failures.push("Внешний запрос");
    });
  }
  await enroll(owner, readFileSync(path, "utf8"), true);
  await expect(
    owner.getByRole("heading", { name: "Настройки", exact: true }),
  ).toBeVisible();
  await expect(
    owner.getByText("Склад материалов · Производство"),
  ).toBeVisible();
  await capture(owner, "company-overview");
  const form = owner.getByRole("dialog");
  await owner
    .getByRole("button", { name: "Изменить профиль компании" })
    .click();
  await form.getByLabel("Название компании").fill("Мастерская · снабжение");
  await expect(form.getByLabel("Разрешить обмен с 1С")).not.toBeChecked();
  await form.getByRole("button", { name: "Сохранить" }).click();
  await expect(owner.locator(".org")).toContainText("Мастерская · снабжение");
  await owner.getByRole("button", { name: "Настроить расчёт" }).click();
  await form.getByLabel("Допуск излишка").fill("3");
  await form.getByLabel("Штраф").fill("2.50");
  await form.getByLabel("Разрешить дробление строки").check();
  await form.getByRole("button", { name: "Сохранить" }).click();
  await expect(owner.getByText(/До 3%/)).toBeVisible();
  await owner.getByRole("button", { name: "Добавить склад" }).click();
  await form.getByLabel("Код склада").fill("extra");
  await form.getByLabel("Название").fill("Второй склад");
  await form.getByLabel("Подразделение").fill("Сборка");
  await form.getByLabel("Выбирать этот склад в новых заявках").check();
  await form.getByRole("button", { name: "Добавить склад" }).click();
  await expect(owner.getByText("Второй склад · Сборка")).toBeVisible();
  await expect(
    owner.getByRole("listitem").filter({ hasText: "Второй склад" }),
  ).toContainText("Основной");
  await owner
    .getByRole("button", { name: "В архив склад Склад материалов" })
    .click();
  await form.getByRole("button", { name: "Перенести в архив" }).click();
  await expect(owner.getByText("Склады в архиве · 1")).toBeVisible();
  await owner.setViewportSize({ width: 390, height: 844 });
  await capture(owner, "company-mobile");
  expect(
    await owner.evaluate(() => document.body.scrollWidth <= window.innerWidth),
  ).toBeTruthy();
  await owner.setViewportSize({ width: 1440, height: 950 });
  await owner.getByRole("button", { name: /^Поставщики \d/ }).click();
  const vendor = "Снабжение, север";
  await owner.getByRole("button", { name: "Добавить поставщика" }).click();
  await form.getByLabel("Название поставщика").fill(vendor);
  await form.getByLabel("Доставка неизвестна").uncheck();
  await form.getByLabel("Доставка за заказ").fill("420");
  await form.getByLabel("Минимум заказа").fill("500");
  await form.getByLabel("НДС, %").fill("12");
  await form.getByLabel("Налог включён в цену").uncheck();
  await form.getByRole("button", { name: "Сохранить" }).click();
  await expect(owner.getByRole("heading", { name: vendor })).toBeVisible();
  await owner.getByRole("button", { name: "Добавить из таблицы" }).click();
  const text = form.getByLabel("Строки поставщиков");
  await text.fill("Участок\n" + vendor);
  await form.getByRole("button", { name: "Проверить список" }).click();
  await expect(form.getByRole("alert")).toContainText("Строка 2");
  await expect(
    form.getByRole("button", { name: "Добавить в справочник" }),
  ).toHaveCount(0);
  await text.fill("Запад\tRUB\t10\tда\t123,50\t2500\nСклад\tCNY\t0\tнет\t\t0");
  await form.getByRole("button", { name: "Проверить список" }).click();
  await expect(form.getByText("Уточнить")).toBeVisible();
  await capture(owner, "paste-suppliers");
  const before = await (await owner.request.get("/v1/settings")).json();
  expect(before.preferences.suppliers).toHaveLength(1);
  await form.getByRole("button", { name: "Добавить в справочник" }).click();
  await expect(owner.getByRole("heading", { name: "Запад" })).toBeVisible();
  const after = await (await owner.request.get("/v1/settings")).json();
  expect(after.preferences.suppliers).toHaveLength(3);
  expect(after.preferences.suppliers[0]).toEqual(
    before.preferences.suppliers[0],
  );
  expect(after.preferences.suppliers[1]).toMatchObject({
    name: "Запад",
    freight: "123.50",
    vat: 10,
  });
  expect(after.preferences.suppliers[2]).toMatchObject({
    name: "Склад",
    freight: null,
    currency: "CNY",
  });
  await owner.getByRole("button", { name: "Свободный выбор" }).click();
  await form.getByLabel(/только поставщиков из справочника/).check();
  await form.getByRole("button", { name: "Сохранить" }).click();
  await expect(
    owner.getByRole("button", { name: "Только из справочника" }),
  ).toBeVisible();
  await capture(owner, "company-vendors");
  await owner.getByRole("button", { name: /^Команда \d/ }).click();
  await capture(owner, "company-team");
  await owner.getByRole("button", { name: "Пригласить", exact: true }).click();
  const dialog = owner.getByRole("dialog");
  await dialog.getByLabel("Логин").fill("team");
  await dialog.getByLabel("Аналитик", { exact: true }).check();
  await expect(
    dialog.getByLabel("Закупщик", { exact: true }),
  ).not.toBeChecked();
  await dialog.getByRole("button", { name: "Закупка и сверка" }).click();
  await expect(
    dialog.getByLabel("Аналитик", { exact: true }),
  ).not.toBeChecked();
  for (const name of ["Закупщик", "Эксперт", "Оператор"]) {
    await expect(dialog.getByLabel(name, { exact: true })).toBeChecked();
  }
  await expect(
    dialog.getByLabel("Владелец", { exact: true }),
  ).not.toBeChecked();
  await capture(owner, "team-invite");
  await expect(dialog.locator('input[type="password"]')).toHaveCount(0);
  await dialog.getByRole("button", { name: "Создать приглашение" }).click();
  const code = await dialog.getByTestId("invitation").textContent();
  if (!code) throw new Error("Приглашение не создано");
  await dialog.getByRole("button", { name: "Готово" }).click();
  await user.addInitScript(() => {
    Object.defineProperty(window, "sessionStorage", {
      get() {
        throw new DOMException("Недоступно", "SecurityError");
      },
    });
  });
  await user.route(
    /\/v1\/requests\?/,
    (route) =>
      route.fulfill({ status: 503, json: { message: "Временно недоступно" } }),
    { times: 1 },
  );
  await enroll(user, code);
  await expect(
    user.getByRole("heading", { name: "Заявки на закупку" }),
  ).toBeVisible();
  await expect(user.getByText("Крепёж для сборочного цеха")).toHaveCount(0);
  await expect(user.getByRole("button", { name: "Настройки" })).toHaveCount(0);
  await expect(user.getByText(/Браузер ограничил память/)).toBeVisible();
  await user.getByRole("button", { name: "Повторить загрузку" }).click();
  await expect(user.getByText("Подготовьте первую заявку")).toBeVisible();
  const firstDownload = user.waitForEvent("download");
  await user.getByRole("button", { name: "Скачать первый бланк" }).click();
  expect(await (await firstDownload).failure()).toBeNull();
  await user.getByRole("button", { name: "Меню", exact: true }).click();
  await expect(
    user.getByRole("button", { name: "Закрыть меню" }),
  ).toBeFocused();
  await expect(
    user.getByRole("button", { name: "Настройки", exact: true }),
  ).toHaveCount(0);
  await capture(user, "drawer-mobile");
  await user.keyboard.press("Escape");
  await expect(
    user.getByRole("button", { name: "Меню", exact: true }),
  ).toBeFocused();
  await user.getByRole("button", { name: "Помощь по кабинету" }).click();
  const help = user.getByRole("dialog", { name: "Помощь по кабинету" });
  await expect(help.locator("details[open] summary")).toHaveText(
    "С чего начать закупку?",
  );
  await help.getByLabel("Найти ответ").fill("телефон");
  await expect(
    help.getByText("Как заменить телефон или пароль?"),
  ).toBeVisible();
  await capture(user, "guide-mobile");
  await user.keyboard.press("Escape");
  await expect(help).toHaveCount(0);
  await user.getByLabel("Найти заявку").fill("ABC");
  await user.getByRole("button", { name: "Сбросить фильтры" }).click();
  await expect(user.getByText("Подготовьте первую заявку")).toBeVisible();
  expect(
    await user.evaluate(() => document.body.scrollWidth <= window.innerWidth),
  ).toBeTruthy();
  await capture(user, "company-empty");
  await user.getByRole("button", { name: "Новая заявка" }).click();
  await user.getByLabel("Номер заявки").fill("SR-1");
  await user.getByLabel("Название", { exact: true }).fill("Пробная закупка");
  const place = user
    .getByRole("dialog")
    .getByRole("combobox", { name: "Склад поставки" });
  await expect(place).toHaveValue("extra");
  await expect(place.locator("option")).toHaveCount(1);
  await expect(user.getByLabel("Другой поставщик")).toHaveCount(0);
  await user.getByLabel("Добавить из справочника").selectOption(vendor);
  await user
    .locator("input[type=file]")
    .setInputFiles("../examples/demand.csv");
  await user.getByRole("button", { name: "Создать заявку" }).click();
  await user.getByRole("heading", { name: "Прайсы поставщиков" }).waitFor();
  const stored = await (await user.request.get("/v1/requests/SR-1")).json();
  expect(stored.request).toMatchObject({
    warehouse: "extra",
    warehouse_name: "Второй склад",
    warehouse_division: "Сборка",
  });
  await expect(
    user.getByRole("combobox", { name: "Поставщик", exact: true }),
  ).toHaveValue(vendor);
  await user.locator("input[type=file]").setInputFiles("../examples/a.csv");
  await expect(user.getByLabel("Доставка за заказ")).toHaveValue("420");
  await expect(user.getByLabel("Минимум заказа")).toHaveValue("500");
  await expect(user.getByLabel("НДС, %")).toHaveValue("12");
  await expect(user.getByLabel("Налог включён в цену")).not.toBeChecked();
  await user.getByRole("button", { name: "Начать импорт" }).click();
  await expect(user.getByText("Готово", { exact: true })).toBeVisible();
  await capture(user, "company-prices");
  await user.route(
    /\/v1\/requests\/SR-1\/matrix\?/,
    (route) =>
      route.fulfill({
        status: 200,
        contentType: "text/html",
        body: "<html></html>",
      }),
    { times: 1 },
  );
  await user.goto("/#/matrix/SR-1");
  await expect(user.getByText(/Сервер вернул неожиданный ответ/)).toBeVisible();
  await user.getByRole("button", { name: "Повторить загрузку" }).click();
  await expect(
    user.getByRole("columnheader", { name: "Позиция заявки" }),
  ).toBeVisible();
  await user.getByRole("button", { name: /^Спорные \d/ }).click();
  await expect(user.getByText(/Браузер ограничил память/)).toBeVisible();
  await user.getByRole("button", { name: "Рассчитать", exact: true }).click();
  await expect(user.getByLabel("Допуск излишка")).toHaveValue("3");
  await expect(user.getByLabel("Штраф")).toHaveValue("2.50");
  await expect(user.getByLabel("Разрешить дробление строки")).toBeChecked();
  await user.keyboard.press("Escape");
  await owner.reload();
  await owner.getByText("Склады в архиве · 1").click();
  await owner
    .getByRole("button", { name: "Восстановить склад Склад материалов" })
    .click();
  await form.getByRole("button", { name: "Восстановить склад" }).click();
  await expect(owner.getByText("Склады в архиве · 1")).toHaveCount(0);
  await owner
    .getByRole("button", { name: "Изменить склад Второй склад" })
    .click();
  await expect(form.getByLabel("Код склада")).toHaveAttribute("readonly", "");
  await form.getByLabel("Название").fill("Новое название склада");
  await form.getByRole("button", { name: "Сохранить" }).click();
  await expect(owner.getByText("Новое название склада · Сборка")).toBeVisible();
  await user.reload();
  await expect(user.locator(".meta").getByText("Второй склад")).toBeVisible();
  await owner.getByRole("button", { name: /^Команда \d/ }).click();
  await expect(owner.getByRole("button", { name: /team/ })).toContainText(
    "Активен",
  );
  await owner.getByRole("button", { name: /team/ }).click();
  await dialog
    .getByRole("button", { name: "Восстановить доступ по коду" })
    .click();
  await dialog.getByLabel("Номер обращения").fill("case-147");
  await dialog.getByLabel(/Я проверил личность/).check();
  await dialog
    .getByRole("button", { name: "Отозвать доступ и выдать код" })
    .click();
  const recovery = await dialog.getByTestId("invitation").textContent();
  if (!recovery) throw new Error("Нет кода восстановления");
  await dialog.getByRole("button", { name: "Готово" }).click();
  expect((await user.request.get("/v1/me")).status()).toBe(401);
  await user.reload();
  const access = await enroll(user, recovery);
  await user.getByRole("heading", { name: "Заявки на закупку" }).waitFor();
  await expect(user.getByText("Пробная закупка")).toBeVisible();
  await user.goto("/#/security");
  await expect(
    user.getByRole("heading", { name: "Мой профиль", exact: true }),
  ).toBeVisible();
  await capture(user, "security-mobile");
  await user.getByRole("button", { name: "Изменить пароль" }).click();
  const change = user.getByRole("dialog");
  await change
    .getByLabel("Новый пароль")
    .fill(randomBytes(23).toString("base64url"));
  await change.getByLabel("Повторите пароль").fill("wrong-password-check");
  await change.getByLabel("Текущий пароль").fill(access.pwd);
  await change.getByLabel("Код из текущей записи").fill("000000");
  await change.getByRole("button", { name: "Сохранить пароль" }).click();
  await expect(change.getByRole("alert")).toHaveText("Пароли не совпадают");
  await change.getByRole("button", { name: "Отмена" }).click();
  await user.getByRole("button", { name: "Сменить устройство" }).click();
  const fresh = await change.getByTestId("factor").textContent();
  if (!fresh || fresh === access.seed) throw new Error("Нет нового ключа");
  await change.getByLabel("Текущий пароль").fill(access.pwd);
  await expect
    .poll(() => activeCode(access.seed) !== access.otp, {
      timeout: 36000,
      intervals: [1000],
    })
    .toBeTruthy();
  await change
    .getByLabel("Код из текущей записи")
    .fill(activeCode(access.seed));
  await change.getByLabel("Код из новой записи").fill(activeCode(fresh));
  await change.getByRole("button", { name: "Подтвердить замену" }).click();
  await expect(user.getByText(/Второй фактор заменён/)).toBeVisible();
  expect((await user.request.get("/v1/me")).status()).toBe(200);
  expect(
    await user.evaluate(() => document.body.scrollWidth <= window.innerWidth),
  ).toBeTruthy();
  await owner.getByRole("button", { name: "Расход строк" }).click();
  await expect(
    owner.getByRole("heading", { name: "Последние импорты месяца" }),
  ).toBeVisible();
  await expect(owner.getByText("Подписка")).toHaveCount(0);
  await expect(owner.getByText("1 строка", { exact: true })).toHaveCount(2);
  await expect(owner.getByText("< 0,1 %")).toBeVisible();
  await expect(owner.getByText("По условиям договора")).toHaveCount(0);
  await capture(owner, "usage-no-contract");
  await owner.getByRole("button", { name: "Настройки", exact: true }).click();
  await expect(
    owner.getByText("Склад материалов · Производство"),
  ).toBeVisible();
  await owner.context().addCookies(await user.context().cookies());
  await owner.getByRole("button", { name: "Обновить", exact: true }).click();
  await expect(
    owner.getByRole("button", { name: "Войти", exact: true }),
  ).toBeVisible();
  await expect(
    owner.getByText("Сессия истекла. Войдите повторно."),
  ).toBeVisible();
  expect(failures).toEqual([]);
  await user.close();
  await owner.close();
});

test("Собственная категория от настройки до приёмки без 1С", async ({
  browser,
}) => {
  test.setTimeout(110000);
  const path = process.env.E2E_CATALOG_INVITE;
  if (!path) throw new Error("Запустите scripts.e2e");
  const buyer = await browser.newPage({
    viewport: { width: 1440, height: 1000 },
  });
  const lead = await browser.newPage({
    viewport: { width: 390, height: 844 },
    isMobile: true,
    hasTouch: true,
  });
  const failures: string[] = [];
  for (const page of [buyer, lead]) {
    page.on("pageerror", (error) => failures.push(error.message));
    page.on("request", (r) => {
      if (new URL(r.url()).origin !== process.env.E2E_URL)
        failures.push("Внешний запрос");
    });
  }
  await enroll(buyer, readFileSync(path, "utf8"), true, true);
  const dialog = buyer.getByRole("dialog");
  await buyer.getByRole("button", { name: /^Категории/ }).click();
  await buyer.getByRole("button", { name: "Добавить категорию" }).click();
  await dialog.getByLabel("Взять за основу").selectOption({ label: "Кабель" });
  await expect(dialog.getByLabel("Базовая единица")).toHaveValue("м");
  await dialog
    .getByLabel("Обязательные характеристики")
    .fill("Сечение, мм²\nМатериал\nИзоляция");
  await capture(buyer, "catalog-create");
  await dialog.getByRole("button", { name: "Создать категорию" }).click();
  await expect(
    buyer.getByRole("heading", { name: "Кабель", exact: true }),
  ).toBeVisible();
  await buyer.getByRole("button", { name: "В архив", exact: true }).click();
  await dialog.getByRole("button", { name: "Подтвердить" }).click();
  await expect(
    buyer.getByRole("button", { name: "Восстановить", exact: true }),
  ).toBeVisible();
  await capture(buyer, "catalog-list");
  await buyer.getByRole("button", { name: /^Команда \d/ }).click();
  await buyer.getByRole("button", { name: "Пригласить", exact: true }).click();
  await dialog.getByLabel("Логин").fill("finance");
  await dialog.getByRole("button", { name: "Только согласование" }).click();
  await expect(
    dialog.getByLabel("Закупщик", { exact: true }),
  ).not.toBeChecked();
  await expect(
    dialog.getByLabel("Руководитель", { exact: true }),
  ).toBeChecked();
  await dialog.getByLabel("Бухгалтер", { exact: true }).check();
  await dialog.getByRole("button", { name: "Создать приглашение" }).click();
  await expect(dialog.getByLabel("Лимит согласования")).toBeFocused();
  await dialog.getByLabel("Лимит согласования").fill("10000");
  await expect(
    dialog.getByLabel("Категория для согласования").locator("option:checked"),
  ).toHaveText("Кабель");
  await dialog.getByRole("button", { name: "Создать приглашение" }).click();
  const token = await dialog.getByTestId("invitation").textContent();
  if (!token) throw new Error("Не выдано приглашение");
  await dialog.getByRole("button", { name: "Готово" }).click();
  await enroll(lead, token);
  await expect(
    lead.getByRole("heading", { name: "Заявки на закупку" }),
  ).toBeVisible();
  await buyer.getByRole("button", { name: "Обновить", exact: true }).click();
  await expect(buyer.getByText("Основные роли назначены")).toBeVisible();
  await buyer.getByRole("button", { name: /^Категории/ }).click();
  await buyer
    .getByRole("button", { name: "Восстановить", exact: true })
    .click();
  await dialog.getByRole("button", { name: "Подтвердить" }).click();
  await buyer.getByRole("button", { name: /^Команда \d/ }).click();
  const coverage = buyer.locator(".permission-details");
  await expect(coverage.getByText(/До 10\s?000 ₽/)).toBeVisible();
  await expect(coverage.getByText("Нет согласующего с лимитом")).toBeVisible();
  await capture(buyer, "role-coverage");
  await buyer.getByRole("button", { name: /^Категории/ }).click();
  await buyer.getByRole("button", { name: "В архив", exact: true }).click();
  await dialog.getByRole("button", { name: "Подтвердить" }).click();
  await expect(
    buyer.getByRole("button", { name: "Восстановить", exact: true }),
  ).toBeVisible();
  await buyer
    .getByRole("navigation")
    .getByRole("button", { name: "Заявки", exact: true })
    .click();
  await buyer.getByRole("button", { name: "Новая заявка" }).click();
  await expect(
    dialog.getByLabel("Категория товаров").locator("option"),
  ).toHaveText(["Кабель · м"]);
  const demand = buyer.waitForEvent("download");
  await dialog
    .getByRole("button", { name: "Скачать бланк потребности" })
    .click();
  expect(await (await demand).failure()).toBeNull();
  await dialog.getByLabel("Номер заявки").fill("W-01");
  await dialog
    .getByLabel("Название", { exact: true })
    .fill("Освещение мастерской");
  await dialog.getByLabel("Поставщики по приоритету").fill("Север");
  const upload = async (data: string) =>
    buyer.locator("input[type=file]").setInputFiles({
      name: "cable.csv",
      mimeType: "text/csv",
      buffer: Buffer.from(data),
    });
  const original =
    "Код;Наименование;Единица;Количество;Сечение, мм²;Материал;Изоляция\nC-2;Кабель силовой;м;100;2.5;Медь;ПВХ\n";
  await upload(original);
  await dialog.getByRole("button", { name: "Создать заявку" }).click();
  await buyer.getByRole("heading", { name: "Прайсы поставщиков" }).waitFor();
  const price = buyer.waitForEvent("download");
  await buyer.getByRole("button", { name: "Скачать бланк прайса" }).click();
  expect(await (await price).failure()).toBeNull();
  const offer =
    "Код заказчика;Артикул;Название;Единица;Фасовка;Цена;Остаток;Сечение, мм²;Материал;Изоляция\nC-2;CU-100;Кабель медный;м;100;2100;5;2.5;Медь;ПВХ\nC-2;AL-100;Кабель алюминиевый;м;100;900;7;2.5;Алюминий;ПВХ\n";
  await upload(offer);
  await expect(
    buyer.getByLabel("Назначение колонки 10", { exact: true }),
  ).toHaveValue("field_3");
  await buyer.getByLabel("Доставка за заказ").fill("0");
  await capture(buyer, "catalog-price");
  await buyer.getByRole("button", { name: "Начать импорт" }).click();
  await expect(buyer.getByText("Готово", { exact: true })).toBeVisible();
  await buyer.getByRole("button", { name: "Матрица цен", exact: true }).click();
  await expect(buyer.getByText("Нужно, м", { exact: true })).toBeVisible();
  await buyer.getByRole("button", { name: /AL-100/ }).click();
  await dialog.getByLabel("Обоснование решения").fill("Проверка");
  await expect(
    dialog.getByRole("button", { name: "Подтвердить", exact: true }),
  ).toBeDisabled();
  await expect(
    dialog.getByRole("button", { name: "Разрешить аналог" }),
  ).toBeDisabled();
  await expect(
    dialog.getByRole("cell", { name: "Алюминий", exact: true }),
  ).toBeVisible();
  await capture(buyer, "catalog-block");
  await buyer.keyboard.press("Escape");
  await buyer.getByRole("button", { name: /CU-100/ }).click();
  await dialog
    .getByLabel("Обоснование решения")
    .fill("Сверены сечение, материал и изоляция");
  await dialog
    .getByRole("button", { name: "Подтвердить", exact: true })
    .click();
  await expect(dialog).toHaveCount(0);
  await capture(buyer, "catalog-matrix");
  await buyer.getByRole("button", { name: "Рассчитать", exact: true }).click();
  await expect(dialog.getByLabel("Штраф, ₽ за м")).toBeVisible();
  await dialog.getByRole("button", { name: "Рассчитать", exact: true }).click();
  await expect(buyer.getByText("Расчёт завершён")).toBeVisible();
  await buyer
    .getByRole("button", { name: "Передать Минимум стоимости", exact: true })
    .click();
  await buyer
    .getByLabel("Почему выбран этот вариант")
    .fill("Проверена одна бухта длиной 100 м");
  await buyer.getByRole("button", { name: "Передать на согласование" }).click();
  await expect(
    buyer.getByText("Версия передана на согласование"),
  ).toBeVisible();
  await lead.goto("/#/approval/W-01");
  await lead.getByLabel("Комментарий к решению").fill("Согласовано по заявке");
  await capture(lead, "catalog-approval");
  await lead.getByRole("button", { name: "Утвердить", exact: true }).click();
  await expect(lead.getByText("Корзина утверждена")).toBeVisible();
  await expect(lead.getByRole("button", { name: "Передать в 1С" })).toHaveCount(
    0,
  );
  const file = lead.waitForEvent("download");
  await lead.getByRole("button", { name: "Скачать XLSX" }).click();
  expect(await (await file).failure()).toBeNull();
  await lead.getByRole("button", { name: "Оформить файлами" }).click();
  await lead.getByRole("button", { name: "Подтвердить передачу" }).click();
  await lead.getByLabel("Номер черновика у поставщика Север").fill("W-01-A");
  await lead.getByRole("button", { name: "Подтвердить номер" }).click();
  await lead.getByRole("button", { name: "Внести приёмку" }).click();
  await lead.getByLabel("Документ приёмки").fill("Приёмка 01");
  await lead
    .getByRole("button", { name: "Заполнить по плану на сегодня" })
    .click();
  await expect(lead.getByLabel("Принято, м")).toHaveValue("100");
  await lead.getByRole("button", { name: "Подтвердить приёмку" }).click();
  await expect(
    lead.getByRole("button", { name: "Исправить приёмку" }),
  ).toBeVisible();
  await capture(lead, "catalog-acceptance");
  await lead.goto("/#/analytics");
  await expect(lead.getByText("Реализованная экономия")).toBeVisible();
  await lead.getByRole("button", { name: "За период" }).click();
  const table = lead.getByRole("table", { name: "План и факт по месяцам" });
  await expect(table.getByRole("row")).toHaveCount(2);
  await expect(lead.locator(".toast")).toHaveCount(0);
  await expect(
    lead.getByText("Фактические расходы").locator(".."),
  ).toContainText(/2\s*100/);
  await lead.getByLabel("Показать пустые месяцы").check();
  await expect(table.getByRole("row")).toHaveCount(13);
  await capture(lead, "report-mobile");
  await lead.getByRole("button", { name: "Прошлый месяц" }).click();
  await expect(
    lead.getByText("В этот период нет закрытых заявок"),
  ).toBeVisible();
  await lead.getByRole("button", { name: "Этот месяц" }).click();
  await expect(table).toBeVisible();
  const start = lead.getByLabel("Начало периода");
  const end = lead.getByLabel("Конец периода");
  const today = await end.inputValue();
  await start.fill("1990-01-01");
  await expect(
    lead.getByRole("button", { name: "Скачать Excel" }),
  ).toBeDisabled();
  await lead.getByRole("button", { name: "Показать", exact: true }).click();
  await expect(lead.getByRole("alert")).toContainText("60 календарных месяцев");
  await start.fill(today);
  await lead.locator(".report-form button[type=submit]").click();
  await expect(lead.getByRole("alert")).toHaveCount(0);
  const book = lead.waitForEvent("download");
  await lead.getByRole("button", { name: "Скачать Excel" }).click();
  expect((await book).suggestedFilename()).toContain(today + "-" + today);
  expect(await (await book).failure()).toBeNull();
  await buyer.goto("/#/analytics");
  await buyer.getByRole("button", { name: "За период" }).click();
  await expect(
    buyer.getByRole("table", { name: "План и факт по месяцам" }),
  ).toBeVisible();
  await capture(buyer, "report-wide");
  await buyer.goto("/#/queue");
  await buyer.getByRole("button", { name: "Новая заявка" }).click();
  await dialog.getByLabel("Разбор закрытой закупки").check();
  await dialog.getByLabel("Номер заявки").fill("W-02");
  await dialog
    .getByLabel("Название", { exact: true })
    .fill("Контрольная закупка кабеля");
  await dialog.getByLabel("Поставщики по приоритету").fill("Север");
  await expect(dialog.getByLabel("Исходный срок поставки")).toHaveValue("");
  await dialog.getByLabel("Исходный срок поставки").fill("2022-10-31");
  await dialog.getByLabel("Дата сравнения цен").fill("2022-10-10");
  await upload(original);
  await dialog.getByRole("button", { name: "Начать разбор" }).click();
  await expect(buyer.getByText(/Разбор закрытой закупки на/)).toBeVisible();
  await expect(buyer.getByRole("button", { name: "Согласование" })).toHaveCount(
    0,
  );
  await upload(offer);
  await expect(buyer.getByLabel("Цена действует до")).toHaveValue("");
  await buyer.getByLabel("Цена действует до").fill("2022-10-10");
  await buyer.getByLabel("Прибытие на склад").fill("2022-10-30");
  await buyer.getByLabel("Доставка за заказ").fill("0");
  await buyer.getByRole("button", { name: "Начать импорт" }).click();
  await expect(buyer.getByText("Готово", { exact: true })).toBeVisible();
  await buyer.getByRole("button", { name: "Матрица цен", exact: true }).click();
  await buyer.getByRole("button", { name: /CU-100/ }).click();
  await dialog
    .getByLabel("Обоснование решения")
    .fill("Проверен архивный прайс");
  await dialog
    .getByRole("button", { name: "Подтвердить", exact: true })
    .click();
  await expect(dialog).toHaveCount(0);
  await buyer.getByRole("button", { name: "Рассчитать", exact: true }).click();
  await dialog.getByLabel("Цель расчёта").selectOption("current");
  await dialog.getByRole("button", { name: "Рассчитать", exact: true }).click();
  await expect(
    buyer.getByRole("button", { name: /Скачать разбор/ }),
  ).toBeVisible();
  await buyer.getByRole("button", { name: "Новый расчёт" }).click();
  await dialog.getByRole("button", { name: "Рассчитать", exact: true }).click();
  const report = buyer.getByRole("button", {
    name: "Скачать разбор · Минимум стоимости",
  });
  await expect(report).toBeEnabled();
  await expect(buyer.getByRole("button", { name: /Передать/ })).toHaveCount(0);
  const study = buyer.waitForEvent("download");
  await report.click();
  expect((await study).suggestedFilename()).toContain("Разбор-W-02");
  expect(await (await study).failure()).toBeNull();
  await buyer.goto("/#/approval/W-02");
  await expect(
    buyer.getByRole("heading", { name: "Сценарии разбора" }),
  ).toBeVisible();
  await expect(
    buyer.getByRole("button", { name: "Ссылка для согласования" }),
  ).toHaveCount(0);
  await expect(buyer.locator(".toast")).toHaveCount(0);
  await capture(buyer, "study");
  await buyer.getByRole("button", { name: /^Минимум стоимости/ }).click();
  const prepared = buyer.waitForEvent("download");
  await dialog.getByRole("button", { name: /Бланк замеров/ }).click();
  expect((await prepared).suggestedFilename()).toContain("Замеры-W-02");
  expect(await (await prepared).failure()).toBeNull();
  await buyer.keyboard.press("Escape");
  await lead.goto("/#/queue");
  await lead.getByRole("button", { name: /Разбор · / }).click();
  await expect(
    lead.getByRole("heading", { name: "Сценарии разбора" }),
  ).toBeVisible();
  await capture(lead, "study-mobile");
  for (const page of [buyer, lead]) {
    await page.goto("/#/analytics");
    await page.getByRole("button", { name: "Пилот", exact: true }).click();
    const blank = page.waitForEvent("download");
    await page
      .getByRole("button", { name: "Бланк замеров", exact: true })
      .click();
    expect(await (await blank).failure()).toBeNull();
    await capture(page, page === buyer ? "pilot-wide" : "pilot-mobile");
    const input = page.getByLabel("Файл замеров");
    const submit = page.getByRole("button", { name: "Сравнить", exact: true });
    await expect(submit).toBeDisabled();
    const example = readFileSync("../examples/pilot.csv", "utf8");
    const select = (data: string) =>
      input.setInputFiles({
        name: "pilot.csv",
        mimeType: "text/csv",
        buffer: Buffer.from(data),
      });
    await select(example.split("\n").slice(0, 2).join("\n"));
    await submit.click();
    await expect(page.getByRole("alert")).toContainText(
      "Отсутствует второй процесс",
    );
    await select(example);
    await submit.click();
    await expect(
      page.getByText("Учебный пример. Результат пилота не определён."),
    ).toBeVisible();
    await expect(page.getByText("30 %", { exact: true })).toBeVisible();
    await expect(
      page
        .getByRole("table", { name: "Сравнение двух способов работы" })
        .getByRole("row"),
    ).toHaveCount(7);
    const summary = page.waitForEvent("download");
    await page.getByRole("button", { name: "Скачать итоги" }).click();
    expect((await summary).suggestedFilename()).toBe("Пример-пилота.xlsx");
    expect(await (await summary).failure()).toBeNull();
    await capture(
      page,
      page === buyer ? "pilot-result" : "pilot-result-mobile",
    );
    await page.getByRole("button", { name: "Начать заново" }).click();
    await expect(submit).toBeDisabled();
    await expect(
      page.getByRole("table", { name: "Сравнение двух способов работы" }),
    ).toHaveCount(0);
    expect(
      await page.evaluate(() => document.body.scrollWidth <= window.innerWidth),
    ).toBeTruthy();
    await page.close();
  }
  expect(failures).toEqual([]);
});
