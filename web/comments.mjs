import fs from "node:fs";
import { parse } from "@babel/parser";
for (const path of fs
  .readdirSync(".", { recursive: true })
  .filter(
    (p) =>
      !p.includes("node_modules") &&
      !p.startsWith("dist/") &&
      /\.(tsx?|mjs)$/.test(p),
  )) {
  const file = parse(fs.readFileSync(path, "utf8"), {
    sourceType: "module",
    plugins: ["typescript", "jsx"],
  });
  if (file.comments?.length) throw new Error(path + " содержит комментарии");
}
