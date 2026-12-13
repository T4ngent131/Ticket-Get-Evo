import { X } from "lucide-react";
import { UpdateSnapshot } from "../types/ticket";
import { formatBytes, formatEta, formatSpeed } from "../lib/api";

interface Props {
  update: UpdateSnapshot;
  isRunning: boolean;
  onOpen: () => void;
  onDownload: () => void;
  onCancel: () => void;
  onRestart: () => void;
  onDismiss: () => void;
}

export function UpdateBanner({
  update,
  onOpen,
  onDownload,
  onCancel,
  onRestart,
  onDismiss,
}: Props) {
  if (!update.should_show_banner || !update.release) return null;

  const ver = update.release.version;
  const pct = update.total_bytes > 0 ? Math.round(update.progress_ratio * 100) : 0;

  let badgeText = "新版本";
  let badgeStyle = "bg-[var(--info-bg)] text-[var(--info)]";
  let stripeColor = "bg-[var(--info)]";
  let title = `发现新版本 v${ver}${update.release.size_bytes > 0 ? ` · ${formatBytes(update.release.size_bytes)}` : ""}`;

  if (update.phase === "downloading") {
    badgeText = "下载中";
    const parts = [`正在后台下载 v${ver}`, update.total_bytes > 0 ? `${pct}%` : formatBytes(update.downloaded_bytes)];
    const spd = formatSpeed(update.speed_bps);
    const eta = formatEta(update.eta_s);
    if (spd) parts.push(spd);
    if (eta) parts.push(eta);
    title = parts.join(" · ");
  } else if (update.phase === "verifying") {
    badgeText = "校验中";
    badgeStyle = "bg-[var(--warn-bg)] text-[var(--warn)]";
    stripeColor = "bg-[var(--warn)]";
    title = `v${ver} 下载完成，正在校验 SHA256…`;
  } else if (update.phase === "ready") {
    badgeText = "已就绪";
    badgeStyle = "bg-[var(--ok-bg)] text-[var(--ok)]";
    stripeColor = "bg-[var(--ok)]";
    title = `v${ver} 已下载并校验完成，可随时重启安装`;
  }

  return (
    <div className="relative mb-3 flex items-center justify-between overflow-hidden rounded-lg border border-[var(--border)] bg-[var(--card)] px-4 py-2.5 shadow-xs transition-all">
      <div className={`absolute inset-y-0 left-0 w-1 ${stripeColor}`} />
      <div className="min-w-0 flex-1 pl-2 pr-4">
        <div className="flex items-center gap-2.5">
          <span className={`inline-flex shrink-0 items-center rounded-full px-2 py-0.5 text-[11px] font-semibold ${badgeStyle}`}>
            {badgeText}
          </span>
          <span className="truncate text-[13px] font-medium text-[var(--text)]">{title}</span>
        </div>
        {(update.phase === "downloading" || update.phase === "verifying") && (
          <div className="mt-2 h-1 w-full overflow-hidden rounded-full bg-[var(--bg-muted)]">
            <div
              className={`h-full transition-all duration-150 ${
                update.phase === "verifying" ? "bg-[var(--warn)]" : "bg-[var(--accent)]"
              }`}
              style={{ width: `${Math.max(4, Math.round(update.progress_ratio * 100))}%` }}
            />
          </div>
        )}
      </div>

      <div className="flex shrink-0 items-center gap-2">
        <button
          type="button"
          onClick={onOpen}
          className="rounded-md border border-[var(--border)] bg-transparent px-2.5 py-1 text-[12px] font-medium text-[var(--text)] hover:bg-[var(--card-hover)]"
        >
          {update.phase === "update_available" ? "查看更新" : update.phase === "ready" ? "查看详情" : "查看进度"}
        </button>
        {update.phase === "update_available" && (
          <>
            <button
              type="button"
              onClick={onDownload}
              className="rounded-md bg-[var(--accent)] px-3 py-1 text-[12px] font-medium text-[var(--accent-fg)] hover:bg-[var(--accent-hover)]"
            >
              后台下载
            </button>
            <button
              type="button"
              onClick={onDismiss}
              aria-label="关闭提示"
              className="rounded-md p-1 text-[var(--text-faint)] hover:bg-[var(--bg-muted)] hover:text-[var(--text)]"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </>
        )}
        {update.phase === "downloading" && (
          <button
            type="button"
            onClick={onCancel}
            className="rounded-md border border-[var(--border)] px-2.5 py-1 text-[12px] font-medium text-[var(--text-muted)] hover:bg-[var(--bg-muted)]"
          >
            取消
          </button>
        )}
        {update.phase === "ready" && (
          <button
            type="button"
            onClick={onRestart}
            className="rounded-md bg-[var(--accent)] px-3 py-1 text-[12px] font-medium text-[var(--accent-fg)] hover:bg-[var(--accent-hover)]"
          >
            重启并安装
          </button>
        )}
      </div>
    </div>
  );
}
