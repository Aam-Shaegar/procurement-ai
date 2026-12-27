import { useState } from "react";
import { ArrowLeft, ArrowRight, ClipboardList } from "lucide-react";
import { qty, type Supplier } from "./api";
import { Modal } from "./common";
import { columnNames, columns, previewSuppliers } from "./suppliers";

type Preview = ReturnType<typeof previewSuppliers>;

export function PasteSuppliers({
  existing,
  save,
  close,
}: {
  existing: Supplier[];
  save: (list: Supplier[]) => Promise<void>;
  close: () => void;
}) {
  const [text, enter] = useState("");
  const [review, show] = useState<Preview>();
  const [busy, working] = useState(false);
  const [message, fail] = useState("");
  const ready = review && !review.errors.length && !!review.rows.length;
  const cancel = () => {
    if (!busy) close();
  };
  async function submit() {
    if (!review || !ready || busy) return;
    working(true);
    fail("");
    try {
      await save([...existing, ...review.rows.map((r) => r.supplier)]);
      close();
    } catch (error) {
      fail((error as Error).message);
    } finally {
      working(false);
    }
  }
  return (
    <Modal title="Добавить из таблицы" close={cancel} wide>
      <div className="modalbody stack paste">
        {!ready && (
          <>
            <p>
              В Excel или другой таблице скопируйте столбец с названиями или
              шесть столбцов в порядке ниже. Вставьте сразу весь диапазон.
              Содержимое проверяется в этом браузере.
            </p>
            <div className="paste-columns">
              {columns.map((name, i) => (
                <span key={name}>
                  <b>{i + 1}</b>
                  {name}
                </span>
              ))}
            </div>
            <details>
              <summary>Как указать условия и скопировать заголовки</summary>
              <p>
                Валюта — RUB, USD, EUR или CNY. Ставка НДС — целый процент,
                затем «да» или «нет». Для бесплатной доставки укажите 0, для
                неизвестной оставьте ячейку пустой. Пустой минимум заказа
                означает отсутствие ограничения. Не объединяйте ячейки. Формулы
                замените их значениями.
              </p>
              <label>
                Строка заголовков для таблицы
                <input
                  readOnly
                  value={columnNames}
                  onFocus={(event) => event.currentTarget.select()}
                />
              </label>
            </details>
            <label>
              Строки поставщиков
              <textarea
                value={text}
                onChange={(e) => {
                  enter(e.target.value);
                  show(undefined);
                }}
                rows={6}
                placeholder={
                  "Скопируйте ячейки сюда. Один поставщик на строку."
                }
                spellCheck={false}
              />
              <small>
                Доступно мест · {qty(500 - existing.length)}. Уже сохранённые
                записи не изменятся.
              </small>
            </label>
            {review && !!review.errors.length && (
              <div className="error" role="alert">
                <b>Исправьте список и проверьте снова</b>
                <ul>
                  {review.errors.slice(0, 8).map((error, i) => (
                    <li key={i}>{error}</li>
                  ))}
                </ul>
                {review.errors.length > 8 && (
                  <span>Всего замечаний · {review.errors.length}</span>
                )}
              </div>
            )}
          </>
        )}
        {ready && (
          <>
            <div className="permission-status">
              <ClipboardList />
              <div>
                <h3>Проверьте условия перед добавлением</h3>
                <p>
                  Новых поставщиков · {review.rows.length}. Всего после
                  сохранения · {existing.length + review.rows.length}.
                </p>
              </div>
            </div>
            {review.simple && (
              <p className="notice">
                Для списка названий подставлены рубли, НДС 0% и минимум заказа
                0. Доставка неизвестна. Уточните условия до загрузки прайса.
              </p>
            )}
            <div
              className="scroll paste-preview"
              tabIndex={0}
              role="region"
              aria-label="Предпросмотр поставщиков"
            >
              <table>
                <thead>
                  <tr>
                    <th>Строка</th>
                    <th>Поставщик</th>
                    <th>Валюта</th>
                    <th>НДС</th>
                    <th>Доставка</th>
                    <th>Минимум</th>
                  </tr>
                </thead>
                <tbody>
                  {review.rows.map(({ line, supplier: s }) => (
                    <tr key={line}>
                      <td>{line}</td>
                      <td>{s.name}</td>
                      <td>{s.currency}</td>
                      <td>
                        {s.vat}% · {s.included ? "включён" : "сверх"}
                      </td>
                      <td>
                        {s.freight === null ? "Уточнить" : qty(s.freight)}
                      </td>
                      <td>{qty(s.order_min)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
        {message && (
          <p role="alert" className="error">
            {message}
          </p>
        )}
        <div className="actions end">
          {!ready ? (
            <>
              <button onClick={close}>Отмена</button>
              <button
                className="primary"
                onClick={() => show(previewSuppliers(text, existing))}
                disabled={!text.trim()}
              >
                Проверить список
                <ArrowRight />
              </button>
            </>
          ) : (
            <>
              <button
                disabled={busy}
                onClick={() => {
                  fail("");
                  show(undefined);
                }}
              >
                <ArrowLeft />
                Исправить список
              </button>
              <button disabled={busy} className="primary" onClick={submit}>
                {busy ? "Сохраняем…" : "Добавить в справочник"}
              </button>
            </>
          )}
        </div>
      </div>
    </Modal>
  );
}
