import { test, expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";

async function login(page: Page, name: string) {
  const key = process.env.E2E_USERS;
  if (!key) throw new Error("Запустите python -m scripts.e2e");
  await page.goto("/");
  await page.getByLabel("Организация").waitFor();
  const [org, login, password, otp] = execFileSync(
    ".venv/bin/python",
    ["-m", "scripts.code", name, "--file", key],
    { cwd: "..", encoding: "utf8" },
  )
    .trim()
    .split(" ");
  await page.getByLabel("Организация").fill(org);
  await page.getByLabel("Логин").fill(login);
  await page.getByLabel("Пароль").fill(password);
  await page.getByLabel("Код из приложения").fill(otp);
  await page.getByRole("button", { name: "Войти" }).click();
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
  await capture(buyer, "matrix");
  await buyer.getByRole("button", { name: /C-58/ }).click();
  await expect(buyer.getByText(/нужно 8.8, предложено 5.8/)).toBeVisible();
  await capture(buyer, "review");
  await buyer.keyboard.press("Escape");
  await buyer.getByRole("button", { name: "Сценарии", exact: true }).click();
  await buyer
    .getByRole("button", { name: "Передать Минимум стоимости", exact: true })
    .click();
  await buyer
    .getByLabel("Почему выбран этот вариант")
    .fill("Излишек 50 шт. в пределах 5%");
  await buyer.getByRole("button", { name: "Передать на согласование" }).click();
  await expect(
    buyer.getByText("На согласовании", { exact: true }).first(),
  ).toBeVisible();
  await login(lead, "lead");
  await lead.getByLabel("Комментарий к решению").fill("Согласовано");
  await capture(lead, "approval");
  expect(
    await lead
      .locator("body")
      .evaluate((node) => node.scrollWidth <= node.clientWidth),
  ).toBeTruthy();
  await buyer.getByRole("button", { name: "Матрица цен" }).click();
  await buyer.getByRole("button", { name: /Изменить количество/ }).click();
  await buyer.getByLabel("Количество, шт.").fill("1250");
  await buyer.getByRole("button", { name: "Сохранить количество" }).click();
  await expect(buyer.getByText("Количество сохранено")).toBeVisible();
  await lead.getByRole("button", { name: "Утвердить", exact: true }).click();
  await expect(lead.getByRole("alert")).toContainText("Заявка изменилась");
  await expect(lead.getByRole("alert")).toContainText(/1\s?200 → 1\s?250/);
  await capture(lead, "conflict");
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
  await lead.getByRole("button", { name: "Обновить заявку" }).click();
  await lead.getByLabel("Комментарий к решению").fill("Утверждаю новую версию");
  await lead.getByRole("button", { name: "Утвердить", exact: true }).click();
  await expect(lead.getByText("Корзина утверждена")).toBeVisible();
  const finance = await browser.newPage();
  await login(finance, "finance");
  const download = finance.waitForEvent("download");
  await finance.getByRole("button", { name: "Скачать XLSX" }).click();
  expect((await download).suggestedFilename()).toMatch(/\.xlsx$/);
  await finance.getByRole("button", { name: "Оформить файлами" }).click();
  await finance.getByRole("button", { name: "Подтвердить передачу" }).click();
  await finance.getByLabel("Номер черновика у поставщика Б").fill("Ф-17");
  await finance.getByRole("button", { name: "Подтвердить номер" }).click();
  await expect(finance.getByText("Черновик подтверждён")).toBeVisible();
  await capture(finance, "export");
  await finance.close();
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
  await buyer.getByRole("button", { name: "Матрица цен" }).click();
  await expect(buyer.getByText("Идентично")).toBeVisible();
  expect(failures).toEqual([]);
  await buyer.close();
  await lead.close();
});
