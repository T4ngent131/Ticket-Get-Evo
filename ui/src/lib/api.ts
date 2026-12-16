import {
  AppSnapshot,
  DeviceInfo,
  HistoryRun,
  ShowItem,
  SkuCaptureResult,
  UpdateSettingsData,
} from "../types/ticket";

interface BackendConfig {
  baseUrl: string;
  token: string;
}

let cachedConfig: BackendConfig | null = null;

async function resolveBackend(): Promise<BackendConfig> {
  if (cachedConfig) return cachedConfig;
  const win = window as unknown as { __TAURI_INTERNALS__?: unknown; __TICKETBOT_TOKEN__?: string };
  if (win.__TAURI_INTERNALS__) {
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const info = await invoke<{ url: string; token: string }>("get_backend_info");
      cachedConfig = { baseUrl: info.url, token: info.token || "" };
      return cachedConfig;
    } catch {
      // fallback to default local dev URL
    }
  }
  const pyToken = win.__TICKETBOT_TOKEN__ || "";
  const envBase = (import.meta.env.VITE_API_BASE as string | undefined) || "";
  cachedConfig = { baseUrl: envBase, token: pyToken };
  return cachedConfig;
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const { baseUrl, token } = await resolveBackend();
  const headers = new Headers(init?.headers);
  if (!headers.has("Content-Type") && init?.body) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("X-TicketBot-Token", token);
  }
  const res = await fetch(`${baseUrl}${path}`, { ...init, headers });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error((data as { error?: string }).error || `HTTP ${res.status}`);
  }
  return data as T;
}

export const api = {
  getHealth: () =>
    requestJson<{ ok: boolean; version: string; current_version: string; mock_default: boolean }>("/api/health"),
  getState: () => requestJson<AppSnapshot>("/api/state"),
  getDevices: () => requestJson<{ devices: DeviceInfo[] }>("/api/devices"),
  getShows: (mock = false) => requestJson<{ shows: ShowItem[] }>(`/api/shows?mock=${mock ? "1" : "0"}`),
  saveShow: (form: Record<string, unknown>, existingPath?: string) =>
    requestJson<{ ok: boolean; path: string }>("/api/shows", {
      method: "POST",
      body: JSON.stringify({ form, existing_path: existingPath || undefined }),
    }),
  deleteShow: (path: string) =>
    requestJson<{ ok: boolean }>("/api/shows", {
      method: "DELETE",
      body: JSON.stringify({ path }),
    }),
  getViewers: () => requestJson<{ viewers: string[] }>("/api/viewers"),
  addViewers: (viewers: string[]) =>
    requestJson<{ viewers: string[] }>("/api/viewers", {
      method: "POST",
      body: JSON.stringify({ viewers }),
    }),
  capturePage: (serial: string, platform: string) =>
    requestJson<{
      platform: string;
      show_name: string;
      keyword: string;
      sale_time: string;
      sessions: string[];
      prices: string[];
      viewers: string[];
    }>("/api/shows/capture-page", {
      method: "POST",
      body: JSON.stringify({ serial, platform }),
    }),
  fetchWeb: (url: string) =>
    requestJson<{
      item_id: string;
      show_name: string;
      keyword: string;
      sale_time: string;
      sessions: string[];
      prices: string[];
      url: string;
    }>("/api/shows/fetch-web", {
      method: "POST",
      body: JSON.stringify({ url }),
    }),
  openPhoneLink: (url: string, serial: string) =>
    requestJson<{
      platform: string;
      show_name: string;
      keyword: string;
      sale_time: string;
      sessions: string[];
      prices: string[];
      viewers: string[];
    }>("/api/shows/open-phone", {
      method: "POST",
      body: JSON.stringify({ url, serial }),
    }),
  captureSku: (serial: string, platform: string) =>
    requestJson<SkuCaptureResult>("/api/shows/capture-sku", {
      method: "POST",
      body: JSON.stringify({ serial, platform }),
    }),
  startRun: (payload: {
    config_path: string;
    mode: "run" | "precheck" | "leak";
    serial: string;
    mock: boolean;
    auto_leak: boolean;
  }) =>
    requestJson<{ ok: boolean }>("/api/run/start", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  stopRun: () => requestJson<{ ok: boolean }>("/api/run/stop", { method: "POST", body: "{}" }),
  confirmHuman: () => requestJson<{ ok: boolean }>("/api/run/confirm-human", { method: "POST", body: "{}" }),
  clearLogs: () => requestJson<{ ok: boolean }>("/api/logs/clear", { method: "POST", body: "{}" }),
  getHistory: () => requestJson<{ runs: HistoryRun[] }>("/api/history"),
  getHistoryLog: (path: string) =>
    requestJson<{ lines: { level: string; text: string }[] }>(
      `/api/history/log?path=${encodeURIComponent(path)}`
    ),
  getUpdateSettings: () => requestJson<UpdateSettingsData>("/api/update/settings"),
  saveUpdateSettings: (s: Omit<UpdateSettingsData, "skipped_version">) =>
    requestJson<UpdateSettingsData>("/api/update/settings", {
      method: "POST",
      body: JSON.stringify(s),
    }),
  checkUpdate: (silent = false) =>
    requestJson<{ ok: boolean }>("/api/update/check", {
      method: "POST",
      body: JSON.stringify({ silent }),
    }),
  downloadUpdate: () => requestJson<{ ok: boolean }>("/api/update/download", { method: "POST", body: "{}" }),
  cancelUpdate: () => requestJson<{ ok: boolean }>("/api/update/cancel", { method: "POST", body: "{}" }),
  skipUpdate: (version?: string) =>
    requestJson<{ ok: boolean }>("/api/update/skip", {
      method: "POST",
      body: JSON.stringify({ version }),
    }),
  dismissBanner: () => requestJson<{ ok: boolean }>("/api/update/dismiss", { method: "POST", body: "{}" }),
  installReadyUpdate: (force = false) =>
    requestJson<{ ok: boolean }>("/api/update/install-ready", {
      method: "POST",
      body: JSON.stringify({ force }),
    }),
  installLocalUpdate: (path: string) =>
    requestJson<{ ok: boolean }>("/api/update/install-local", {
      method: "POST",
      body: JSON.stringify({ path }),
    }),
};

export async function exitTauriApp(): Promise<void> {
  const win = window as unknown as {
    __TAURI_INTERNALS__?: unknown;
    pywebview?: { api?: { exit_app?: () => Promise<void> | void } };
  };
  if (win.__TAURI_INTERNALS__) {
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("exit_app");
      return;
    } catch {
      // ignore
    }
  }
  if (win.pywebview?.api?.exit_app) {
    try {
      await win.pywebview.api.exit_app();
    } catch {
      // ignore
    }
  }
}

