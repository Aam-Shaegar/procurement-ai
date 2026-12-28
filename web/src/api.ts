export type Role =
  | "buyer"
  | "expert"
  | "manager"
  | "accountant"
  | "operator"
  | "owner"
  | "support"
  | "analyst"
  | "connector";
export type Actor = {
  user: string;
  roles: Role[];
  org: string;
  limit: string;
  category: string;
};
export type Warehouse = { id: string; name: string; division: string };
export type Supplier = {
  name: string;
  freight: string | null;
  included: boolean;
  vat: number;
  currency: string;
  order_min: string;
};
export type Preferences = {
  suppliers: Supplier[];
  onec: boolean;
  restricted: boolean;
  policy: Policy;
};
export type Category = {
  code: string;
  name: string;
  unit: string;
  fields: string[];
};
export type Assortment = {
  categories: Category[];
  active: string[];
  default: string;
};
export const metricCategory: Category = {
  code: "fasteners",
  name: "Метрический крепёж",
  unit: "шт",
  fields: ["Диаметр", "Длина", "Класс прочности"],
};
export const categories = (assortment?: Assortment) => [
  metricCategory,
  ...(assortment?.categories ?? []),
];
export type Locations = {
  warehouses: Warehouse[];
  archived_warehouses?: Warehouse[];
  default_warehouse?: string | null;
};
export type Profile = Locations & {
  actor: Actor;
  assortment?: Assortment;
  preferences?: Preferences;
  config_version: number;
  name: string;
  rules: string;
};
export type Summary = {
  total: number;
  covered: number;
  disputed: number;
  missing_price: number;
  remaining: number;
  expired: number;
};
export type Head = {
  id: string;
  pilot_date?: string | null;
  category: string;
  definition: Category | null;
  title: string;
  author: string;
  warehouse: string;
  warehouse_name?: string | null;
  warehouse_division?: string | null;
  phase: string;
  number: number;
  updated: string;
  unread: boolean;
  due: string;
  suppliers: string[];
  batches: Record<string, string>;
  budget: string | null;
  selected: string | null;
};
export type Money = { amount: string; currency: string };
export type MetricSpec = {
  kind: string;
  diameter: number | null;
  length: number | null;
  strength: string | null;
  standard: string;
  coating: string;
  pitch: string | null;
};
export type Spec =
  | MetricSpec
  | {
      category: string;
      unit: string;
      reference: string;
      properties: [string, string][];
    };
