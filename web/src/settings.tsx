import { useEffect, useState } from "react";
import { Plus, RefreshCw, ShieldCheck } from "lucide-react";
import {
  api,
  jobs,
  roleName,
  when,
  type Job,
  type Role,
  type Warehouse,
} from "./api";
import { Empty, Loading, Modal } from "./common";
import { Diagnostics, type Health } from "./operations";
import { OneTimeCode, type Invitation } from "./enrollment";

type Member = {
  login: string;
  roles: Role[];
  max_amount: string;
  enabled: boolean;
  category: string;
};
type Settings = {
  organization: { name: string; separate: boolean; quota: number };
  members: Member[];
  invitations: (Member & { expires: string; issuer: string })[];
  warehouses: Warehouse[];
};
export function Admin() {
  const [data, setData] = useState<Settings>();
  const [error, setError] = useState("");
  const [seed, saveSeed] = useState("");
  const [token, saveToken] = useState("");
  const [invitation, created] = useState<Invitation>();
  const [inviting, offer] = useState(false);
  const [rotate, confirmRotation] = useState(false);
  const [reset, showReset] = useState(false);
  const issue = async (login: string) => {
    working(true);
    try {
      const result = await api<{ token: string }>(
        "/settings/connectors/" + encodeURIComponent(login),
        "POST",
      );
      saveToken(result.token);
      edit(undefined);
      setError("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      working(false);
      confirmRotation(false);
    }
  };
  const [user, edit] = useState<Member>();
  const [busy, working] = useState(false);
  const load = () =>
    api<Settings>("/settings")
      .then(setData)
      .catch((e) => setError(e.message));
  const invite = async (body: unknown) => {
    working(true);
    setError("");
    try {
      created(await api<Invitation>("/settings/invitations", "POST", body));
      edit(undefined);
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      working(false);
    }
  };
  const withdraw = async (login: string) => {
    if (!confirm("Отозвать приглашение для " + login + "?")) return;
    working(true);
    setError("");
    try {
      await api("/settings/invitations/" + encodeURIComponent(login), "DELETE");
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      working(false);
    }
  };
  useEffect(() => {
    load();
  }, []);
  const save = async (path: string, body: unknown, invite = false) => {
    setError("");
    working(true);
    try {
      const result = await api<{ totp_seed: string }>(
        path,
        invite ? "POST" : "PUT",
        body,
      );
      if (invite) saveSeed(result.totp_seed);
      edit(undefined);
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      working(false);
    }
  };
  return (
    <>
      <h1>Настройки</h1>
      {error && !user && <p className="error">{error}</p>}
      {data ? (
        <>
          <section className="card panel stack">
            <div className="between">
              <h2>Пользователи</h2>
              <button
                className="primary"
                onClick={() => {
                  setError("");
                  offer(true);
                  showReset(false);
                  edit({
                    login: "",
                    roles: ["buyer"],
                    max_amount: "0",
                    category: "fasteners",
                    enabled: true,
                  });
                }}
              >
                <Plus />
                Пригласить
              </button>
            </div>
            <p className="muted">
              Сотрудник задаёт свой пароль и подключает второй фактор при первом
              входе. Приглашение действует сутки.
            </p>
            {data.invitations.map((i) => (
              <div key={i.login} className="between pending-member">
                <span>
                  <b>{i.login}</b> ·{" "}
                  {i.roles.map((r) => roleName[r]).join(", ")}
                  <br />
                  <small>Ожидает активации до {when(i.expires)}</small>
                </span>
                <button disabled={busy} onClick={() => withdraw(i.login)}>
                  Отозвать
                </button>
              </div>
            ))}
            {data.members.map((member) => (
              <button
                key={member.login}
                className="history"
                onClick={() => {
                  offer(false);
                  setError("");
                  confirmRotation(false);
                  showReset(false);
                  edit(member);
                }}
              >
                <ShieldCheck />
                <b>{member.login}</b>
                <span>{member.roles.map((r) => roleName[r]).join(" · ")}</span>
                <small>{member.enabled ? "Активен" : "Доступ закрыт"}</small>
              </button>
            ))}
          </section>
          <section className="card panel">
            <form
              className="stack"
              onSubmit={(e) => {
                e.preventDefault();
                const fields = new FormData(e.currentTarget);
                save("/settings", {
                  quota: Number(fields.get("quota")),
                  separate: fields.has("separate"),
                  warehouse: fields.get("id")
                    ? {
                        id: fields.get("id"),
                        name: fields.get("name"),
                        division: fields.get("division"),
                      }
                    : null,
                });
              }}
            >
              <h2>Правила организации</h2>
              <label>
                Лимит строк за месяц
                <input
                  name="quota"
                  defaultValue={data.organization.quota}
                  type="number"
                  min={0}
                  required
                />
              </label>
              <label className="check">
                <input
                  type="checkbox"
                  name="separate"
                  defaultChecked={data.organization.separate}
                />
                Запретить согласование инициатором
              </label>
              <h3>Склады</h3>
              <span>
                {data.warehouses
                  .map((w) => w.name + " · " + w.division)
                  .join(", ")}
              </span>
              <div className="formgrid">
                <label>
                  Код нового склада
                  <input name="id" />
                </label>
                <label>
                  Название
                  <input name="name" />
                </label>
                <label>
                  Подразделение
                  <input name="division" />
                </label>
              </div>
              <button disabled={busy}>Сохранить настройки</button>
            </form>
          </section>
        </>
      ) : (
        <Loading />
      )}
      {user && (
        <Modal
          title={
            user.login ||
            (inviting ? "Пригласить сотрудника" : "Новый пользователь")
          }
          close={() => {
            edit(undefined);
            showReset(false);
            setError("");
          }}
        >
          {reset && user.login ? (
            <form
              className="modalbody stack"
              onSubmit={(e) => {
                e.preventDefault();
                const fields = new FormData(e.currentTarget);
                save(
                  "/settings/members/" +
                    encodeURIComponent(user.login) +
                    "/credentials",
                  { password: fields.get("password") },
                  true,
                );
              }}
            >
              {error && (
                <p className="error" role="alert">
                  {error}
                </p>
              )}
              <p className="warning">
                Все сессии сотрудника и его токен обмена будут отозваны.
                Передайте сотруднику новый ключ TOTP. Права и состояние входа
                сохранятся.
              </p>
              <label>
                Новый пароль от 14 знаков
                <input
                  type="password"
                  autoComplete="new-password"
                  name="password"
                  minLength={14}
                  maxLength={256}
                  required
                />
              </label>
              <button type="submit" className="primary" disabled={busy}>
                Подтвердить сброс доступа
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  showReset(false);
                  setError("");
                }}
              >
                Вернуться к правам
              </button>
            </form>
          ) : (
            <form
              className="modalbody stack"
              onSubmit={(e) => {
                e.preventDefault();
                const f = new FormData(e.currentTarget);
                if (inviting) {
                  invite({
                    login: f.get("login"),
                    roles: f.getAll("roles"),
                    limit: f.get("limit"),
                    category: f.get("category"),
                  });
                  return;
                }
                save(
                  "/settings/members",
                  {
                    login: f.get("login"),
                    roles: f.getAll("roles"),
                    limit: f.get("limit"),
                    category: f.get("category"),
                    enabled: f.has("enabled"),
                    ...(!user.login ? { password: f.get("password") } : {}),
                  },
                  !user.login,
                );
              }}
            >
              {error && <p className="error">{error}</p>}
              {user.enabled &&
                user.login &&
                user.roles.length === 1 &&
                user.roles[0] === "connector" && (
                  <div className="stack">
                    {rotate && (
                      <p className="warning">
                        Прежний токен перестанет действовать. Обновите секрет в
                        1С.
                      </p>
                    )}
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        rotate ? issue(user.login) : confirmRotation(true)
                      }
                    >
                      {rotate ? "Подтвердить замену" : "Выпустить токен 1С"}
                    </button>
                  </div>
                )}
              <label>
                Логин
                <input
                  name="login"
                  required
                  defaultValue={user.login}
                  readOnly={!!user.login}
                />
              </label>
              {!user.login && inviting && (
                <p className="muted">
                  Выберите права и передайте код сотруднику лично. Для
                  технической учётной записи или настройки доступа вручную{" "}
                  <button
                    type="button"
                    className="link"
                    onClick={() => offer(false)}
                  >
                    перейдите к прямому созданию
                  </button>
                  .
                </p>
              )}
              {!user.login && !inviting && (
                <label>
                  Пароль от 14 знаков
                  <input
                    name="password"
                    autoComplete="new-password"
                    type="password"
                    minLength={14}
                    required
                  />
                </label>
              )}
              {user.login && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    showReset(true);
                    setError("");
                  }}
                >
                  Сменить пароль и TOTP
                </button>
              )}
              <small>
                Для аналитика, поддержки и коннектора выберите ровно одну роль.
              </small>
              <div className="formgrid">
                {(Object.keys(roleName) as Role[])
                  .filter((r) => !inviting || r !== "connector")
                  .map((r) => (
                    <label key={r} className="check">
                      <input
                        type="checkbox"
                        name="roles"
                        value={r}
                        defaultChecked={user.roles.includes(r)}
                      />
                      {roleName[r]}
                    </label>
                  ))}
              </div>
              <label>
                Лимит согласования, ₽
                <input
                  type="number"
                  name="limit"
                  step=".01"
                  min={0}
                  defaultValue={user.max_amount}
                  required
                />
              </label>
              <label>
                Категория
                <select name="category" defaultValue={user.category}>
                  <option value="fasteners">Крепёж</option>
                  <option value="none">Не разрешена</option>
                </select>
              </label>
              {!inviting && (
                <label className="check">
                  <input
                    type="checkbox"
                    name="enabled"
                    defaultChecked={user.enabled}
                  />
                  Вход разрешён
                </label>
              )}
              <button disabled={busy} className="primary">
                {inviting ? "Создать приглашение" : "Сохранить права"}
              </button>
            </form>
          )}
        </Modal>
      )}
      {invitation && (
        <OneTimeCode invite={invitation} close={() => created(undefined)} />
      )}
      {token && (
        <Modal title="Доступ коннектора" close={() => saveToken("")}>
          <div className="modalbody stack">
            <p>
              Сохраните токен в защищённом хранилище интеграции. Повторный
              просмотр недоступен.
            </p>
            <code className="checksum">{token}</code>
            <button onClick={() => saveToken("")}>Закрыть</button>
          </div>
        </Modal>
      )}
      {seed && (
        <Modal title="Подключение TOTP" close={() => saveSeed("")}>
          <div className="modalbody stack">
            <p>
              Передайте ключ сотруднику по закрытому каналу. Он показывается
              один раз.
            </p>
            <code>{seed}</code>
            <button onClick={() => saveSeed("")}>Закрыть</button>
          </div>
        </Modal>
      )}
    </>
  );
}
export function Support() {
  const [rows, setRows] = useState<Job[]>();
  const [error, fail] = useState("");
  const [diagnostics, stats] = useState<Health>();
  const load = () =>
    Promise.all([api<Job[]>("/jobs"), api<Health>("/health")])
      .then(([jobs, data]) => {
        setRows(jobs);
        stats(data);
        fail("");
      })
      .catch((e) => fail(e.message));
  useEffect(() => {
    load();
  }, []);
  return (
    <>
      <div className="between">
        <h1>Состояние заданий</h1>
        <button onClick={load}>
          <RefreshCw />
          Обновить
        </button>
      </div>
      {error && <p className="error">{error}</p>}
      {diagnostics && <Diagnostics d={diagnostics} />}
      <section className="card panel">
        {!rows ? (
          <Loading />
        ) : !rows.length ? (
          <Empty>Заданий пока нет</Empty>
        ) : (
          rows.map((j) => (
            <div className="history" key={j.id}>
              <b>{j.id.slice(0, 8)}</b>
              {j.kind === "import" ? "Импорт" : "Расчёт"} · {jobs[j.state]} ·{" "}
              {j.errors} ошибок · попытка {j.attempt}
              <small>{when(j.updated)}</small>
            </div>
          ))
        )}
      </section>
    </>
  );
}
