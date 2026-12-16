export interface StepTiming {
  state: string;
  ms: number;
  detail: string;
}

export interface LogItem {
  seq: number;
  ts: string;
  level: string;
  module: string;
  message: string;
}

export interface ReleaseInfo {
  version: string;
  tag_name: string;
  notes: string;
  asset_name: string;
  download_url: string;
  sha256_url: string;
  size_bytes: number;
  html_url: string;
}

export interface UpdateSnapshot {
  phase: "idle" | "checking" | "update_available" | "up_to_date" | "not_configured" | "downloading" | "verifying" | "ready" | "error";
  current_version: string;
  message: string;
  downloaded_bytes: number;
  total_bytes: number;
  speed_bps: number;
  eta_s: number | null;
  progress_ratio: number;
  should_show_banner: boolean;
  banner_dismissed: boolean;
  skipped_version: string;
  installer_path: string;
  release: ReleaseInfo | null;
}

export interface RunSnapshot {
  phase: string;
  state: string;
  running: boolean;
  finished: boolean;
  exit_code: number | null;
  message: string;
  elapsed_s: number;
  state_elapsed_ms: number;
  steps: StepTiming[];
  risk_count: number;
  attempts: number;
  chain_ms: number;
  takeover_reason: string | null;
  waiting_for_human: boolean;
  ntp_offset_s: number | null;
  scrcpy_ready: boolean;
  takeover_screenshot: string;
}

export interface AppSnapshot {
  version: string;
  selected_serial: string;
  current_config_path: string;
  auto_leak: boolean;
  run: RunSnapshot;
  logs: {
    version: number;
    items: LogItem[];
  };
  update: UpdateSnapshot;
}

export interface DeviceInfo {
  serial: string;
  state: string;
  model: string;
  display_name: string;
  short_label: string;
  online: boolean;
}

export interface ShowItem {
  path: string;
  name: string;
  display_name: string;
  platform: string;
  sale_time: string;
  item_id?: string;
  sessions: string[];
  prices: string[];
  session_indices: number[];
  price_indices: number[];
  viewers: string[];
  quantity: number;
  fallback: boolean;
  form: Record<string, unknown>;
}

export interface HistoryRun {
  path: string;
  show: string;
  stamp_text: string;
  label: string;
  outcome: string;
  line_count: number;
  is_success: boolean;
  steps?: { state: string; ms: number }[];
  chain_ms?: number;
}

export interface SkuBox {
  index: number;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  text: string;
  enabled: boolean;
  available: boolean | null;
}

export interface SkuCaptureResult {
  image: string;
  width: number;
  height: number;
  sessions: SkuBox[];
  prices: SkuBox[];
}

export interface UpdateSettingsData {
  github_repo: string;
  mirror_prefix: string;
  auto_check: boolean;
  skipped_version: string;
}