export function unit(item: Head | Spec) {
  if ("definition" in item) return item.definition?.unit ?? "шт.";
  return "properties" in item ? item.unit : "шт.";
}
export type Line = {
  code: string;
  name: string;
  quantity: number;
  unit: string;
  spec: Spec;
  source: string;
};
export type Offer = {
  id: string;
  supplier: string;
  sku: string;
  name: string;
  pack: number;
  price: Money | null;
  freight: Money | null;
  stock: number;
  source: string;
  spec: Spec;
  arrival: string;
  valid: string;
  vat: number;
  included: boolean;
  step: number;
  minimum: number;
  order_min: string;
};
export type Pair = {
  code: string;
  offer: Offer;
  verdict: string;
  reason: string;
};
export type Row = {
  body: Line;
  ordinal: number;
  code: string;
  pairs: Pair[];
  covered: boolean;
};
export type Matrix = { count: number; rows: Row[] };
export type Review = {
  actor: string;
  revision: number;
  offer: string;
  verdict: string;
  note: string;
  created: string;
};
export type Match = {
  line: Line;
  pairs: Pair[];
  mode: string;
  count: number;
  evidence: {
    rows: {
      id: string;
      original: string[];
      headers: string[];
      ordinal: number;
      file: string;
    }[];
    history: Review[];
    prices: Record<
      string,
      {
        status: "review" | "typical" | "insufficient";
        count: number;
        median?: string;
        sources?: string[];
      }
    >;
    rules: string;
  };
};
export type Policy = {
  tolerance: number;
  split: boolean;
  penalty: string;
  objective: string;
  seconds: number;
};
export type Allocation = {
  code: string;
  offer: string;
  supplier: string;
  sku: string;
  packs: number;
  units: number;
  goods: string;
  delivery: string;
  arrival: string;
};
export type Result = {
  active: boolean;
  baseline: string | null;
  reference_scenario: string | null;
  id: string;
  revision: number;
  policy: Policy;
  creator: string;
  created: string;
  body: {
    status: string;
    total: Money;
    extra: number;
    penalty: string;
    uncovered: Record<string, number>;
    reasons: Record<string, string>;
    bound: string | null;
    gap: string | null;
    rows: Allocation[];
  };
};
export type Job = {
  id: string;
  kind: string;
  state: string;
  processed: number;
  errors: number;
  attempt: number;
  result: {
    message?: string;
    status?: string | number;
    template_changed?: boolean;
  };
  updated: string;
  supplier: string | null;
  file_id: string | null;
  issues?: {
    ordinal: number;
    detail: { message: string; sheet: string; cell: string; value: string }[];
  }[];
};
export type Workspace = {
  request: Head;
  attachments: (Uploaded & { label: string; length: number })[];
  summary: Summary;
  jobs: Job[];
  scenarios: Result[];
  decisions: {
    actor: string;
    phase: string;
    note: string;
    revision: number;
    scenario: string;
    created: string;
  }[];
  history: {
    number: number;
    changes: Record<string, unknown>;
    editor: string;
    created: string;
  }[];
};
export type Layout = {
  sheet: string;
  header: number;
  mapping: Record<string, number>;
};
export type Uploaded = {
  id: string;
  digest: string;
  original: string;
  preview: (Layout & { headers: string[]; sample: string[][] })[];
};
export type Context = {
  user: Profile;
  work: Workspace;
  go: (page: string, id?: string) => void;
  refresh: () => Promise<void>;
  run: (fn: () => Promise<void>, success?: string) => Promise<void>;
  busy: boolean;
};
export class ApiError extends Error {
  constructor(
    public status: number,
    text: string,
    public details: Record<string, unknown>,
  ) {
    super(text);
  }
}
let cabinet = "";
export async function request(path: string, init: RequestInit = {}) {
  const expected = cabinet;
  const response = await fetch("/v1" + path, {
    ...init,
    credentials: "same-origin",
    headers: {
      ...init.headers,
      "X-Procurement": "1",
      ...(expected ? { "X-Cabinet": expected } : {}),
    },
  }).catch((error) => {
    if (init.signal?.aborted) throw error;
    throw new ApiError(
      503,
      "Нет связи с сервером. Проверьте соединение и состояние операции перед повтором.",
      {},
    );
  });
  if (expected !== cabinet)
    throw new Error("Сеанс изменился. Обновите страницу");
  if (response.ok) {
    if (path === "/sessions" && init.method === "DELETE") cabinet = "";
    else cabinet = response.headers.get("X-Cabinet") || cabinet;
  } else if (response.status === 401 && expected) {
    cabinet = "";
    window.dispatchEvent(new Event("sessionexpired"));
  }
  return response;
}

export async function saveWorkbook(
  path: string,
  name: string,
  body?: FormData,
) {
  const response = await request(path, body ? { method: "POST", body } : {});
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(data.message || "Выгрузка недоступна. Попробуйте ещё раз.");
  }
  const type = response.headers.get("content-type")?.split(";")[0];
  if (
    type !== "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
  )
    throw new Error(
      "Сервер не вернул книгу Excel. Обновите страницу и повторите выгрузку.",
    );
  const anchor = document.createElement("a");
  anchor.href = URL.createObjectURL(await response.blob());
  anchor.download = name + ".xlsx";
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(anchor.href), 1000);
}

