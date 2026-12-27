import { useState, type FormEvent } from "react";
import {
  ArrowLeft,
  ArrowRight,
  Check,
  Copy,
  ShieldCheck,
  UserPlus,
} from "lucide-react";
import { QRCodeSVG } from "qrcode.react";
import { api, roleName, when, type Role } from "./api";
import { Brand, Modal } from "./common";

export type Factor = { proof: string; uri: string; seed: string };
export function FactorCard({ factor }: { factor: Factor }) {
  return (
    <section className="factor">
      <QRCodeSVG
        value={factor.uri}
        size={186}
        marginSize={4}
        title="QR-код для приложения-аутентификатора"
      />
      <div className="stack">
        <h3>Подключите второй фактор</h3>
        <p>
          Сканируйте код в приложении для TOTP. На подтверждение есть 10 минут.
        </p>
        <details>
          <summary>Ввести ключ вручную</summary>
          <code data-testid="factor">{factor.seed}</code>
        </details>
      </div>
    </section>
  );
}

type Connection = Factor & {
  org: string;
  login: string;
  roles: Role[];
  expires: string;
  company: boolean;
  recovery?: boolean;
};
export type Invitation = { code: string; expires: string; recovery?: boolean };

export function OneTimeCode({
  invite,
  close,
}: {
  invite: Invitation;
  close: () => void;
}) {
  const [copy, setCopy] = useState("");
  async function copyCode() {
    try {
      await navigator.clipboard.writeText(invite.code);
      setCopy("Скопировано");
    } catch {
      setCopy("Выделите код и скопируйте вручную");
    }
  }
  return (
    <Modal
      title={invite.recovery ? "Код восстановления" : "Приглашение создано"}
      close={close}
    >
      <div className="modalbody stack">
        <p>
          Передайте сотруднику адрес кабинета и этот одноразовый код по
          защищённому каналу. После закрытия окна код больше не показывается.
        </p>
        <p>
          <b>{location.origin}</b> · На странице входа выберите «Ввести
          приглашение».
        </p>
        <code className="checksum" data-testid="invitation">
          {invite.code}
        </code>
        <span className="muted">Действует до {when(invite.expires)}</span>
        <div className="actions">
          <button className="primary" onClick={copyCode}>
            <Copy />
            Скопировать код
          </button>
          <button onClick={close}>Готово</button>
        </div>
        {copy && <small role="status">{copy}</small>}
      </div>
    </Modal>
  );
}

export function Enrollment({
  logged,
  back,
}: {
  logged: () => Promise<void>;
  back: () => void;
}) {
  const [connection, setConnection] = useState<Connection>();
  const [code, setCode] = useState("");
  const [company, setCompany] = useState<{
    name: string;
    division: string;
    warehouse: string;
    purchase: boolean;
  }>();
  const [busy, working] = useState(false);
  const [error, fail] = useState("");
  const first = connection?.company && !company;
  const total = connection?.company ? 3 : 2;
  const stage = connection ? (first ? 2 : total) : 1;
  async function next(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    working(true);
    fail("");
    try {
      if (!connection) {
        const value = String(data.get("code")).trim();
        const result = await api<Connection>("/enrollments/prepare", "POST", {
          code: value,
        });
        setCode(value);
        setConnection(result);
      } else if (first) {
        const values = {
          name: String(data.get("name")).trim(),
          warehouse: String(data.get("warehouse")).trim(),
          division: String(data.get("division")).trim(),
          purchase: data.has("purchase"),
        };
        if (!values.name || !values.warehouse || !values.division)
          throw new Error("Заполните все поля компании");
        setCompany(values);
      } else {
        if (data.get("password") !== data.get("confirmation"))
          throw new Error("Пароли не совпадают");
        await api("/enrollments/complete", "POST", {
          code,
          proof: connection.proof,
          company,
          password: data.get("password"),
          otp: data.get("otp"),
        });
        location.hash = connection.company ? "/settings" : "";
        await logged();
      }
    } catch (e) {
      fail((e as Error).message);
    } finally {
      working(false);
    }
  }
  return (
    <form key={stage} className="stack activation" onSubmit={next}>
      <div className="mobilebrand">
        <Brand />
      </div>
      <div className="between">
        <button type="button" className="ghost" disabled={busy} onClick={back}>
          <ArrowLeft />
          Ко входу
        </button>
        {connection && (
          <span className="muted">
            Шаг {stage} из {total}
          </span>
        )}
      </div>
      {!connection ? (
        <>
          <div>
            <div className="welcome-icon">
              <UserPlus />
            </div>
            <h1>Подключение к кабинету</h1>
            <p className="muted">
              Для первого входа владельца нужен код установки. Сотрудникам код
              выдаёт владелец компании.
            </p>
          </div>
          <label>
            Код приглашения
            <input
              type="password"
              autoComplete="off"
              name="code"
              required
              maxLength={108}
              placeholder="Вставьте полученный код"
            />
          </label>
        </>
      ) : (
        <>
          <div>
            <h1>{first ? "Ваша компания" : "Защита аккаунта"}</h1>
            <p className="muted wrap">
              Организация <b>{connection.org}</b> · Логин{" "}
              <b>{connection.login}</b>
            </p>
            {!connection.company && (
              <p className="muted">
                {connection.roles.map((r) => roleName[r]).join(" · ")}
              </p>
            )}
          </div>
          {first ? (
            <>
              <label>
                Название компании
                <input
                  autoComplete="organization"
                  name="name"
                  required
                  maxLength={96}
                  placeholder="Как в кабинете и выгрузках"
                />
              </label>
              <label>
                Первый склад
                <input
                  name="warehouse"
                  required
                  maxLength={96}
                  placeholder="Например, Центральный"
                />
              </label>
              <label>
                Подразделение
                <input
                  name="division"
                  required
                  maxLength={96}
                  placeholder="Например, Снабжение"
                />
              </label>
              <label className="check">
                <input type="checkbox" name="purchase" />Я также буду создавать
                заявки, загружать прайсы и проверять соответствия
              </label>
              <p className="muted">
                Дальше вы сможете добавить склады и назначить команду.
                Согласование по умолчанию выполняет другой сотрудник.
              </p>
            </>
          ) : (
            <>
              {connection.recovery && (
                <p className="notice">
                  Восстановление для {connection.login}. После подтверждения
                  действовать будут только новый пароль и новый ключ.
                </p>
              )}
              <FactorCard factor={connection} />
              <label>
                Новый пароль
                <input
                  type="password"
                  autoComplete="new-password"
                  name="password"
                  required
                  minLength={14}
                  maxLength={256}
                  placeholder="От 14 символов"
                />
              </label>
              <label>
                Повторите пароль
                <input
                  type="password"
                  autoComplete="new-password"
                  name="confirmation"
                  required
                  minLength={14}
                  maxLength={256}
                />
              </label>
              <label>
                Код из приложения
                <input
                  autoComplete="one-time-code"
                  name="otp"
                  required
                  inputMode="numeric"
                  pattern="[0-9]{6}"
                  maxLength={6}
                  placeholder="6 цифр"
                />
              </label>
            </>
          )}
        </>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <button className="primary" disabled={busy}>
        {busy ? (
          "Проверяем…"
        ) : !connection || first ? (
          <>
            Продолжить
            <ArrowRight />
          </>
        ) : (
          <>
            <Check />
            Активировать и войти
          </>
        )}
      </button>
      <small>
        <ShieldCheck /> Никому не передавайте пароль и ключ второго фактора
      </small>
    </form>
  );
}
