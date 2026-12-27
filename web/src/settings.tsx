import { useEffect, useState } from "react";
import { Plus, RefreshCw, ShieldCheck } from "lucide-react";
import {
  api,
  categories,
  jobs,
  roleName,
  when,
  type Job,
  type Role,
  type Profile,
} from "./api";
import { Empty, Loading, Modal } from "./common";
import { Diagnostics, type Health } from "./operations";
import { OneTimeCode, type Invitation } from "./enrollment";
import { Catalog } from "./catalog";

import {
  Company,
  Sections,
  Suppliers,
  remaining,
  type Settings,
  type Section,
  type Member,
} from "./company";

export function Admin({
  profile,
  reload,
}: {
  profile: Profile;
  reload: () => Promise<void>;
}) {
  const [section, go] = useState<Section>("company");
  const [notice, inform] = useState("");
  const [data, setData] = useState<Settings>();
  const [error, setError] = useState("");
  const [seed, saveSeed] = useState("");
  const [token, saveToken] = useState("");
  const [invitation, created] = useState<Invitation>();
  const [inviting, offer] = useState(false);
  const [rotate, confirmRotation] = useState(false);
  const [reset, showReset] = useState<false | "direct" | "recovery">(false);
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
  const refresh = async () => {
    setError("");
    inform("");
    const [updated] = await Promise.all([api<Settings>("/settings"), reload()]);
    setData(updated);
    inform("Настройки сохранены");
  };
  const reread = async () => {
    setError("");
    inform("");
    try {
      await Promise.all([load(), reload()]);
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const invite = async (body: unknown, recover?: string) => {
    working(true);
    setError("");
    try {
      const url = recover
        ? "/settings/members/" + encodeURIComponent(recover) + "/recovery"
        : "/settings/invitations";
      created({
        ...(await api<Invitation>(url, "POST", body)),
        recovery: !!recover,
      });
      showReset(false);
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
      <div className="pagehead">
        <h1>Настройки</h1>
        <div className="actions wrap">
          {notice && (
            <span className="saved" role="status">
              {notice}
            </span>
          )}
          <button onClick={reread} disabled={busy}>
            <RefreshCw />
            Обновить
          </button>
        </div>
      </div>
      {error && !user && <p className="error">{error}</p>}
      {data ? (
        <>
          <Sections
            data={data}
            section={section}
            go={(value) => {
              go(value);
              inform("");
              setError("");
            }}
          />
          {section === "company" && (
            <Company
              org={profile.actor.org}
              data={data}
              go={go}
              refresh={refresh}
            />
          )}
          {section === "catalog" && <Catalog data={data} refresh={refresh} />}
          {section === "suppliers" && (
            <Suppliers data={data} refresh={refresh} />
          )}
          {section === "team" && (
            <section className="card panel stack">
              <div className="between wrap">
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
                      category: data.assortment.default,
                      enabled: true,
                    });
                  }}
                >
                  <Plus />
                  Пригласить
                </button>
              </div>
              <p className="muted">
                Сотрудник задаёт свой пароль и подключает второй фактор при
                первом входе. Приглашение действует сутки.
              </p>
              {remaining(data).length > 0 && (
                <div className="notice">
                  Для закупки ещё нужны ·{" "}
                  {remaining(data)
                    .map((r) => roleName[r])
                    .join(", ")}
                </div>
              )}
              {(data.invitations ?? []).map((i) => (
                <div key={i.login} className="between pending-member">
                  <span>
                    <b>{i.login}</b> ·{" "}
                    {i.roles.map((r) => roleName[r]).join(", ")}
                    <br />
                    <small>
                      {i.recovery ? "Восстановление" : "Приглашение"} до{" "}
                      {when(i.expires)}
                    </small>
                  </span>
                  <button disabled={busy} onClick={() => withdraw(i.login)}>
                    Отозвать
                  </button>
                </div>
              ))}
              {data.members.map((member) => (
                <button
                  key={member.login}
                  disabled={member.login === profile.actor.user}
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
                  <span>
                    {member.roles.map((r) => roleName[r]).join(" · ")}
                  </span>
                  <small>
                    {member.login === profile.actor.user
                      ? "Это вы"
                      : member.enabled
                        ? member.needs_factor
                          ? data.invitations.some(
                              (i) => i.recovery && i.login === member.login,
                            )
                            ? "Ожидает восстановления"
                            : "Нужен новый код"
                          : "Активен"
                        : "Доступ закрыт"}
                  </small>
                </button>
              ))}
            </section>
          )}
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
                if (reset === "recovery") {
                  invite(
                    {
                      ticket: fields.get("ticket"),
                      identity_checked: fields.has("confirmed"),
                    },
                    user.login,
                  );
                  return;
                }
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
              {reset === "recovery" ? (
                <>
                  <h3>Восстановить доступ по коду</h3>
                  <p className="warning">
                    Сразу после выдачи кода прежний доступ, активные сеансы,
                    приглашения сотрудника и его ключ обмена будут отозваны.
                    Новый пароль и второй фактор задаёт сам сотрудник. Срок кода
                    — 30 минут.
                  </p>
                  <label>
                    Номер обращения
                    <input
                      required
                      name="ticket"
                      minLength={3}
                      maxLength={80}
                      placeholder="Например, case-147"
                    />
                  </label>
                  <label className="check">
                    <input type="checkbox" required name="confirmed" />Я
                    проверил личность сотрудника по другому каналу
                  </label>
                  <button type="submit" className="primary" disabled={busy}>
                    Отозвать доступ и выдать код
                  </button>
                </>
              ) : (
                <>
                  <p className="warning">
                    Все сессии сотрудника и его токен обмена будут отозваны.
                    Передайте сотруднику новый ключ TOTP. Права и состояние
                    входа сохранятся.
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
                </>
              )}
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
              {data?.preferences.onec &&
                user.enabled &&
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
                  maxLength={96}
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
              {user.login &&
                user.enabled &&
                !user.roles.includes("connector") && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => {
                      showReset("recovery");
                      setError("");
                    }}
                  >
                    Восстановить доступ по коду
                  </button>
                )}
              {user.login && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    showReset("direct");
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
                  .filter(
                    (r) =>
                      r !== "connector" ||
                      (!inviting &&
                        (data?.preferences.onec ||
                          user.roles.includes("connector"))),
                  )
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
                Категория для согласования
                <select name="category" defaultValue={user.category}>
                  {categories(data?.assortment).map((c) => (
                    <option key={c.code} value={c.code}>
                      {c.name}
                      {data?.assortment.active.includes(c.code)
                        ? ""
                        : " · в архиве"}
                    </option>
                  ))}
                  <option value="all">Все категории, включая будущие</option>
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
