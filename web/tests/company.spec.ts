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
  await owner.reload();
  await expect(owner.getByRole("button", { name: /team/ })).toContainText(
    "Активен",
  );
  expect(failures).toEqual([]);
  await user.close();
  await owner.close();
});
