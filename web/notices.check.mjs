import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { collect } from "./notices.mjs";

const modules = [
  "scheduler",
  "react-dom",
  "react",
  "lucide-react",
  "qrcode.react",
].map((name) => {
  const read = (file) =>
    readFileSync("node_modules/" + name + "/" + file, "utf8");
  const { version, license } = JSON.parse(read("package.json"));
  return { name, version, identifier: license, text: read("LICENSE") };
});

test("Лицензии включают шрифт ровно один раз", () => {
  const result = collect(modules);
  assert.equal(result.length, 6);
  assert.match(
    result.find((item) => item.name === "qrcode.react").bundled,
    /Project Nayuki/,
  );
  assert.equal(result[0].identifier, "OFL-1.1");
  assert.deepEqual(collect(result), result);
});

test("Сборка отклоняет неполный или изменённый список", () => {
  const result = collect(modules);
  result.find((item) => item.name === "qrcode.react").bundled += "!";
  assert.throws(() => collect(result));
  assert(!("bundled" in modules.find((item) => item.name === "qrcode.react")));
  assert.throws(() => collect(modules.slice(1)), /scheduler/);
  assert.throws(() => collect([...modules, modules[0]]), /Повтор/);
  for (const field of ["text", "identifier", "version"]) {
    const changed = structuredClone(modules);
    changed[0][field] += "!";
    assert.throws(() => collect(changed), /scheduler/);
  }
});
