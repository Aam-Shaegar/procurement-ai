import assert from "node:assert/strict";
import { readFileSync, writeFileSync } from "node:fs";

const read = (file) => readFileSync(file, "utf8");
const manifest = JSON.parse(read("package.json"));
const lock = JSON.parse(read("package-lock.json"));
const file = "dist/third-party.json";
const font = "@fontsource-variable/inter";
const directory = "node_modules/" + font;
const meta = JSON.parse(read(directory + "/package.json"));
const qrLicense = read("QR-LICENSE.txt");

export function collect(modules) {
  const notices = modules
    .filter((item) => item.name !== font)
    .map((item) => ({ ...item }));
  notices.push({
    name: font,
    version: meta.version,
    identifier: meta.license,
    text: read(directory + "/LICENSE"),
  });
  const names = new Set(notices.map((item) => item.name));
  assert.equal(names.size, notices.length, "Повтор пакета");
  for (const name of [...Object.keys(manifest.dependencies), "scheduler"]) {
    assert(names.has(name), name);
  }
  for (const { name, version, identifier, text } of notices) {
    const path = "node_modules/" + name;
    const entry = lock.packages[path];
    assert(entry?.version && entry.license, name);
    assert.equal(version, entry.version, name);
    assert.equal(identifier, entry.license, name);
    assert(text?.trim(), name);
    assert.equal(text.trim(), read(path + "/LICENSE").trim(), name);
  }
  const qr = notices.find((item) => item.name === "qrcode.react");
  assert(
    qr &&
      qrLicense.includes("Copyright (c) Project Nayuki.") &&
      qrLicense.includes("Permission is hereby granted"),
  );
  if ("bundled" in qr) assert.equal(qr.bundled, qrLicense);
  qr.bundled = qrLicense;
  return notices.sort((a, b) =>
    a.name < b.name ? -1 : a.name === b.name ? 0 : 1,
  );
}

if (import.meta.main) {
  const notices = collect(JSON.parse(read(file)));
  writeFileSync(file, JSON.stringify(notices, null, 2) + "\n");
}
