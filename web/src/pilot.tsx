import { useState } from "react";
import {
  ArrowRight,
  Clock3,
  Download,
  FileSpreadsheet,
  RotateCcw,
  UploadCloud,
} from "lucide-react";
import { api, qty, saveWorkbook } from "./api";

type Workload = {
  active_seconds: number;
  orders: number;
  wrong: number;
  missed: number;
  differences: number;
  orders_wrong_percent: number;
};

type Result = {
  source: "synthetic" | "closed";
  pairs: number;
  manual: Workload;
  cabinet: Workload;
  saved_seconds: number;
  reduction_percent: number;
  pilot_target: boolean | null;
};

const path = "/analytics/pilot";
const metrics: [keyof Workload, string][] = [
  ["active_seconds", "Активное время, с"],
  ["orders", "Подготовлено заказов"],
  ["wrong", "Из них ошибочных"],
  ["orders_wrong_percent", "Ошибочные заказы, %"],
  ["missed", "Пропущено предложений"],
  ["differences", "Выявлено расхождений"],
];
const percent = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 4 });
function duration(value: number) {
  const hour = Math.floor(value / 3600);
  const min = Math.floor(value / 60) % 60;
  const sec = value % 60;
  return [
    hour ? qty(hour) + " ч" : "",
    min ? min + " мин" : "",
    sec || !value ? sec + " с" : "",
  ]
    .filter(Boolean)
    .join(" ");
}

