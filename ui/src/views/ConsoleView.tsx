import { useEffect, useMemo, useRef, useState } from "react";
import { Check, Copy, Play, RefreshCw, Search, ShieldCheck, Square, Trash2, Zap } from "lucide-react";
import { api, buildScreenshotUrl } from "../lib/api";
import { AppSnapshot, DeviceInfo, ShowItem } from "../types/ticket";

const TIMELINE_STEPS = [
  { key: "READY", label: "就绪" },
  { key: "WAITING", label: "等待" },
  { key: "BUYING", label: "购票" },
  { key: "SELECT_SESSION", label: "场次" },
  { key: "SELECT_PRICE", label: "票档" },
  { key: "CONFIRM", label: "数量" },
  { key: "SELECT_VIEWER", label: "观演" },
  { key: "SUBMIT", label: "提交" },
  { key: "SUCCESS", label: "付款" },
];

const STATE_LABEL: Record<string, string> = {
  IDLE: "待机",
  READY: "确认详情页",
  WAITING: "等待开票",
  BUYING: "点击购票",
  SELECT_SESSION: "选场次",
  SELECT_PRICE: "选票档",
  CONFIRM: "选数量",
  SELECT_VIEWER: "勾观演人",
  SUBMIT: "提交订单",
  SUCCESS: "已到付款页",
  LEAK: "捡漏中",
};

interface Props {
  snapshot: AppSnapshot;
  shows: ShowItem[];
  devices: DeviceInfo[];
  selectedShowPath: string;
  onSelectShow: (path: string) => void;
  selectedSerial: string;
  onSelectSerial: (serial: string) => void;
  onRefreshDevices: () => void;
  mockMode: boolean;
  replayData: { title: string; lines: { level: string; text: string }[] } | null;
  onExitReplay: () => void;
}

