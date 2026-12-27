import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  Box,
  CheckCircle2,
  CircleAlert,
  CircleX,
  Inbox,
  LoaderCircle,
  X,
} from "lucide-react";
import {
  type Head,
  type Result,
  objective,
  phase,
  status,
  verdict,
} from "./api";

export function Brand() {
  return (
    <div className="brand">
      <div className="logo">
        <Box size={25} strokeWidth={2} />
      </div>
      Procurement <b>AI</b>
    </div>
  );
}
export function State({ name }: { name: string }) {
  return (
    <span className={"badge " + name}>
      {["exact", "approved", "optimal", "sent", "received", "done"].includes(
        name,
      ) ? (
        <CheckCircle2 />
      ) : name === "reject" ? (
        <CircleX />
      ) : ["review", "clarify", "incomplete", "partial", "pending"].includes(
          name,
        ) ? (
        <CircleAlert />
      ) : (
        <i />
      )}
      {phase[name] || verdict[name] || status[name] || name}
    </span>
  );
}
export function Empty({ children }: { children: ReactNode }) {
  return (
    <div className="empty">
      <Inbox />
      {children}
    </div>
  );
}
export function Loading() {
  return (
    <div className="loading" role="status">
      <LoaderCircle className="spin" />
      Загрузка…
    </div>
  );
}
export function Modal({
  title,
  children,
  close,
  wide = false,
}: {
  title: string;
  children: ReactNode;
  close: () => void;
  wide?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return (
    <dialog
      aria-label={title}
      ref={ref}
      className={wide ? "wide" : ""}
      onCancel={(event) => {
        event.preventDefault();
        close();
      }}
    >
      <div className="modalhead">
        <h2>{title}</h2>
        <button className="icon" aria-label="Закрыть" onClick={close}>
          <X />
        </button>
      </div>
      {children}
    </dialog>
  );
}
export function EditForm({
  title,
  children,
  close,
  submit,
  button = "Сохранить",
  wide = false,
}: {
  title: string;
  children: ReactNode;
  close: () => void;
  submit: (fields: FormData) => Promise<void>;
  button?: string;
  wide?: boolean;
}) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const cancel = () => {
    if (!saving) close();
  };
  return (
    <Modal title={title} close={cancel} wide={wide}>
      <form
        className="modalbody stack"
        onSubmit={async (e) => {
          e.preventDefault();
          if (saving) return;
          const fields = new FormData(e.currentTarget);
          setSaving(true);
          setError("");
          try {
            await submit(fields);
            close();
          } catch (err) {
            setError((err as Error).message);
          } finally {
            setSaving(false);
          }
        }}
      >
        {children}
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
        <div className="actions end">
          <button type="button" disabled={saving} onClick={cancel}>
            Отмена
          </button>
          <button type="submit" className="primary" disabled={saving}>
            {saving ? "Сохраняем…" : button}
          </button>
        </div>
      </form>
    </Modal>
  );
}

export const scenarioName = (s: Result) =>
  s.body.status === "feasible"
    ? "Допустимый вариант"
    : s.body.status === "incomplete"
      ? "Известная стоимость"
      : s.policy.objective === "cost" && s.policy.tolerance === 0
        ? "Без излишка"
        : objective[s.policy.objective];
export function Metadata({ request }: { request: Head }) {
  return (
    <span className="muted">
      № {request.id} · Версия {request.number}
      {request.definition && " · " + request.definition.name}
    </span>
  );
}
