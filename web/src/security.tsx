import { useState, type FormEvent } from "react";
import { Check, KeyRound, ShieldCheck, Smartphone } from "lucide-react";
import { api, categories, roleName, rub, type Profile } from "./api";
import { Modal } from "./common";
import { FactorCard, type Factor } from "./enrollment";

function PasswordInputs() {
  return (
    <>
      <label>
        Новый пароль
        <input
          type="password"
          autoComplete="new-password"
          name="password"
          required
          minLength={14}
          maxLength={256}
        />
        <small>От 14 до 256 знаков</small>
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
    </>
  );
}

function Otp({ fresh = false }: { fresh?: boolean }) {
  return (
    <label>
      {fresh ? "Код из новой записи" : "Код из текущей записи"}
      <input
        name={fresh ? "fresh" : "otp"}
        required
        autoComplete="off"
        inputMode="numeric"
        pattern="[0-9]{6}"
        maxLength={6}
        placeholder="6 цифр"
      />
    </label>
  );
}

export function Security({
  user,
  reload,
}: {
  user: Profile;
  reload: () => Promise<void>;
}) {
  const { actor } = user;
  const [action, edit] = useState<"password" | "phone">();
  const [factor, setup] = useState<Factor>();
  const [busy, working] = useState(false);
  const [error, fail] = useState("");
  const [status, notify] = useState("");
  const category =
    actor.category === "all"
      ? "Все категории"
      : categories(user.assortment).find((c) => c.code === actor.category)
          ?.name || "Без согласования";
  function close() {
    if (busy) return;
    setup(undefined);
    edit(undefined);
    fail("");
  }
  async function start(kind: "password" | "phone") {
    notify("");
    fail("");
    if (kind === "phone") {
      working(true);
      try {
        setup(await api<Factor>("/me/factor", "POST"));
      } catch (error) {
        fail((error as Error).message);
        return;
      } finally {
        working(false);
      }
    }
    edit(kind);
  }
  async function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    if (!factor && form.get("password") !== form.get("confirmation")) {
      fail("Пароли не совпадают");
      return;
    }
    fail("");
    working(true);
    try {
      await api("/me/security", "POST", {
        current: form.get("current"),
        otp: form.get("otp"),
        ...(factor
          ? { proof: factor.proof, new_otp: form.get("fresh") }
          : { password: form.get("password") }),
      });
      notify(
        factor
          ? "Второй фактор заменён. Теперь можно удалить прежнюю запись."
          : "Пароль изменён. Другие сеансы завершены.",
      );
      setup(undefined);
      edit(undefined);
      await reload();
    } catch (error) {
      fail((error as Error).message);
    } finally {
      working(false);
    }
  }
  return (
    <div className="personal stack">
      <h1>Мой профиль</h1>
      {status && (
        <p role="status" className="notice">
          {status}
        </p>
      )}
      {error && !action && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      <section className="card panel stack">
        <div className="between wrap">
          <h2>{actor.user}</h2>
          <span className="badge approved">
            <ShieldCheck /> Два фактора входа
          </span>
        </div>
        <dl className="personal-data">
          <div>
            <dt>Компания</dt>
            <dd>{user.name}</dd>
          </div>
          <div>
            <dt>Код для входа</dt>
            <dd>{actor.org}</dd>
          </div>
          <div>
            <dt>Права</dt>
            <dd>{actor.roles.map((r) => roleName[r]).join(" · ")}</dd>
          </div>
          {actor.roles.includes("manager") && (
            <div>
              <dt>Согласование</dt>
              <dd>
                {category} · до {rub(actor.limit)}
              </dd>
            </div>
          )}
        </dl>
      </section>
      <div className="company-grid">
        <section className="card panel stack">
          <h2>
            <KeyRound /> Пароль
          </h2>
          <p>
            Выберите уникальную фразу от 14 знаков. Код для подтверждения
            возьмите из своего приложения.
          </p>
          <button disabled={busy} onClick={() => start("password")}>
            Изменить пароль
          </button>
        </section>
        <section className="card panel stack">
          <h2>
            <Smartphone /> Второй фактор
          </h2>
          <p>
            Перенесите вход на новый телефон, пока у вас есть доступ к текущей
            записи в приложении.
          </p>
          <button disabled={busy} onClick={() => start("phone")}>
            Сменить устройство
          </button>
        </section>
      </div>
      <p className="muted">
        Если у вас больше нет доступа к телефону, обратитесь к владельцу
        компании. Единственному владельцу поможет администратор установки.
      </p>
      {action && (
        <Modal
          title={factor ? "Смена устройства" : "Изменение пароля"}
          close={close}
        >
          <form className="modalbody stack activation" onSubmit={save}>
            {factor ? (
              <>
                <p>
                  Сохраните прежнюю запись до завершения. Добавьте новую запись
                  в приложение и проверьте оба кода.
                </p>
                <FactorCard factor={factor} />
              </>
            ) : (
              <PasswordInputs />
            )}
            <label>
              Текущий пароль
              <input
                name="current"
                type="password"
                required
                maxLength={256}
                autoComplete="current-password"
              />
            </label>
            <div className={factor ? "formgrid" : "stack"}>
              <Otp />
              {factor && <Otp fresh />}
            </div>
            <p className="muted">
              Используйте код, с которым ещё не входили. После сохранения другие
              сеансы завершатся. Ранее выданные вами приглашения и ваш ключ
              обмена будут отозваны.
            </p>
            {error && (
              <p className="error" role="alert">
                {error}
              </p>
            )}
            <div className="actions wrap">
              <button type="submit" className="primary" disabled={busy}>
                <Check />
                {factor ? "Подтвердить замену" : "Сохранить пароль"}
              </button>
              <button type="button" disabled={busy} onClick={close}>
                Отмена
              </button>
            </div>
          </form>
        </Modal>
      )}
    </div>
  );
}
