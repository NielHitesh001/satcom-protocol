export interface UiActionEntry {
  ts: number;
  control: string;
  detail?: Record<string, unknown>;
}

declare global {
  interface Window {
    __SATCOM_CLICK_LOG__?: UiActionEntry[];
  }
}

export function logUiAction(
  control: string,
  detail?: Record<string, unknown>
): void {
  if (typeof window === "undefined") return;
  if (process.env.NODE_ENV === "production") return;

  const entry: UiActionEntry = {
    ts: Date.now(),
    control,
    detail,
  };
  const log = window.__SATCOM_CLICK_LOG__ ?? [];
  log.push(entry);
  if (log.length > 50) {
    log.shift();
  }
  window.__SATCOM_CLICK_LOG__ = log;
  console.info(`[SATCOM UI] ${control}`, detail ?? {});
}