export async function api<T>(
  path: string,
  method = "GET",
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const multipart = body instanceof FormData;
  const resp = await request(path, {
    method,
    signal,
    headers: {
      ...(!multipart && body ? { "Content-Type": "application/json" } : {}),
    },
    body: multipart ? body : body ? JSON.stringify(body) : undefined,
  });
  if (resp.status === 204) return undefined as T;
  const data = await resp.json().catch(() => {
    const message =
      resp.status === 413
        ? "Файл слишком большой"
        : "Сервер вернул неожиданный ответ. Проверьте состояние операции перед повтором.";
    throw new ApiError(resp.ok ? 503 : resp.status, message, {});
  });
  if (!resp.ok) {
    const fields = data.fields
      ?.map((field: string[]) => field.slice(1).join("."))
      .join(", ");
    const changes = data.changes
      ?.map((item: { number: number; changes: Record<string, unknown> }) =>
        describe(item.changes),
      )
      .join(" · ");
    throw new ApiError(
      resp.status,
      [data.message, fields, changes].filter(Boolean).join(" · ") ||
        "Не удалось выполнить запрос",
      data,
    );
  }
  return data as T;
}
export function describe(change: Record<string, unknown>) {
  if (change.quantity) {
    const q = change.quantity as { before: number; after: number };
    return (
      String(change.code) +
      " · Количество " +
      qty(q.before) +
      " → " +
      qty(q.after) +
      " " +
      String(change.unit ?? "шт.")
    );
  }
  if (change.supplier) return "Обновлены цены · " + change.supplier;
  if (Array.isArray(change.reviews)) {
    const n = change.reviews.length;
    const label = new Intl.PluralRules("ru-RU").select(n);
    return (
      "Проверка соответствий · " +
      qty(n) +
      " " +
      (label === "one" ? "пара" : label === "few" ? "пары" : "пар")
    );
  }
  return "Заявка создана";
}
export const qty = (n: number | string) =>
  new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 }).format(
    Number(n),
  );
export const rub = (n: number | string) => qty(n) + " ₽";
export const day = (date: string) =>
  new Date(date.slice(0, 10) + "T12:00:00").toLocaleDateString("ru-RU", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
export const when = (date: string) =>
  new Date(date).toLocaleString("ru-RU", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
export const phase: Record<string, string> = {
  import: "Импорт",
  review: "Проверка",
  ready: "Рассчитана",
  pending: "На согласовании",
  approved: "Утверждена",
  exporting: "Обмен",
  sent: "Передана",
  received: "Принята",
};
export const verdict: Record<string, string> = {
  exact: "Идентично",
  reject: "Исключено",
  review: "На проверку",
  analog: "Аналог",
  clarify: "Уточнение",
  undo: "Отменено",
};
export const roleName: Record<Role, string> = {
  buyer: "Закупщик",
  operator: "Оператор",
  expert: "Эксперт",
  manager: "Руководитель",
  accountant: "Бухгалтер",
  support: "Поддержка",
  owner: "Владелец",
  analyst: "Аналитик",
  connector: "Коннектор",
};
export const objective: Record<string, string> = {
  cost: "Минимум стоимости",
  suppliers: "Меньше поставщиков",
  current: "Текущий вариант",
};
export const status: Record<string, string> = {
  optimal: "Оптимально",
  feasible: "Оптимальность не доказана",
  current: "По приоритету",
  partial: "Частичное покрытие",
  infeasible: "Нет решения",
  incomplete: "Неполная смета",
  timeout: "Лимит времени",
};
export const jobs: Record<string, string> = {
  queued: "В очереди",
  running: "В работе",
  done: "Готово",
  failed: "Ошибка",
  cancelled: "Отменено",
};
export const has = (user: Profile, ...roles: Role[]) =>
  roles.some((r) => user.actor.roles.includes(r));
export const version = (w: Workspace) => ({
  request_id: w.request.id,
  revision: w.request.number,
});
export const allowed = (r: Result) =>
  r.active && ["optimal", "feasible", "current"].includes(r.body.status);
export function best(w: Workspace) {
  const valid = w.scenarios.filter(
    (r) => r.revision === w.request.number && allowed(r),
  );
  if (
    w.request.selected &&
    ["pending", "approved", "exporting", "sent", "received"].includes(
      w.request.phase,
    )
  ) {
    return valid.find((r) => r.id === w.request.selected);
  }
  return valid.sort(
    (a, b) => Number(a.body.total.amount) - Number(b.body.total.amount),
  )[0];
}
export async function waitForJob(key: string, refresh: () => Promise<void>) {
  for (let attempt = 0; attempt < 360; attempt++) {
    const job = await api<Job>("/jobs/" + key);
    if (job.state === "done") {
      await refresh();
      return;
    }
    if (["failed", "cancelled"].includes(job.state)) {
      await refresh();
      throw new Error(job.result.message || "Операция отменена");
    }
    await new Promise((resolve) => setTimeout(resolve, 700));
  }
  throw new Error("Проверка продолжается. Статус доступен в журнале.");
}
