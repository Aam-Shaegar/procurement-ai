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
async function enroll(page: Page, code: string, company = false) {
  await page.goto("/");
  await page.getByRole("button", { name: "Ввести приглашение" }).click();
  await page.getByLabel("Код приглашения").fill(code);
  await page.getByRole("button", { name: "Продолжить" }).click();
  if (company) {
    await page.getByLabel("Название компании").fill("Тестовая мастерская");
    await page.getByLabel("Первый склад").fill("Склад материалов");
    await page.getByLabel("Подразделение").fill("Производство");
    await capture(page, "company-setup");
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
  const otp = execFileSync(
    ".venv/bin/python",
    [
      "-c",
      "import sys;from scripts.code import active_code;print(active_code(sys.stdin.read()))",
    ],
    { cwd: "..", input: seed, encoding: "utf8" },
  ).trim();
  await page.getByLabel("Код из приложения").fill(otp);
  await page.getByRole("button", { name: "Активировать и войти" }).click();
}

test("Самостоятельное подключение новой компании и сотрудника", async ({
  browser,
}) => {
  const path = process.env.E2E_INVITE;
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
  await form.getByRole("button", { name: "Добавить склад" }).click();
  await expect(owner.getByText("Второй склад · Сборка")).toBeVisible();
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
  await dialog.getByLabel("Эксперт").check();
  await dialog.getByLabel("Оператор").check();
  await expect(dialog.locator('input[type="password"]')).toHaveCount(0);
  await dialog.getByRole("button", { name: "Создать приглашение" }).click();
  const code = await dialog.getByTestId("invitation").textContent();
  if (!code) throw new Error("Приглашение не создано");
  await dialog.getByRole("button", { name: "Готово" }).click();
  await enroll(user, code);
  await expect(
    user.getByRole("heading", { name: "Заявки на закупку" }),
  ).toBeVisible();
  await expect(user.getByText("Крепёж для сборочного цеха")).toHaveCount(0);
  await expect(user.getByRole("button", { name: "Настройки" })).toHaveCount(0);
  expect(
    await user.evaluate(() => document.body.scrollWidth <= window.innerWidth),
  ).toBeTruthy();
  await capture(user, "company-empty");
  await user.getByRole("button", { name: "Новая заявка" }).click();
  await user.getByLabel("Номер заявки").fill("SR-1");
  await user.getByLabel("Название", { exact: true }).fill("Пробная закупка");
  await user.getByLabel("Склад", { exact: true }).selectOption("extra");
  await expect(user.getByLabel("Другой поставщик")).toHaveCount(0);
  await user.getByLabel("Добавить из справочника").selectOption(vendor);
  await user
    .locator("input[type=file]")
    .setInputFiles("../examples/demand.csv");
  await user.getByRole("button", { name: "Создать заявку" }).click();
  await user.getByRole("heading", { name: "Прайсы поставщиков" }).waitFor();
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
  await user.goto("/#/matrix/SR-1");
  await user.getByRole("button", { name: "Рассчитать", exact: true }).click();
  await expect(user.getByLabel("Допуск излишка")).toHaveValue("3");
  await expect(user.getByLabel("Штраф")).toHaveValue("2.50");
  await expect(user.getByLabel("Разрешить дробление строки")).toBeChecked();
  await user.keyboard.press("Escape");
  await owner.reload();
  await owner.getByRole("button", { name: /^Команда \d/ }).click();
  await expect(owner.getByRole("button", { name: /team/ })).toContainText(
    "Активен",
  );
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
