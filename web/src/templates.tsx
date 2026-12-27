import { useState } from "react";
import { Download } from "lucide-react";
import { saveWorkbook, type Head } from "./api";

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
      await saveWorkbook(
        "/templates.xlsx?" + query,
        (demand ? "Потребность" : "Прайс") + "-" + (source?.id ?? category),
      );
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
