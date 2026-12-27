import { useState } from "react";
import { Download } from "lucide-react";
import { request, type Head } from "./api";

export function TemplateDownload({
  category,
  demand = false,
  source,
  label,
}: {
  category: string;
  demand?: boolean;
  source?: Head;
  label?: string;
}) {
  const [busy, working] = useState(false);
  const [error, fail] = useState("");
  const download = async () => {
    working(true);
    fail("");
    try {
      const query = new URLSearchParams({
        category,
        demand: String(demand),
        ...(source
          ? { request_id: source.id, revision: String(source.number) }
          : {}),
      });
      const response = await request("/templates.xlsx?" + query);
      if (!response.ok)
        throw new Error((await response.json()).message || "Бланк недоступен");
      const anchor = document.createElement("a");
      anchor.href = URL.createObjectURL(await response.blob());
      anchor.download =
        (demand ? "Потребность" : "Прайс") +
        "-" +
        (source?.id ?? category) +
        ".xlsx";
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(anchor.href), 1000);
    } catch (e) {
      fail((e as Error).message);
    } finally {
      working(false);
    }
  };
  return (
    <>
      <button
        type="button"
        className="template-link"
        disabled={busy}
        onClick={download}
      >
        <Download />
        {busy
          ? "Готовим файл…"
          : label || (demand ? "Бланк потребности" : "Бланк прайса")}
      </button>
      {error && (
        <span className="error" role="alert">
          {error}
        </span>
      )}
    </>
  );
}