function Results({ result }: { result: Result }) {
  const {
    manual,
    cabinet,
    saved_seconds: saved,
    pilot_target: target,
  } = result;
  const largest = Math.max(manual.active_seconds, cabinet.active_seconds);
  const delta = cabinet.wrong - manual.wrong;
  return (
    <>
      <div
        role="status"
        className={
          target === null
            ? "notice historical-notice"
            : target
              ? "notice"
              : "warning"
        }
      >
        <div>
          <b>
            {target === null
              ? "Учебный пример. Результат пилота не определён."
              : target
                ? "Численный критерий выполнен"
                : "Численный критерий не выполнен"}
          </b>
          <div>
            Сопоставимых закупок · {qty(result.pairs)}.{" "}
            {target !== null && "Происхождение данных указал участник."}
          </div>
        </div>
      </div>
      <div className="pilot-overview">
        <section className="card panel">
          <h3>
            <Clock3 />
            Активное время закупщика
          </h3>
          {(
            [
              ["Вручную", manual],
              ["В кабинете", cabinet],
            ] as const
          ).map(([title, t]) => (
            <div className="pilot-bar" key={title}>
              <div className="between wrap">
                <span>{title}</span>
                <b>{duration(t.active_seconds)}</b>
              </div>
              <div>
                <i
                  style={{ width: (100 * t.active_seconds) / largest + "%" }}
                />
              </div>
            </div>
          ))}
        </section>
        <section
          className={"card panel pilot-delta" + (saved < 0 ? " adverse" : "")}
        >
          <p>
            {saved < 0
              ? "Время выросло на"
              : saved > 0
                ? "Сокращение времени"
                : "Время не изменилось"}
          </p>
          <strong>
            {percent.format(Math.abs(result.reduction_percent))} %
          </strong>
          <p>
            {duration(Math.abs(saved))}
            {saved > 0
              ? " сэкономлено"
              : saved < 0
                ? " дополнительно"
                : " разницы"}
          </p>
        </section>
        <section
          className={"card panel pilot-delta" + (delta > 0 ? " adverse" : "")}
        >
          <p>Ошибочные заказы</p>
          <strong>
            {qty(manual.wrong)} <ArrowRight /> {qty(cabinet.wrong)}
          </strong>
          <p>
            {delta === 0
              ? "Количество не изменилось"
              : (delta > 0 ? "Больше на " : "Меньше на ") +
                qty(Math.abs(delta))}
          </p>
        </section>
      </div>
      <section className="card pilot-table">
        <table aria-label="Сравнение двух способов работы">
          <thead>
            <tr>
              <th>Показатель</th>
              <th>Вручную</th>
              <th>В кабинете</th>
            </tr>
          </thead>
          <tbody>
            {metrics.map(([field, label]) => (
              <tr key={field}>
                <td>{label}</td>
                {[manual, cabinet].map((t, index) => (
                  <td key={index}>
                    {field === "orders_wrong_percent"
                      ? percent.format(t[field])
                      : qty(t[field])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <p className="muted">
        Цель — сократить сумму активного времени не менее чем на 30% без роста
        числа ошибочных заказов. Порог проверяется до округления. Исходные
        данные и расхождения должен проверить эксперт.
      </p>
    </>
  );
}

function upload(file: File) {
  const data = new FormData();
  data.set(
    "file",
    file,
    "measurements." + file.name.split(".").pop()?.toLowerCase(),
  );
  return data;
}

export function Pilot() {
  const [selected, select] = useState<File>();
  const [report, set] = useState<Result>();
  const [error, fail] = useState("");
  const [busy, working] = useState(false);
  async function run(task: () => Promise<void>) {
    fail("");
    working(true);
    try {
      await task();
    } catch (e) {
      fail((e as Error).message);
    } finally {
      working(false);
    }
  }
  function change(file?: File) {
    fail("");
    set(undefined);
    select(undefined);
    if (!file) return;
    if (
      !/\.(xlsx|csv)$/i.test(file.name) ||
      !file.size ||
      file.size > 1024 * 1024
    )
      return fail("Нужен непустой файл CSV или XLSX размером до 1 МиБ.");
    select(file);
  }
  return (
    <section className="pilot stack">
      <div className="between wrap">
        <div>
          <h2>Пилот по закрытым закупкам</h2>
          <p className="muted">
            Сравните время, ошибки и пропущенные предложения вручную и в
            кабинете
          </p>
        </div>
        {report && selected ? (
          <div className="actions wrap">
            <button disabled={busy} onClick={() => change()}>
              <RotateCcw />
              Начать заново
            </button>
            <button
              className="primary"
              disabled={busy}
              onClick={() =>
                run(() =>
                  saveWorkbook(
                    path + ".xlsx",
                    report.source === "synthetic"
                      ? "Пример-пилота"
                      : "Итоги-пилота",
                    upload(selected),
                  ),
                )
              }
            >
              <Download />
              Скачать итоги
            </button>
          </div>
        ) : (
          <button
            disabled={busy}
            onClick={() =>
              run(() => saveWorkbook(path + ".xlsx", "Бланк-замеров"))
            }
          >
            <FileSpreadsheet />
            Бланк замеров
          </button>
        )}
      </div>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {report ? (
        <Results result={report} />
      ) : (
        <div className="pilot-input">
          <article className="card panel stack">
            <h3>Как собрать данные</h3>
            <ol>
              <li>
                <b>Выберите завершённую закупку</b>Сверьте исходную потребность,
                прайсы и условия на одну дату. В карточке сценария разбора
                доступен бланк с идентификатором набора.
              </li>
              <li>
                <b>Проведите две независимые проверки</b>Подготовьте заказы
                вручную и в кабинете. Запишите активное время в секундах.
                Сопоставьте каждый результат с эталоном.
              </li>
              <li>
                <b>Заполните лист «Замеры»</b>Две строки на случай, до 1 000
                пар. Укажите число ошибок, пропусков и расхождений. Для примеров
                выберите источник «Учебные».
              </li>
            </ol>
          </article>
          <form
            className="card panel stack"
            onSubmit={(event) => {
              event.preventDefault();
              if (!selected) return;
              run(async () => {
                const snapshot = new File(
                  [await selected.arrayBuffer()],
                  selected.name,
                );
                const data = await api<Result>(path, "POST", upload(snapshot));
                select(snapshot);
                set(data);
              });
            }}
          >
            <h3>Сравнить процессы</h3>
            <label
              className="drop"
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                if (!busy) change(e.dataTransfer.files[0]);
              }}
            >
              <UploadCloud />
              <b>{selected ? selected.name : "Выберите файл замеров"}</b>
              <span>
                {selected ? "Выбрать другой файл" : "Excel или CSV · до 1 МиБ"}
              </span>
              <input
                aria-label="Файл замеров"
                type="file"
                accept=".xlsx,.csv"
                disabled={busy}
                onChange={(e) => {
                  change(e.target.files?.[0]);
                  e.target.value = "";
                }}
              />
            </label>
            <button
              type="submit"
              className="primary"
              disabled={!selected || busy}
            >
              {busy ? "Подготовка…" : "Сравнить"}
              <ArrowRight />
            </button>
            <p className="muted">
              Загружайте только обезличенные замеры без прайсов и фамилий. Файл
              не попадает в хранилище компании. Чтобы сохранить результат,
              скачайте итоги до ухода со страницы.
            </p>
          </form>
        </div>
      )}
    </section>
  );
}