export async function pickLocalInstallerFile(): Promise<string | null> {
  const win = window as unknown as {
    pywebview?: { api?: { pick_installer_file?: () => Promise<string> } };
  };
  if (win.pywebview?.api?.pick_installer_file) {
    try {
      const p = await win.pywebview.api.pick_installer_file();
      return p || null;
    } catch {
      return null;
    }
  }
  return null;
}

export function buildScreenshotUrl(path: string): string {
  const base = cachedConfig?.baseUrl || "";
  const token = cachedConfig?.token || "";
  const q = token ? `&token=${encodeURIComponent(token)}` : "";
  return `${base}/api/screenshot?path=${encodeURIComponent(path)}${q}`;
}
export function connectEvents(onState: (snap: AppSnapshot) => void): () => void {
  let es: EventSource | null = null;
  let closed = false;
  let timer: number | null = null;

  const start = async () => {
    if (closed) return;
    const { baseUrl, token } = await resolveBackend();
    const q = token ? `?token=${encodeURIComponent(token)}` : "";
    es = new EventSource(`${baseUrl}/api/events${q}`);
    es.addEventListener("state", (ev) => {
      try {
        const parsed = JSON.parse((ev as MessageEvent).data) as AppSnapshot;
        onState(parsed);
      } catch {
        // ignore malformed frame
      }
    });
    es.onerror = () => {
      es?.close();
      es = null;
      if (!closed) {
        timer = window.setTimeout(start, 1500);
      }
    };
  };

  void start();
  return () => {
    closed = true;
    if (timer !== null) window.clearTimeout(timer);
    es?.close();
  };
}

export function formatBytes(size: number): string {
  if (size <= 0) return "0 B";
  if (size < 1024) return `${size} B`;
  if (size < 1024 ** 2) return `${Math.round(size / 1024)} KB`;
  if (size < 1024 ** 3) return `${(size / 1024 ** 2).toFixed(1)} MB`;
  return `${(size / 1024 ** 3).toFixed(2)} GB`;
}

export function formatSpeed(bps: number): string {
  if (bps <= 0) return "";
  if (bps < 1024) return `${Math.round(bps)} B/s`;
  if (bps < 1024 ** 2) return `${Math.round(bps / 1024)} KB/s`;
  return `${(bps / 1024 ** 2).toFixed(1)} MB/s`;
}

export function formatEta(seconds: number | null): string {
  if (seconds === null || seconds < 0) return "";
  if (seconds < 1) return "即将完成";
  const s = Math.round(seconds);
  if (s < 60) return `剩余约 ${s} 秒`;
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return rem === 0 ? `剩余约 ${m} 分钟` : `剩余约 ${m} 分 ${rem} 秒`;
}
