import { useEffect, useState } from "react";
import { api } from "./api";

export function filterValue(key: string) {
  try {
    return sessionStorage.getItem(key) || "";
  } catch {
    return "";
  }
}

export function saveFilter(key: string, value: string) {
  try {
    sessionStorage.setItem(key, value);
    return true;
  } catch {
    return false;
  }
}

type Page<T> = {
  source: string;
  attempt: number;
  data?: T;
  error?: string;
};

export function useResults<T>(source: string, delay: number) {
  const [attempt, update] = useState(0);
  const [result, receive] = useState<Page<T>>();
  const current =
    result?.source === source && result.attempt === attempt
      ? result
      : undefined;
  useEffect(() => {
    const ctrl = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const data = await api<T>(source, "GET", undefined, ctrl.signal);
        if (!ctrl.signal.aborted) receive({ source, attempt, data });
      } catch (error) {
        if (!ctrl.signal.aborted)
          receive({ source, attempt, error: (error as Error).message });
      }
    }, delay);
    return () => {
      clearTimeout(timer);
      ctrl.abort();
    };
  }, [source, delay, attempt]);
  return {
    data: current?.data,
    error: current?.error,
    retry: () => update((value) => value + 1),
  };
}
