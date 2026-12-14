import { useEffect, useState } from "react";
import { CheckCircle2, ChevronDown, ChevronRight, ExternalLink, RefreshCw } from "lucide-react";
import { api, exitTauriApp, formatBytes, formatEta, formatSpeed, pickLocalInstallerFile } from "../lib/api";
import { UpdateSnapshot } from "../types/ticket";
import { MarkdownNotes } from "../components/MarkdownNotes";

interface Props {
  update: UpdateSnapshot;
  isRunning: boolean;
}

const STAGES = ["下载安装包", "SHA256 校验", "重启安装"];

export function SettingsUpdateView({ update, isRunning }: Props) {
  const [repo, setRepo] = useState("");
  const [mirror, setMirror] = useState("");
  const [autoCheck, setAutoCheck] = useState(true);
  const [drawerOpen, setDrawerOpen] = useState(update.phase === "not_configured");
  const [localPath, setLocalPath] = useState("");
  const [msg, setMsg] = useState("");

  useEffect(() => {
    api
      .getUpdateSettings()
      .then((s) => {
        setRepo(s.github_repo);
        setMirror(s.mirror_prefix);
        setAutoCheck(s.auto_check);
      })
      .catch(() => {});
  }, []);

  const handleSaveSettings = async () => {
    setMsg("");
    try {
      await api.saveUpdateSettings({ github_repo: repo, mirror_prefix: mirror, auto_check: autoCheck });
      setMsg("更新设置已保存");
    } catch (e) {
      setMsg((e as Error).message);
    }
  };

  const handleRestartInstall = async () => {
    if (isRunning && !window.confirm("当前正在执行抢票或倒计时任务，立即重启安装会中断任务。确认要停止并立即升级吗？")) {
      return;
    }
    try {
      await api.installReadyUpdate(true);
      await exitTauriApp();
    } catch (e) {
      setMsg((e as Error).message);
    }
  };

  const handleLocalInstall = async () => {
    if (!localPath.trim()) return;
    try {
      await api.installLocalUpdate(localPath.trim());
      await exitTauriApp();
    } catch (e) {
      setMsg((e as Error).message);
    }
  };

  const stageIdx = update.phase === "verifying" ? 1 : update.phase === "ready" ? 2 : 0;

  return (
    <div className="flex h-full flex-col gap-3 overflow-y-auto pr-1">
      {/* 顶部版本卡片 */}
      <div className="flex items-start justify-between rounded-xl border border-[var(--border)] bg-[var(--card)] p-4">
        <div>
          <h1 className="text-[16px] font-semibold text-[var(--text)]">Ticket-Get 软件更新</h1>
          <div className="mt-1 flex items-center gap-3 text-[13px] text-[var(--text-muted)]">
            <span>
              {update.release && ["update_available", "downloading", "verifying", "ready"].includes(update.phase)
                ? `v${update.current_version} → v${update.release.version}${
                    update.release.size_bytes > 0 ? ` · ${formatBytes(update.release.size_bytes)}` : ""
                  }`
                : `当前 v${update.current_version}`}
            </span>
            {update.release?.html_url && (
              <a
                href={update.release.html_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-[12px] text-[var(--info)] hover:underline"
              >
                GitHub Release <ExternalLink className="h-3 w-3" />
              </a>
            )}
          </div>
          <p className="mt-1 text-[12px] text-[var(--text-muted)]">{msg || update.message || "就绪"}</p>
        </div>

        <span className="rounded-full bg-[var(--bg-muted)] px-2.5 py-1 text-[11.5px] font-semibold text-[var(--text)]">
          {update.phase === "update_available"
            ? "有新版本"
            : update.phase === "downloading"
              ? "下载中"
              : update.phase === "verifying"
                ? "校验中"
                : update.phase === "ready"
                  ? "已就绪"
                  : update.phase === "checking"
                    ? "检查中"
                    : "已是最新"}
        </span>
      </div>

      {/* 更新内容富文本 */}
      <div className="flex min-h-[180px] flex-1 flex-col rounded-xl border border-[var(--border)] bg-[var(--card)]">
        <div className="border-b border-[var(--border)] px-4 py-2 text-[11.5px] font-semibold text-[var(--text-faint)]">
          更新内容
        </div>
        <div className="flex-1 overflow-y-auto px-4 py-3">
          <MarkdownNotes markdown={update.release?.notes || "暂无新版本信息。"} />
        </div>
      </div>

      {/* 三段式下载进度卡片 */}
      {["downloading", "verifying", "ready"].includes(update.phase) && (
        <div className="rounded-xl border border-[var(--border)] bg-[var(--card)] p-4">
          <div className="mb-3 grid grid-cols-3 gap-2">
            {STAGES.map((label, idx) => {
              const done = idx < stageIdx;
              const active = idx === stageIdx;
              return (
                <div key={label} className="flex items-center gap-2 text-[12px]">
                  {done ? (
                    <CheckCircle2 className="h-4 w-4 text-[var(--ok)]" />
                  ) : (
                    <span
                      className={`h-3 w-3 rounded-full ${
                        active ? "bg-[var(--accent)] ring-4 ring-[var(--border)]" : "bg-[var(--border-strong)]"
                      }`}
                    />
                  )}
                  <span className={active || done ? "font-medium text-[var(--text)]" : "text-[var(--text-faint)]"}>
                    {label}
                  </span>
                </div>
              );
            })}
          </div>
          <div className="h-2 w-full overflow-hidden rounded-full bg-[var(--bg-muted)]">
            <div
              className={`h-full transition-all duration-150 ${
                update.phase === "ready"
                  ? "bg-[var(--ok)]"
                  : update.phase === "verifying"
                    ? "bg-[var(--warn)]"
                    : "bg-[var(--accent)]"
              }`}
              style={{ width: `${Math.max(4, Math.round(update.progress_ratio * 100))}%` }}
            />
          </div>
          <div className="mt-2 flex items-center justify-between text-[12px] text-[var(--text-muted)]">
            <span>
              {update.phase === "downloading"
                ? `${formatBytes(update.downloaded_bytes)}${
                    update.total_bytes > 0 ? ` / ${formatBytes(update.total_bytes)} · ${Math.round(update.progress_ratio * 100)}%` : ""
                  }`
                : update.phase === "verifying"
                  ? "正在核对 SHA256 摘要…"
                  : "安装包校验通过，可立即重启安装"}
            </span>
            <span>
              {[formatSpeed(update.speed_bps), formatEta(update.eta_s)].filter(Boolean).join(" · ")}
            </span>
          </div>
        </div>
      )}

      {/* 主操作栏 */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          {update.phase === "update_available" && (
            <button
              type="button"
              onClick={() => void api.skipUpdate(update.release?.version)}
              className="rounded-md border border-[var(--border)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--text-muted)] hover:bg-[var(--bg-muted)]"
            >
              跳过此版本
            </button>
          )}
          {update.phase === "downloading" ? (
            <button
              type="button"
              onClick={() => void api.cancelUpdate()}
              className="rounded-md border border-[var(--border)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--text-muted)] hover:bg-[var(--bg-muted)]"
            >
              取消下载
            </button>
          ) : (
            <button
              type="button"
              disabled={update.phase === "checking" || update.phase === "verifying"}
              onClick={() => void api.checkUpdate(false)}
              className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--text)] hover:bg-[var(--bg-muted)] disabled:opacity-45"
            >
              <RefreshCw className="h-3.5 w-3.5" /> 重新检查
            </button>
          )}
        </div>

        <div>
          {update.phase === "update_available" && (
            <button
              type="button"
              onClick={() => void api.downloadUpdate()}
              className="rounded-md bg-[var(--accent)] px-4 py-1.5 text-[13px] font-medium text-[var(--accent-fg)] hover:bg-[var(--accent-hover)]"
            >
              立即更新
            </button>
          )}
          {update.phase === "ready" && (
            <button
              type="button"
              onClick={() => void handleRestartInstall()}
              className="rounded-md bg-[var(--accent)] px-4 py-1.5 text-[13px] font-medium text-[var(--accent-fg)] hover:bg-[var(--accent-hover)]"
            >
              重启并安装
            </button>
          )}
        </div>
      </div>

      {/* 可折叠高级设置与本地升级 */}
      <div className="pt-1">
        <button
          type="button"
          onClick={() => setDrawerOpen((v) => !v)}
          className="flex items-center gap-1 text-[12px] font-semibold text-[var(--text-muted)] hover:text-[var(--text)]"
        >
          {drawerOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
          更新设置与本地升级
        </button>
        {drawerOpen && (
          <div className="mt-2 space-y-3 rounded-xl border border-[var(--border)] bg-[var(--card)] p-4">
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="mb-1 block text-[11.5px] text-[var(--text-muted)]">GitHub 仓库（owner/repo）</label>
                <input
                  value={repo}
                  onChange={(e) => setRepo(e.target.value)}
                  className="w-full rounded-md border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 text-[12.5px] text-[var(--text)]"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11.5px] text-[var(--text-muted)]">国内加速镜像前缀（可选）</label>
                <input
                  value={mirror}
                  onChange={(e) => setMirror(e.target.value)}
                  placeholder="https://gh-proxy.com/"
                  className="w-full rounded-md border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 text-[12.5px] text-[var(--text)]"
                />
              </div>
            </div>
            <div className="flex items-center justify-between">
              <label className="flex items-center gap-2 text-[12.5px] text-[var(--text)]">
                <input type="checkbox" checked={autoCheck} onChange={(e) => setAutoCheck(e.target.checked)} />
                启动时自动检查更新
              </label>
              <button
                type="button"
                onClick={() => void handleSaveSettings()}
                className="rounded-md bg-[var(--accent)] px-3 py-1 text-[12px] font-medium text-[var(--accent-fg)]"
              >
                保存设置
              </button>
            </div>
            <div className="flex items-center gap-2 border-t border-[var(--border)] pt-3">
              <input
                value={localPath}
                onChange={(e) => setLocalPath(e.target.value)}
                placeholder="输入或选择本地 TicketBot-Setup-*.exe…"
                className="flex-1 rounded-md border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 text-[12px] text-[var(--text)]"
              />
              <button
                type="button"
                onClick={async () => {
                  const picked = await pickLocalInstallerFile();
                  if (picked) setLocalPath(picked);
                }}
                className="rounded-md border border-[var(--border)] px-2.5 py-1.5 text-[12px] font-medium text-[var(--text-muted)] hover:bg-[var(--bg-muted)]"
              >
                浏览…
              </button>
              <button
                type="button"
                onClick={() => void handleLocalInstall()}
                className="rounded-md border border-[var(--border)] px-3 py-1.5 text-[12px] font-medium text-[var(--text)] hover:bg-[var(--bg-muted)]"
              >
                本地安装升级
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
