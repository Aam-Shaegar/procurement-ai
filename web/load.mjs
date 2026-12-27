import { chromium } from "@playwright/test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const { port, name, session, first } = JSON.parse(readFileSync(0, "utf8"));
assert(Number.isInteger(port) && port > 0 && port <= 65535);
const url = "http://127.0.0.1:" + port;
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM_PATH,
});
try {
  const page = await browser.newPage({
    locale: "ru-RU",
    viewport: { width: 1440, height: 900 },
  });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.name));
  await page.context().addCookies([
    {
      name,
      value: session,
      url,
      sameSite: "Strict",
      httpOnly: true,
    },
  ]);
  const start = performance.now();
  await page.goto(url + "/#/matrix/17");
  const matrix = page.locator("table.matrix");
  await matrix.getByText(first, { exact: true }).waitFor({ state: "visible" });
  await page.evaluate(
    () =>
      new Promise((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(resolve)),
      ),
  );
  assert.equal(await matrix.locator("tbody tr").count(), 50);
  assert.equal(await matrix.locator("thead th").count(), 17);
  assert.equal(await matrix.locator(".offerbox").count(), 750);
  assert.match(
    await page.locator(".pager").first().innerText(),
    /1–50 из 5\s?000/,
  );
  assert.deepEqual(errors, []);
  console.log(
    JSON.stringify({
      version: browser.version(),
      shown: 50,
      ms: Math.ceil(performance.now() - start),
    }),
  );
} finally {
  await browser.close();
}