export function ConsoleView({
  snapshot,
  shows,
  devices,
  selectedShowPath,
  onSelectShow,
  selectedSerial,
  onSelectSerial,
  onRefreshDevices,
  mockMode,
  replayData,
  onExitReplay,
}: Props) {
  const [autoLeak, setAutoLeak] = useState(() => localStorage.getItem("tg_auto_leak") === "1");
  const [logFilter, setLogFilter] = useState<"all" | "key" | "warn">("all");
  const [searchText, setSearchText] = useState("");
  const [copied, setCopied] = useState(false);
  const [countdownText, setCountdownText] = useState("--:--:--");
  const [errBanner, setErrBanner] = useState("");
  const logEndRef = useRef<HTMLDivElement | null>(null);

  const activeShow = useMemo(
    () => shows.find((s) => s.path === selectedShowPath) || shows[0] || null,
    [shows, selectedShowPath]
  );

  useEffect(() => {
    localStorage.setItem("tg_auto_leak", autoLeak ? "1" : "0");
  }, [autoLeak]);

  useEffect(() => {
    if (snapshot.run.running) {
      const s = Math.max(0, Math.floor(snapshot.run.elapsed_s));
      const h = String(Math.floor(s / 3600)).padStart(2, "0");
      const m = String(Math.floor((s % 3600) / 60)).padStart(2, "0");
      const sec = String(s % 60).padStart(2, "0");
      setCountdownText(`${h}:${m}:${sec}`);
      return;
    }
    if (!activeShow?.sale_time) {
      setCountdownText("--:--:--");
      return;
    }
    const update = () => {
      const target = new Date(activeShow.sale_time.replace(" ", "T")).getTime();
      if (Number.isNaN(target)) {
        setCountdownText("--:--:--");
        return;
      }
      const nowCalibrated = Date.now() + (snapshot.run.ntp_offset_s ?? 0) * 1000;
      const diff = Math.floor((target - nowCalibrated) / 1000);
      if (diff <= 0) {
        setCountdownText("00:00:00");
        return;
      }
      const h = String(Math.floor(diff / 3600)).padStart(2, "0");
      const m = String(Math.floor((diff % 3600) / 60)).padStart(2, "0");
      const sec = String(diff % 60).padStart(2, "0");
      setCountdownText(`${h}:${m}:${sec}`);
    };
    update();
    const t = window.setInterval(update, 1000);
    return () => window.clearInterval(t);
  }, [activeShow, snapshot.run.running, snapshot.run.elapsed_s, snapshot.run.ntp_offset_s]);

  useEffect(() => {
    logEndRef.current?.scrollIntoView({ behavior: "auto" });
  }, [snapshot.logs.version]);

  const startMode = async (mode: "run" | "precheck" | "leak") => {
    if (!activeShow) {
      setErrBanner("请先在「场次库」创建一个抢票场次");
      return;
    }
    setErrBanner("");
    try {
      await api.startRun({
        config_path: activeShow.path,
        mode,
        serial: selectedSerial,
        mock: mockMode,
        auto_leak: autoLeak,
      });
    } catch (e) {
      setErrBanner((e as Error).message);
    }
  };

  const stepMap = useMemo(() => {
    const m = new Map<string, { ms: number; detail: string }>();
    for (const st of snapshot.run.steps) {
      m.set(st.state, { ms: st.ms, detail: st.detail });
    }
    return m;
  }, [snapshot.run.steps]);

  const filteredLogs = useMemo(() => {
    const q = searchText.trim().toLowerCase();
    if (replayData) {
      return replayData.lines
        .filter((l) => {
          if (logFilter === "key" && !["RESULT", "WARNING", "ERROR"].includes(l.level)) return false;
          if (logFilter === "warn" && !["WARNING", "ERROR"].includes(l.level)) return false;
          if (q && !l.text.toLowerCase().includes(q)) return false;
          return true;
        })
        .map((l, i) => ({ seq: i, ts: "", level: l.level, module: "", message: l.text }));
    }
    return snapshot.logs.items.filter((l) => {
      if (logFilter === "key" && !["RESULT", "WARNING", "ERROR"].includes(l.level)) return false;
      if (logFilter === "warn" && !["WARNING", "ERROR"].includes(l.level)) return false;
      if (q && !`${l.message} ${l.module}`.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [snapshot.logs.items, replayData, logFilter, searchText]);

  const handleCopyLogs = async () => {
    const text = filteredLogs.map((l) => (l.ts ? `[${l.ts}] [${l.level}] ${l.message}` : l.message)).join("\n");
    await navigator.clipboard.writeText(text);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  };

  const levelColor = (lv: string) => {
    if (lv === "ERROR") return "text-[var(--err)]";
    if (lv === "WARNING") return "text-[var(--warn)]";
    if (lv === "RESULT") return "text-[var(--ok)] font-semibold";
    if (lv === "DEBUG") return "text-[var(--text-faint)]";
    return "text-[var(--text)]";
  };

  return (
    <div className="flex h-full flex-col gap-3">
      {/* 人工接管横幅 */}
      {snapshot.run.waiting_for_human && (
        <div className="flex items-center justify-between rounded-lg border border-[var(--warn)] bg-[var(--warn-bg)] px-4 py-3">
          <div>
            <div className="text-[14px] font-semibold text-[var(--text)]">
              {snapshot.run.takeover_reason === "payment" ? "已到付款页，请立刻在手机上付款" : "需要人工处理当前手机页面"}
            </div>
            <div className="text-[12px] text-[var(--text-muted)]">在手机上操作完成后点击右侧按钮或按 Enter 继续</div>
          </div>
          <button
            type="button"
            onClick={() => void api.confirmHuman()}
            className="rounded-md bg-[var(--accent)] px-4 py-1.5 text-[13px] font-medium text-[var(--accent-fg)] hover:bg-[var(--accent-hover)]"
          >
            我已处理，继续 (Enter)
          </button>
        </div>
      )}
      {snapshot.run.waiting_for_human && snapshot.run.takeover_screenshot && (
        <div className="flex items-center gap-3 rounded-lg border border-[var(--border)] bg-[var(--card)] px-4 py-2">
          <img
            src={buildScreenshotUrl(snapshot.run.takeover_screenshot)}
            alt="接管现场截图"
            className="h-16 w-auto rounded border border-[var(--border)] object-contain"
          />
          <div className="text-[12px] text-[var(--text-muted)]">
            最新接管现场截图：{snapshot.run.takeover_screenshot}
          </div>
        </div>
      )}

      {/* 顶部控制条 */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--card)] px-4 py-3">
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={activeShow?.path || ""}
            onChange={(e) => onSelectShow(e.target.value)}
            disabled={snapshot.run.running}
            className="max-w-xs rounded-md border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 text-[13px] font-medium text-[var(--text)] outline-none"
          >
            {shows.length === 0 && <option value="">暂无场次（请先新建）</option>}
            {shows.map((s) => (
              <option key={s.path} value={s.path}>
                {s.display_name}
              </option>
            ))}
          </select>

          {!mockMode && (
            <div className="flex items-center gap-1">
              <select
                value={selectedSerial}
                onChange={(e) => onSelectSerial(e.target.value)}
                disabled={snapshot.run.running}
                className="rounded-md border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 text-[12.5px] text-[var(--text)] outline-none"
              >
                <option value="">自动选择设备</option>
                {devices.map((d) => (
                  <option key={d.serial} value={d.serial}>
                    {d.display_name}
                  </option>
                ))}
              </select>
              <button
                type="button"
                onClick={onRefreshDevices}
                title="刷新设备"
                className="rounded-md border border-[var(--border)] p-1.5 text-[var(--text-muted)] hover:bg-[var(--bg-muted)]"
              >
                <RefreshCw className="h-3.5 w-3.5" />
              </button>
            </div>
          )}

          <label className="ml-1 flex cursor-pointer items-center gap-1.5 text-[12px] text-[var(--text-muted)]">
            <input type="checkbox" checked={autoLeak} onChange={(e) => setAutoLeak(e.target.checked)} />
            售罄自动捡漏
          </label>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={snapshot.run.running}
            onClick={() => void startMode("precheck")}
            className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--text)] hover:bg-[var(--bg-muted)] disabled:opacity-45"
          >
            <ShieldCheck className="h-3.5 w-3.5" /> 仅自检
          </button>
          <button
            type="button"
            disabled={snapshot.run.running}
            onClick={() => void startMode("leak")}
            className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--text)] hover:bg-[var(--bg-muted)] disabled:opacity-45"
          >
            <Zap className="h-3.5 w-3.5" /> 捡漏
          </button>
          {snapshot.run.running ? (
            <button
              type="button"
              onClick={() => void api.stopRun()}
              className="inline-flex items-center gap-1.5 rounded-md bg-[var(--err)] px-3.5 py-1.5 text-[12.5px] font-medium text-white"
            >
              <Square className="h-3.5 w-3.5 fill-current" /> 停止 (Esc)
            </button>
          ) : (
            <button
              type="button"
              onClick={() => void startMode("run")}
              className="inline-flex items-center gap-1.5 rounded-md bg-[var(--accent)] px-4 py-1.5 text-[12.5px] font-medium text-[var(--accent-fg)] hover:bg-[var(--accent-hover)]"
            >
              <Play className="h-3.5 w-3.5 fill-current" /> 启动抢票
            </button>
          )}
        </div>
      </div>

      {errBanner && (
        <div className="rounded-lg border border-[var(--err)] bg-[var(--err-bg)] px-3.5 py-2 text-[12.5px] text-[var(--err)]">
          {errBanner}
        </div>
      )}

      {/* 状态 + 倒计时 + 时间轴卡片 */}
      <div className="rounded-xl border border-[var(--border)] bg-[var(--card)] px-5 py-4">
        <div className="flex items-start justify-between">
          <div>
            <div className="flex items-center gap-2.5">
              <span className="text-[18px] font-semibold text-[var(--text)]">
                {STATE_LABEL[snapshot.run.state] || snapshot.run.state || "待机"}
              </span>
              {snapshot.run.chain_ms > 0 && (
                <span className="rounded-full bg-[var(--ok-bg)] px-2 py-0.5 text-[11px] font-semibold text-[var(--ok)] tabular-nums">
                  全链路 {snapshot.run.chain_ms}ms
                </span>
              )}
              {snapshot.run.scrcpy_ready && (
                <span className="rounded-full bg-[var(--ok-bg)] px-2 py-0.5 text-[11px] font-medium text-[var(--ok)]">
                  scrcpy 就绪
                </span>
              )}
              {snapshot.run.ntp_offset_s !== null && (
                <span
                  className={`rounded-full px-2 py-0.5 text-[11px] font-medium tabular-nums ${
                    Math.abs(snapshot.run.ntp_offset_s) >= 1.0
                      ? "bg-[var(--warn-bg)] text-[var(--warn)]"
                      : "bg-[var(--bg-muted)] text-[var(--text-muted)]"
                  }`}
                >
                  NTP {snapshot.run.ntp_offset_s >= 0 ? "+" : ""}
                  {snapshot.run.ntp_offset_s.toFixed(2)}s
                </span>
              )}
            </div>
            <p className="mt-0.5 text-[12.5px] text-[var(--text-muted)]">
              {snapshot.run.message ||
                (activeShow
                  ? `${activeShow.platform} · 张数 ${activeShow.quantity} · 观演人 ${activeShow.viewers.join("、") || "未填"}`
                  : "选择场次后点击「启动抢票」")}
            </p>
          </div>
          <div className="text-right">
            <div className="text-[11px] text-[var(--text-faint)]">
              {snapshot.run.running ? "已用时" : "距离开票"}
            </div>
            <div className="font-mono text-[26px] font-bold leading-tight text-[var(--text)] tabular-nums">
              {countdownText}
            </div>
          </div>
        </div>

        {/* 横向时间轴 */}
        <div className="mt-4 grid grid-cols-9 gap-1">
          {TIMELINE_STEPS.map((step) => {
            const done = stepMap.get(step.key);
            const isCurrent = snapshot.run.running && snapshot.run.state === step.key;
            const ms = done?.ms ?? 0;
            const msText = done ? (ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${ms}ms`) : "--";
            return (
              <div key={step.key} className="flex flex-col items-center">
                <div className="flex w-full items-center">
                  <div className="h-[1px] flex-1 bg-[var(--border)]" />
                  <div
                    className={`h-2.5 w-2.5 rounded-full transition-all ${
                      isCurrent
                        ? "scale-125 bg-[var(--accent)] ring-4 ring-[var(--border)]"
                        : done
                          ? "bg-[var(--ok)]"
                          : "bg-[var(--border-strong)]"
                    }`}
                  />
                  <div className="h-[1px] flex-1 bg-[var(--border)]" />
                </div>
                <span
                  className={`mt-1.5 text-[11.5px] ${
                    isCurrent || done ? "font-medium text-[var(--text)]" : "text-[var(--text-faint)]"
                  }`}
                >
                  {step.label}
                </span>
                <span
                  className={`font-mono text-[10.5px] tabular-nums ${
                    done ? (ms >= 800 ? "text-[var(--warn)]" : "text-[var(--ok)]") : "text-[var(--text-faint)]"
                  }`}
                >
                  {msText}
                </span>
              </div>
            );
          })}
        </div>
      </div>

      {/* 实时日志 / 历史回放 */}
      <div className="flex min-h-0 flex-1 flex-col rounded-xl border border-[var(--border)] bg-[var(--card)]">
        <div className="flex items-center justify-between border-b border-[var(--border)] px-4 py-2.5">
          <div className="flex items-center gap-2">
            <span className="text-[13px] font-semibold text-[var(--text)]">
              {replayData ? `历史回放 · ${replayData.title}` : "运行日志"}
            </span>
            {replayData && (
              <button
                type="button"
                onClick={onExitReplay}
                className="rounded-md bg-[var(--info-bg)] px-2 py-0.5 text-[11.5px] font-medium text-[var(--info)]"
              >
                返回实时
              </button>
            )}
          </div>

          <div className="flex items-center gap-2">
            <div className="flex rounded-md border border-[var(--border)] bg-[var(--bg)] p-0.5 text-[11.5px]">
              {(
                [
                  ["all", "全部"],
                  ["key", "关键"],
                  ["warn", "告警"],
                ] as const
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  onClick={() => setLogFilter(id)}
                  className={`rounded px-2 py-0.5 font-medium ${
                    logFilter === id ? "bg-[var(--card)] text-[var(--text)] shadow-2xs" : "text-[var(--text-muted)]"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
            <div className="relative">
              <Search className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-faint)]" />
              <input
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                placeholder="过滤日志…"
                className="w-36 rounded-md border border-[var(--border)] bg-[var(--bg)] py-1 pl-7 pr-2 text-[12px] text-[var(--text)] outline-none"
              />
            </div>
            <button
              type="button"
              onClick={() => void handleCopyLogs()}
              className="inline-flex items-center gap-1 rounded-md border border-[var(--border)] px-2 py-1 text-[11.5px] text-[var(--text-muted)] hover:bg-[var(--bg-muted)]"
            >
              {copied ? <Check className="h-3 w-3 text-[var(--ok)]" /> : <Copy className="h-3 w-3" />}
              {copied ? "已复制" : "复制"}
            </button>
            {!replayData && (
              <button
                type="button"
                onClick={() => void api.clearLogs()}
                className="inline-flex items-center gap-1 rounded-md border border-[var(--border)] px-2 py-1 text-[11.5px] text-[var(--text-muted)] hover:bg-[var(--bg-muted)]"
              >
                <Trash2 className="h-3 w-3" /> 清空
              </button>
            )}
          </div>
        </div>

        <div className="flex-1 overflow-y-auto px-4 py-2.5 font-mono text-[12px] leading-5">
          {filteredLogs.length === 0 ? (
            <div className="py-10 text-center font-sans text-[12.5px] text-[var(--text-faint)]">
              暂无日志输出，点击「启动抢票」或「仅自检」开始。
            </div>
          ) : (
            filteredLogs.map((line) => (
              <div key={line.seq} className={`whitespace-pre-wrap break-all ${levelColor(line.level)}`}>
                {line.ts ? <span className="mr-2 text-[var(--text-faint)]">[{line.ts}]</span> : null}
                {line.message}
              </div>
            ))
          )}
          <div ref={logEndRef} />
        </div>
      </div>
    </div>
  );
}
