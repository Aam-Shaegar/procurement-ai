import { useEffect, useRef, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { Security } from "./security";
import {
  ArrowRight,
  ChartColumnIncreasing,
  Calculator,
  CalendarDays,
  ChartNoAxesCombined,
  Check,
  CircleHelp,
  ChevronRight,
  ClipboardCheck,
  CloudUpload,
  Columns3,
  Copy,
  FileCheck2,
  LayoutList,
  LogOut,
  Menu,
  PackageOpen,
  Plus,
  RefreshCw,
  Search,
  Settings2,
  ShieldCheck,
  Warehouse,
  WalletCards,
  X,
  type LucideIcon,
} from "lucide-react";
import {
  api,
  day,
  has,
  phase,
  qty,
  roleName,
  type Context,
  type Head,
  type Profile,
  type Summary,
  type Workspace,
} from "./api";
import { Brand, Empty, Loading, Metadata, Modal, State } from "./common";
import { Billing, Notifications } from "./operations";
import { Analytics } from "./settlement";
import { FileForm, ImportCenter } from "./imports";
import { Offers } from "./matrix";
import {
  Approval,
  CalculatorDialog,
  Scenarios,
  SummaryCards,
} from "./scenarios";
import { Admin, Support } from "./settings";
import { Enrollment } from "./enrollment";
import { FirstOrder, Guide } from "./guide";
import { filterValue, saveFilter, useResults } from "./filters";
import { Shipment } from "./illustration";
import "./style.css";
import "./company.css";

function Login({
  logged,
  message,
}: {
  logged: () => Promise<void>;
  message: string;
}) {
  const [error, fail] = useState(message);
  const [activation, activate] = useState(false);
  const [busy, setBusy] = useState(false);
  const signIn = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const fields = new FormData(e.currentTarget);
    setBusy(true);
    fail("");
    try {
      await api("/sessions", "POST", Object.fromEntries(fields.entries()));
      await logged();
    } catch (e) {
      fail((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="entry">
      <section className="entryart">
        <Brand />
        <div>
          <Shipment />
          <h1>
            Сверка прайсов
            <br />и расчёт закупки
          </h1>
          <p>
            Проверьте характеристики, сравните полную стоимость и согласуйте
            заказ с руководителем.
          </p>
        </div>
        <small>Рабочее пространство отдела снабжения</small>
      </section>
      <main>
        {activation ? (
          <Enrollment logged={logged} back={() => activate(false)} />
        ) : (
          <form className="stack" onSubmit={signIn}>
            <div className="mobilebrand">
              <Brand />
            </div>
            <div>
              <h1>Вход в кабинет</h1>
              <p className="muted">Используйте данные вашей организации</p>
            </div>
            {error && (
              <p role="alert" className="error">
                {error}
              </p>
            )}
            <label>
              Организация
              <input
                name="org"
                autoComplete="organization"
                autoCapitalize="none"
                spellCheck={false}
                maxLength={64}
                required
                placeholder="Код организации"
              />
            </label>
            <label>
              Логин
              <input
                name="login"
                autoCapitalize="none"
                spellCheck={false}
                maxLength={96}
                required
                autoComplete="username"
              />
            </label>
            <label>
              Пароль
              <input
                name="password"
                type="password"
                required
                autoComplete="current-password"
                maxLength={256}
              />
            </label>
            <label>
              Код из приложения
              <input
                name="otp"
                placeholder="6 цифр"
                pattern="[0-9]{6}"
                maxLength={6}
                required
                inputMode="numeric"
                autoComplete="one-time-code"
              />
            </label>
            <button disabled={busy} className="primary">
              {busy ? "Проверяем…" : "Войти"}
              <ArrowRight />
            </button>
            <small>
              <ShieldCheck /> Доступ по паролю и одноразовому коду
            </small>
            <div className="join">
              <span>Первый вход или восстановление?</span>
              <button
                type="button"
                className="ghost"
                onClick={() => activate(true)}
              >
                Ввести приглашение
                <ArrowRight />
              </button>
            </div>
          </form>
        )}
      </main>
    </div>
  );
}

type Go = Context["go"];
function Queue({
  user,
  go,
  guide,
}: {
  user: Profile;
  go: Go;
  guide: () => void;
}) {
  const [create, newRequest] = useState(false);
  const [search, find] = useState("");
  const key = JSON.stringify([user.actor.org, user.actor.user]);
  const [warehouse, place] = useState(() => {
    const saved = filterValue(key + "warehouse");
    return [...user.warehouses, ...(user.archived_warehouses ?? [])].some(
      (w) => w.id === saved,
    )
      ? saved
      : "";
  });
  const [state, stage] = useState(() => {
    const saved = filterValue(key + "phase");
    return Object.hasOwn(phase, saved) ? saved : "";
  });
  const [offset, setOffset] = useState(0);
  const {
    data: rows,
    error,
    retry,
  } = useResults<(Head & Summary)[]>(
    "/requests?" +
      new URLSearchParams({
        warehouse,
        phase: state,
        search,
        offset: String(offset),
      }),
    search ? 180 : 0,
  );
  const [unsaved, warn] = useState(false);
  useEffect(() => {
    warn(
      !saveFilter(key + "warehouse", warehouse) ||
        !saveFilter(key + "phase", state),
    );
  }, [key, warehouse, state]);
  return (
    <>
      <div className="pagehead">
        <div>
          <h1>Заявки на закупку</h1>
          <p className="muted">{user.name}</p>
        </div>
        {has(user, "buyer") && (
          <button className="primary" onClick={() => newRequest(true)}>
            <Plus />
            Новая заявка
          </button>
        )}
      </div>
      <section className="card">
        <div className="blockhead">
          <label className="search">
            <Search />
            <input
              placeholder="Номер или название"
              aria-label="Найти заявку"
              value={search}
              onChange={(e) => {
                find(e.target.value);
                setOffset(0);
              }}
            />
          </label>
          <div className="actions wrap">
            <select
              aria-label="Фильтр по складу"
              value={warehouse}
              onChange={(e) => {
                place(e.target.value);
                setOffset(0);
              }}
            >
              <option value="">Все склады</option>
              {user.warehouses.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name} · {w.id}
                </option>
              ))}
              {!!user.archived_warehouses?.length && (
                <optgroup label="Архив">
                  {user.archived_warehouses.map((w) => (
                    <option key={w.id} value={w.id}>
                      {w.name} · {w.id}
                    </option>
                  ))}
                </optgroup>
              )}
            </select>
            <select
              aria-label="Статус"
              value={state}
              onChange={(e) => {
                stage(e.target.value);
                setOffset(0);
              }}
            >
              <option value="">Все статусы</option>
              {Object.entries(phase).map(([v, n]) => (
                <option key={v} value={v}>
                  {n}
                </option>
              ))}
            </select>
          </div>
        </div>
        {unsaved && (
          <p className="filter-warning muted">
            Браузер ограничил память вкладки. При обновлении фильтры сбросятся.
          </p>
        )}
        {error ? (
          <div role="alert" className="error context wrap">
            <span>{error}</span>
            <button onClick={retry}>Повторить загрузку</button>
          </div>
        ) : !rows ? (
          <Loading />
        ) : !rows.length && !(warehouse || state || search || offset) ? (
          <FirstOrder
            user={user}
            settings={() => go("settings", "")}
            guide={guide}
          />
        ) : !rows.length ? (
          <Empty>
            Заявки не найдены{" "}
            <button
              onClick={() => {
                place("");
                stage("");
                find("");
                setOffset(0);
              }}
            >
              Сбросить фильтры
            </button>
          </Empty>
        ) : (
          <div className="scroll">
            <table className="queue">
              <thead>
                <tr>
                  <th>Заявка</th>
                  <th>Статус</th>
                  <th>Ответственный</th>
                  <th>Покрытие</th>
                  <th>Срок</th>
                  <th>Просрочено</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id}>
                    <td>
                      <button
                        className="link"
                        onClick={() =>
                          go(
                            r.pilot_date && has(user, "manager", "accountant")
                              ? "scenarios"
                              : has(user, "manager", "accountant")
                                ? "approval"
                                : "matrix",
                            r.id,
                          )
                        }
                      >
                        <b>
                          {r.unread && (
                            <i aria-label="Обновлено" className="dot" />
                          )}
                          {r.title}
                        </b>
                        <Metadata request={r} />
                        {r.pilot_date && (
                          <small className="historical-label">
                            Разбор · {day(r.pilot_date)}
                          </small>
                        )}
                      </button>
                    </td>
                    <td>
                      <State name={r.phase} />
                    </td>
                    <td>{r.author}</td>
                    <td>
                      {qty(r.covered)} / {qty(r.total)}
                    </td>
                    <td>{day(r.due)}</td>
                    <td>{r.expired}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {(offset > 0 || rows?.length === 50) && (
          <div className="pager">
            <button disabled={!offset} onClick={() => setOffset(offset - 50)}>
              Назад
            </button>
            <button
              disabled={rows?.length !== 50}
              onClick={() => setOffset(offset + 50)}
            >
              Далее
            </button>
          </div>
        )}
      </section>
      {create && (
        <Modal title="Новая заявка" close={() => newRequest(false)} wide>
          <div className="modalbody">
            <FileForm user={user} created={(id) => go("imports", id)} />
          </div>
        </Modal>
      )}
    </>
  );
}

type NavItem = [string, string, LucideIcon];
function WorkspaceView({ page, ctx }: { page: string; ctx: Context }) {
  const { user, work, busy, run, go, refresh } = ctx;
  const [calc, setCalc] = useState(false);
  const h = work.request;
  return (
    <>
      <div className="pagehead">
        <div>
          <div className="actions wrap">
            <h1>{h.title}</h1>
            <State name={h.phase} />
          </div>
          <div className="meta">
            <Metadata request={h} />
            <span>
              <Warehouse />
              {h.warehouse_name ||
                user.warehouses.find((w) => w.id === h.warehouse)?.name ||
                h.warehouse}
            </span>
            <span>
              <CalendarDays />
              До {day(h.due)}
            </span>
          </div>
        </div>
        <div className="actions wrap">
          {has(user, "buyer", "operator") && page === "matrix" && (
            <button onClick={() => go("imports")}>
              <CloudUpload />
              Добавить прайс
            </button>
          )}
          {has(user, "buyer") &&
            page === "matrix" &&
            ["ready", "review"].includes(h.phase) && (
              <button
                disabled={busy}
                className="primary"
                onClick={() => setCalc(true)}
              >
                <Calculator />
                Рассчитать
              </button>
            )}
          {page === "approval" && (
            <button
              onClick={() =>
                run(
                  () =>
                    navigator.clipboard.writeText(
                      window.location.origin +
                        "/#/approval/" +
                        encodeURIComponent(h.id),
                    ),
                  "Ссылка скопирована",
                )
              }
            >
              <Copy />
              Ссылка для согласования
            </button>
          )}
        </div>
      </div>
      {h.pilot_date && (
        <section className="notice historical-notice">
          <div>
            <b>Разбор закрытой закупки на {day(h.pilot_date)}</b>
            <div>
              Согласование и заказ отключены. Результат исключён из показателей
              закупок.
            </div>
          </div>
          {page !== "scenarios" && (
            <button onClick={() => go("scenarios")}>К расчётам</button>
          )}
        </section>
      )}
      {page === "matrix" && (
        <>
          <SummaryCards ctx={ctx} />
          <Offers ctx={ctx} />
          <Scenarios ctx={ctx} compact />
        </>
      )}
      {page === "review" && <Offers ctx={ctx} review />}
      {page === "imports" && <ImportCenter ctx={ctx} />}
      {page === "scenarios" && <Scenarios ctx={ctx} />}
      {page === "approval" && <Approval ctx={ctx} />}
      {calc && <CalculatorDialog ctx={ctx} close={() => setCalc(false)} />}
      {work.jobs.some((j) => ["queued", "running"].includes(j.state)) && (
        <button className="float" onClick={() => run(refresh)}>
          <RefreshCw className="spin" />
          Идёт обработка · Обновить
        </button>
      )}
    </>
  );
}

function Dashboard({
  user,
  logout,
  reload,
}: {
  user: Profile;
  logout: () => void;
  reload: () => Promise<void>;
}) {
  const [hash, setHash] = useState(location.hash);
  const [work, setWork] = useState<Workspace>();
  const [menu, toggle] = useState(false);
  const [guide, help] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const closer = useRef<HTMLButtonElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, fail] = useState("");
  const [notice, inform] = useState("");
  const sequence = useRef(0);
  const read = has(
    user,
    "manager",
    "buyer",
    "operator",
    "expert",
    "accountant",
  );
  const base: NavItem[] = read ? [["queue", "Заявки", LayoutList]] : [];
  if (has(user, "owner")) base.push(["settings", "Настройки", Settings2]);
  if (has(user, "owner", "manager", "accountant", "analyst"))
    base.push(["analytics", "Аналитика", ChartColumnIncreasing]);
  if (has(user, "owner", "accountant"))
    base.push(["billing", "Расход строк", WalletCards]);
  if (has(user, "owner", "support"))
    base.push(["support", "Задания", PackageOpen]);
  base.push(["security", "Мой профиль", ShieldCheck]);
  const [, route, rawId] = hash.split("/");
  const id = rawId && !/%(?![a-f0-9]{2})/i.test(rawId) ? safeId(rawId) : "";
  const historical = work?.request.id === id && !!work.request.pilot_date;
  const rawPage = historical && route === "approval" ? "scenarios" : route;
  const pages: NavItem[] = read
    ? [
        ["matrix", "Матрица цен", Columns3],
        ...(has(user, "buyer", "operator")
          ? [["imports", "Импорт прайсов", CloudUpload] as NavItem]
          : []),
        ...(has(user, "expert", "buyer", "manager")
          ? [["review", "Соответствия", ClipboardCheck] as NavItem]
          : []),
        ["scenarios", "Сценарии", ChartNoAxesCombined],
        ...(historical
          ? []
          : [["approval", "Согласование", FileCheck2] as NavItem]),
      ]
    : [];
  const page =
    ([...base, ...(id ? pages : [])].some(([key]) => key === rawPage)
      ? rawPage
      : base[0]?.[0]) || "none";
  const isDetail = pages.some(([k]) => k === page) && !!id;
  const go: Go = (where, target = id) => {
    toggle(false);
    fail("");
    location.hash =
      "/" + where + (target ? "/" + encodeURIComponent(target) : "");
  };
  const refresh = async () => {
    if (!id) return;
    const serial = ++sequence.current;
    const result = await api<Workspace>("/requests/" + encodeURIComponent(id));
    if (serial === sequence.current) setWork(result);
  };
  const run: Context["run"] = async (fn, success) => {
    setBusy(true);
    fail("");
    try {
      await fn();
      if (success) inform(success);
    } catch (e) {
      fail((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  useEffect(() => {
    if (!menu) return;
    closer.current?.focus();
    const desktop = window.matchMedia("(min-width: 971px)");
    function dismiss() {
      toggle(false);
    }
    function escape(event: KeyboardEvent) {
      if (event.key === "Escape") dismiss();
    }
    desktop.addEventListener("change", dismiss);
    document.addEventListener("keydown", escape);
    return () => {
      desktop.removeEventListener("change", dismiss);
      document.removeEventListener("keydown", escape);
      opener.current?.focus();
    };
  }, [menu]);
  useEffect(() => {
    const update = () => setHash(location.hash);
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => inform(""), 4000);
    return () => clearTimeout(timer);
  }, [notice]);
  useEffect(() => {
    if (!isDetail) {
      inform("");
      return;
    }
    run(refresh);
    return () => {
      sequence.current++;
    };
  }, [id, page]);
  useEffect(() => {
    if (
      !isDetail ||
      !work?.jobs.some((j) => ["running", "queued"].includes(j.state))
    )
      return;
    const timer = setTimeout(
      () => refresh().catch((e) => fail(e.message)),
      1250,
    );
    return () => clearTimeout(timer);
  }, [work, page]);
  const item = ([key, label, Icon]: NavItem) => (
    <button
      key={key}
      className={page === key ? "current" : ""}
      aria-current={page === key ? "page" : undefined}
      onClick={() => go(key)}
    >
      <Icon />
      {label}
      {key === "review" && !!work?.summary.disputed && (
        <small>{work.summary.disputed}</small>
      )}
    </button>
  );
  return (
    <div className={"shell " + (menu ? "open" : "")}>
      {menu && (
        <button
          className="scrim"
          onClick={() => toggle(false)}
          tabIndex={-1}
          aria-hidden
        />
      )}
      <aside id="navigation">
        {menu && (
          <button
            className="drawer-close"
            aria-label="Закрыть меню"
            ref={closer}
            onClick={() => toggle(false)}
          >
            <X />
          </button>
        )}
        <Brand />
        <nav>
          {base.map(item)}
          {id && read && (
            <>
              <h4>Заявка № {id}</h4>
              {pages.map(item)}
            </>
          )}
        </nav>
        <div className="identity">
          <div className="avatar">
            {user.actor.user.slice(0, 2).toUpperCase()}
          </div>
          <div>
            <b>{user.actor.user}</b>
            <small>{user.actor.roles.map((r) => roleName[r]).join(", ")}</small>
          </div>
          <button title="Выйти" aria-label="Выйти" onClick={logout}>
            <LogOut />
          </button>
        </div>
      </aside>
      <div className="desk" inert={menu}>
        <header>
          <div className="actions">
            <button
              aria-label="Меню"
              ref={opener}
              aria-expanded={menu}
              aria-controls="navigation"
              className="icon mobile"
              onClick={() => toggle(true)}
            >
              <Menu />
            </button>
            {isDetail && (
              <>
                <button className="link" onClick={() => go("queue")}>
                  Заявки
                </button>
                <ChevronRight />
              </>
            )}
            <strong>
              {[...base, ...pages].find(([k]) => k === page)?.[1] || "Кабинет"}
            </strong>
          </div>
          <div className="actions">
            <span className="org">{user.name}</span>
            <button
              type="button"
              className="icon"
              aria-label="Помощь по кабинету"
              title="Помощь по кабинету"
              onClick={() => help(true)}
            >
              <CircleHelp />
            </button>
            {(read || has(user, "owner")) && <Notifications go={go} />}
            {isDetail && (
              <button
                className="icon"
                aria-label="Обновить заявку"
                onClick={() => run(refresh)}
              >
                <RefreshCw className={busy ? "spin" : ""} />
              </button>
            )}
          </div>
        </header>
        <main>
          {error && (
            <div role="alert" className="error context">
              <span>{error}</span>
              {isDetail && (
                <button onClick={() => run(refresh)}>Обновить версию</button>
              )}
              <button
                aria-label="Скрыть ошибку"
                className="icon"
                onClick={() => fail("")}
              >
                <X />
              </button>
            </div>
          )}
          {notice && (
            <div role="status" className="toast">
              <Check />
              {notice}
            </div>
          )}
          {guide && <Guide page={page} user={user} close={() => help(false)} />}
          {page === "queue" && (
            <Queue user={user} go={go} guide={() => help(true)} />
          )}
          {isDetail &&
            (work && work.request.id === id ? (
              <WorkspaceView
                key={page + id}
                page={page}
                ctx={{ user, work, go, run, refresh, busy }}
              />
            ) : (
              !error && <Loading />
            ))}
          {page === "analytics" && (
            <Analytics canCompare={has(user, "owner", "manager")} />
          )}
          {page === "billing" && <Billing />}
          {page === "security" && <Security user={user} reload={reload} />}
          {page === "settings" && <Admin profile={user} reload={reload} />}
          {page === "support" && <Support />}
          {page === "none" && (
            <Empty>Для этой роли доступен сервисный API</Empty>
          )}
        </main>
      </div>
    </div>
  );
}

function safeId(rawId: string) {
  try {
    const id = decodeURIComponent(rawId);
    return /^[\p{L}\p{N}_.:-]{1,96}$/u.test(id) ? id : "";
  } catch {
    return "";
  }
}

function App() {
  const [user, setUser] = useState<Profile | null>();
  const [message, setMessage] = useState("");
  async function me() {
    setUser(await api<Profile>("/me"));
  }
  useEffect(() => {
    me().catch((e) => {
      if (e.status !== 401) setMessage(e.message);
      setUser(null);
    });
    const expire = () => {
      setMessage("Сессия истекла. Войдите повторно.");
      setUser(null);
    };
    window.addEventListener("sessionexpired", expire);
    return () => window.removeEventListener("sessionexpired", expire);
  }, []);
  async function logout() {
    try {
      await api("/sessions", "DELETE");
      setUser(null);
      location.hash = "";
      setMessage("");
    } catch (e) {
      setMessage((e as Error).message);
      setUser(null);
    }
  }
  return user === undefined ? (
    <Loading />
  ) : user ? (
    <Dashboard
      key={JSON.stringify([user.actor.org, user.actor.user])}
      user={user}
      reload={me}
      logout={logout}
    />
  ) : (
    <Login logged={me} message={message} />
  );
}

createRoot(document.getElementById("root")!).render(<App />);
