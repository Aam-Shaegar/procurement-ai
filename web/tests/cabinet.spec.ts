import { test, expect, type Page } from "@playwright/test";
import { randomBytes } from "node:crypto";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";

async function login(page: Page, name: string, queue = true) {
  const key = process.env.E2E_USERS;
  if (!key) throw new Error("Запустите python -m scripts.e2e");
  await page.goto("/");
  await page.getByLabel("Организация").waitFor();
  const { org, login, password } = JSON.parse(readFileSync(key, "utf8"))[name];
  await page.getByLabel("Организация").fill(org);
  await page.getByLabel("Логин").fill(login);
  await page.getByLabel("Пароль").fill(password);
  const otp = execFileSync(
    ".venv/bin/python",
    ["-m", "scripts.code", name, "--file", key],
    { cwd: "..", encoding: "utf8" },
  )
    .trim()
    .split(" ")[3];
  await page.getByLabel("Код из приложения").fill(otp);
  await page.getByRole("button", { name: "Войти" }).click();
  if (!queue) return;
  await expect(
    page.getByRole("heading", { name: "Заявки на закупку" }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: /Крепёж для сборочного цеха/ })
    .click();
}
async function capture(page: Page, file: string) {
  if (process.env.E2E_SHOTS)
    await page.screenshot({
      path: process.env.E2E_SHOTS + "/" + file + ".png",
      fullPage: true,
    });
}
test("PR-07 · два независимых сеанса и новая ревизия", async ({ browser }) => {
  const buyer = await browser.newPage({
    viewport: { width: 1440, height: 1000 },
  });
  const lead = await browser.newPage({
    viewport: { width: 390, height: 844 },
    isMobile: true,
    hasTouch: true,
  });
  const failures: string[] = [];
  for (const page of [buyer, lead])
    page.on("pageerror", (error) => failures.push(error.message));
  await buyer.goto("/");
  await buyer.getByLabel("Организация").waitFor();
  await expect(buyer.getByRole("alert")).toHaveCount(0);
  await capture(buyer, "login");
  await login(buyer, "buyer");
  await expect(
    buyer.getByRole("heading", { name: "Матрица предложений" }),
  ).toBeVisible();
  await expect(buyer.getByText("C-58", { exact: false })).toBeVisible();
  await expect(buyer.getByText("800 ₽", { exact: true })).toBeVisible();
  await capture(buyer, "matrix");
  await buyer.getByRole("button", { name: /C-58/ }).click();
  await expect(buyer.getByText(/нужно 8.8, предложено 5.8/)).toBeVisible();
  const conflict = buyer.getByRole("dialog");
  await expect(
    conflict.getByRole("button", { name: /C-58/, pressed: true }),
  ).toBeVisible();
  await conflict.getByLabel("Обоснование решения").fill("Проверяю запрет");
  await expect(
    conflict.getByRole("button", { name: "Подтвердить", exact: true }),
  ).toBeDisabled();
  await expect(
    conflict.getByRole("button", { name: "Разрешить аналог" }),
  ).toBeDisabled();
  await capture(buyer, "review");
  await buyer.keyboard.press("Escape");
  const stopped = await buyer.request.post("/v1/scenarios", {
    headers: { "X-Procurement": "1" },
    data: {
      request_id: "17",
      revision: 4,
      key: "PR09",
      policy: { tolerance: 5, seconds: 1e-10 },
    },
  });
  expect(stopped.status()).toBe(202);
  const job = await stopped.json();
  await expect
    .poll(
      async () => (await (await buyer.request.get(job.report)).json()).state,
    )
    .toBe("done");
  await buyer.getByRole("button", { name: "Сценарии", exact: true }).click();
  await buyer.getByRole("button", { name: /^Допустимый вариант/ }).click();
  const stoppedDialog = buyer.getByRole("dialog");
  await expect(stoppedDialog).toContainText(
    /Нижняя граница 10\s?000 ₽ · Разрыв 800 ₽/,
  );
  await expect(stoppedDialog).toContainText(/10\s?800 ₽/);
  await expect(stoppedDialog).toContainText("Оптимальность не доказана");
  await capture(buyer, "timeout");
  await buyer.keyboard.press("Escape");
  await buyer
    .getByRole("button", { name: "Передать Допустимый вариант", exact: true })
    .click();
  await buyer
    .getByLabel("Почему выбран этот вариант")
    .fill("Поставщик А закрывает потребность без излишка. Разрыв 800 ₽.");
  await buyer.getByRole("button", { name: "Передать на согласование" }).click();
  await expect(
    buyer.getByText("На согласовании", { exact: true }).first(),
  ).toBeVisible();
  await login(lead, "lead");
  await lead.getByLabel("Комментарий к решению").fill("Согласовано");
  await expect(lead.getByText(/В · C-58 · Класс прочности/)).toBeVisible();
  await expect(
    lead.getByRole("cell", { name: "Позиция M8-40", exact: true }),
  ).toBeVisible();
  await capture(lead, "approval");
  expect(
    await lead
      .locator("body")
      .evaluate((node) => node.scrollWidth <= node.clientWidth),
  ).toBeTruthy();
  await buyer.getByRole("button", { name: "Матрица цен" }).click();
  await expect(
    buyer.getByRole("article").filter({ hasText: "Полная стоимость" }),
  ).toContainText(/10\s?800 ₽/);
  await buyer.getByRole("button", { name: /Изменить количество/ }).click();
  await buyer.getByLabel("Количество, шт.").fill("1250");
  await buyer.getByRole("button", { name: "Сохранить количество" }).click();
  await expect(buyer.getByText("Количество сохранено")).toBeVisible();
  const approval = lead.waitForResponse(
    (r) => r.url().endsWith("/v1/approvals") && r.request().method() === "POST",
  );
  await lead.getByRole("button", { name: "Утвердить", exact: true }).click();
  const stale = await approval;
  expect(stale.request().postDataJSON().revision).toBe(4);
  expect(stale.status()).toBe(409);
  expect((await stale.json()).current).toBe(5);
  await expect(lead.getByRole("alert")).toContainText("Заявка изменилась");
  await expect(lead.getByRole("alert")).toContainText(/1\s?200 → 1\s?250/);
  await capture(lead, "conflict");
  const finance = await browser.newPage();
  await login(finance, "finance", false);
  await expect(
    finance.getByRole("heading", { name: "Заявки на закупку" }),
  ).toBeVisible();
  for (const revision of [4, 5]) {
    const blocked = await finance.request.post("/v1/exports", {
      headers: { "X-Procurement": "1" },
      data: { request_id: "17", revision, scenario: "PR09", key: "blocked" },
    });
    expect(blocked.status()).toBe(409);
  }
  const pending = await finance.request.get("/v1/exports?request_id=17");
  expect(pending.status()).toBe(200);
  expect(await pending.json()).toEqual([]);
  await lead.getByRole("button", { name: "Обновить версию" }).click();
  await expect(
    lead.getByText("Для этой версии не выбран сценарий"),
  ).toBeVisible();
  await buyer.getByRole("button", { name: "Рассчитать", exact: true }).click();
  await buyer
    .getByRole("dialog")
    .getByRole("button", { name: "Рассчитать", exact: true })
    .click();
  await expect(buyer.getByText("Расчёт завершён")).toBeVisible();
  await buyer
    .getByRole("button", { name: "Передать Минимум стоимости", exact: true })
    .click();
  await buyer
    .getByLabel("Почему выбран этот вариант")
    .fill("Все 1250 штук нужны");
  await buyer.getByRole("button", { name: "Передать на согласование" }).click();
  await expect(
    buyer.getByText("Версия передана на согласование"),
  ).toBeVisible();
  const next = await lead.request.get("/v1/requests/17");
  expect((await next.json()).request).toMatchObject({
    number: 5,
    phase: "pending",
  });
  await lead.getByRole("button", { name: "Обновить заявку" }).click();
  await lead.getByLabel("Комментарий к решению").fill("Утверждаю новую версию");
  await lead.getByRole("button", { name: "Утвердить", exact: true }).click();
  await expect(lead.getByText("Корзина утверждена")).toBeVisible();
  await finance
    .getByRole("button", { name: /Крепёж для сборочного цеха/ })
    .click();
  const download = finance.waitForEvent("download");
  await finance.getByRole("button", { name: "Скачать XLSX" }).click();
  expect((await download).suggestedFilename()).toMatch(/\.xlsx$/);
  await finance.getByRole("button", { name: "Оформить файлами" }).click();
  let resumeRefresh!: () => void;
  const receiptTyped = new Promise<void>((resolve) => {
    resumeRefresh = resolve;
  });
  await finance.route(
    "**/v1/requests/17",
    async (route) => {
      await receiptTyped;
      await route.continue();
    },
    { times: 1 },
  );
  await finance.getByRole("button", { name: "Подтвердить передачу" }).click();
  const draftNumber = finance.getByLabel("Номер черновика у поставщика Б");
  await draftNumber.fill("Ф-17");
  const refreshed = finance.waitForResponse("**/v1/exports?request_id=17");
  resumeRefresh();
  await refreshed;
  await expect(draftNumber).toHaveValue("Ф-17");
  await finance.getByRole("button", { name: "Подтвердить номер" }).click();
  await expect(finance.getByText("Черновик подтверждён")).toBeVisible();
  await expect(finance.getByText("Б · № Ф-17", { exact: true })).toBeVisible();
  await expect(
    finance.getByText("Б · № Ф-17 · нет приёмки", { exact: true }),
  ).toBeVisible();
  await capture(finance, "export");
  await finance.getByRole("button", { name: "Внести приёмку" }).click();
  await finance.getByLabel("Документ приёмки").fill("Акт 001");
  await finance
    .getByRole("button", { name: "Заполнить по плану на сегодня" })
    .click();
  await finance.getByRole("button", { name: "Подтвердить приёмку" }).click();
  await expect(
    finance.getByRole("button", { name: "Исправить приёмку" }),
  ).toBeVisible();
  await expect(
    finance.getByText("Нет сопоставимого текущего варианта за дату расчёта"),
  ).toBeVisible();
  await capture(finance, "acceptance");
  await finance.getByRole("button", { name: "Тариф и расход" }).click();
  await expect(
    finance.getByRole("heading", { name: "Последние импорты месяца" }),
  ).toBeVisible();
  await capture(finance, "billing");
  await finance.getByRole("button", { name: /Уведомления/ }).click();
  await expect(
    finance.getByRole("dialog").getByText(/Корзина утверждена/),
  ).toBeVisible();
  await expect(
    finance.getByRole("dialog").getByText(/Передача завершена/),
  ).toBeVisible();
  await expect(
    finance.getByRole("dialog").getByText(/Приёмка сверена/),
  ).toBeVisible();
  const marked = finance.waitForResponse(
    (r) => r.url().includes("/v1/notices/") && r.request().method() === "POST",
  );
  await finance.getByRole("button", { name: "Прочитать все" }).click();
  expect((await marked).ok()).toBeTruthy();
  await expect(
    finance.getByRole("button", { name: "Прочитать все" }),
  ).toBeDisabled();
  await finance.keyboard.press("Escape");
  await buyer
    .getByRole("navigation")
    .getByRole("button", { name: "Заявки", exact: true })
    .click();
  await buyer.getByRole("button", { name: "Новая заявка" }).click();
  await buyer.getByLabel("Номер заявки").fill("18");
  await buyer
    .getByLabel("Название", { exact: true })
    .fill("Дополнительная партия");
  await buyer.getByLabel("Поставщики по приоритету").fill("А, Б");
  await buyer
    .locator("input[type=file]")
    .setInputFiles("../examples/demand.csv");
  await buyer.getByRole("button", { name: "Создать заявку" }).click();
  await buyer.getByRole("heading", { name: "Прайсы поставщиков" }).waitFor();
  await buyer.locator("input[type=file]").setInputFiles("../examples/a.csv");
  await buyer.getByLabel("Доставка за заказ").fill("1800");
  await capture(buyer, "import");
  await buyer.getByRole("button", { name: "Начать импорт" }).click();
  await expect(buyer.getByText("Готово", { exact: true })).toBeVisible();
  await buyer.getByRole("button", { name: "Колонки" }).click();
  await expect(buyer.getByLabel("Назначение колонки 4")).toHaveValue("price");
  await buyer.getByRole("button", { name: "Сменить файл" }).click();
  const supplier = buyer.getByRole("combobox", {
    name: "Поставщик",
    exact: true,
  });
  await supplier.selectOption("Б");
  await buyer.locator("input[type=file]").setInputFiles({
    name: "two-prices.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(
      "Прайс;;;;;\n".repeat(24) +
        "Артикул;Название;Фасовка;Цена;Остаток;Цена\nB-88;Болт M8x40 8.8;250;2000;10;2500\n",
    ),
  });
  await expect(buyer.getByLabel("Строка заголовков")).toHaveValue("25");
  await expect(buyer.getByText("B-88", { exact: true })).toBeVisible();
  const submit = buyer.getByRole("button", { name: "Начать импорт" });
  const price = buyer.getByLabel("Назначение колонки 4", { exact: true });
  const otherPrice = buyer.getByLabel("Назначение колонки 6", { exact: true });
  await expect(price).toHaveValue("");
  await expect(otherPrice).toHaveValue("");
  await expect(submit).toBeDisabled();
  await price.selectOption("price");
  await buyer.getByRole("combobox", { name: "Валюта" }).selectOption("CNY");
  await buyer.getByLabel("Доставка за заказ").fill("0");
  await buyer.getByLabel("Подтверждаю новую схему").check();
  await submit.click();
  await expect(buyer.getByText("Готово", { exact: true })).toHaveCount(2);
  await supplier.selectOption("А");
  await buyer
    .locator(".job")
    .filter({ hasText: "Поставщик Б" })
    .getByRole("button", { name: "Колонки" })
    .click();
  await expect(supplier).toHaveValue("Б");
  await expect(price).toHaveValue("price");
  await expect(otherPrice).toHaveValue("");
  await expect(buyer.getByLabel("Подтверждаю новую схему")).toHaveCount(0);
  await buyer.getByRole("button", { name: "Матрица цен" }).click();
  await expect(buyer.getByText("Идентично")).toHaveCount(2);
  await expect(buyer.getByText(/2\s?000 CNY/)).toBeVisible();
  await finance
    .getByRole("navigation")
    .getByRole("button", { name: "Заявки", exact: true })
    .click();
  await finance.getByRole("button", { name: /Дополнительная партия/ }).click();
  await finance.getByRole("button", { name: "Матрица цен" }).click();
  await expect(finance.getByText(/2\s?000 CNY/)).toBeVisible();
  await finance.close();
  const analyst = await browser.newPage();
  await login(analyst, "analyst", false);
  await expect(
    analyst.getByRole("heading", { name: "Исполнение заказов" }),
  ).toBeVisible();
  await expect(analyst.getByText(/10\s?000 ₽/)).toBeVisible();
  await expect(
    analyst.getByRole("button", { name: "Заявки", exact: true }),
  ).toHaveCount(0);
  await capture(analyst, "analytics");
  await analyst.close();
  const support = await browser.newPage();
  await login(support, "support", false);
  await expect(
    support.getByRole("heading", { name: "Состояние обмена" }),
  ).toBeVisible();
  await expect(support.getByText("Тариф и расход")).toHaveCount(0);
  await expect(support.locator("body")).not.toContainText("₽");
  await capture(support, "support");
  await support.close();
  const admin = await browser.newPage();
  await login(admin, "admin", false);
  await admin.getByRole("button", { name: "Настройки", exact: true }).click();
  await admin.getByRole("button", { name: /^Команда \d/ }).click();
  await admin.getByRole("button", { name: /bridge/ }).click();
  await admin.getByRole("button", { name: "Выпустить токен 1С" }).click();
  await admin.getByRole("button", { name: "Подтвердить замену" }).click();
  await expect(
    admin.getByRole("heading", { name: "Доступ коннектора" }),
  ).toBeVisible();
  await admin
    .getByRole("dialog")
    .getByRole("button", { name: "Закрыть", exact: true })
    .last()
    .click();
  await admin.getByRole("button", { name: /buyer/ }).click();
  await admin.getByRole("button", { name: "Сменить пароль и TOTP" }).click();
  await admin
    .getByLabel("Новый пароль от 14 знаков")
    .fill(randomBytes(24).toString("base64url"));
  await admin
    .getByRole("button", { name: "Подтвердить сброс доступа" })
    .click();
  await expect(
    admin.getByRole("heading", { name: "Подключение TOTP" }),
  ).toBeVisible();
  expect((await buyer.request.get("/v1/me")).status()).toBe(401);
  await admin.close();
  expect(failures).toEqual([]);
  await buyer.close();
  await lead.close();
});
