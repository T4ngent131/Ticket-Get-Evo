import { useEffect, useState } from "react";
import { PlayCircle, RefreshCw } from "lucide-react";
import { api } from "../lib/api";
import { HistoryRun } from "../types/ticket";

interface Props {
  onReplay: (title: string, lines: { level: string; text: string }[]) => void;
}

export function HistoryView({ onReplay }: Props) {
  const [runs, setRuns] = useState<HistoryRun[]>([]);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");

  const load = async () => {
    setLoading(true);
    setErr("");
    try {
      const res = await api.getHistory();
      setRuns(res.runs);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const handleReplay = async (run: HistoryRun) => {
    try {
      const res = await api.getHistoryLog(run.path);
      onReplay(`${run.show} · ${run.stamp_text}`, res.lines);
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  return (
    <div className="flex h-full flex-col gap-4">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-[18px] font-semibold text-[var(--text)]">运行历史</h1>
          <p className="text-[12.5px] text-[var(--text-muted)]">查看 logs/ 下的历史抢票与自检记录，支持一键回放</p>
        </div>
        <button
          type="button"
          onClick={() => void load()}
          className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border)] bg-[var(--card)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--text)] hover:bg-[var(--card-hover)]"
        >
          <RefreshCw className="h-3.5 w-3.5" /> 刷新
        </button>
      </div>

      {err && (
        <div className="rounded-lg border border-[var(--err)] bg-[var(--err-bg)] px-3.5 py-2 text-[12.5px] text-[var(--err)]">
          {err}
        </div>
      )}

      <div className="flex-1 overflow-y-auto rounded-xl border border-[var(--border)] bg-[var(--card)]">
        {loading ? (
          <div className="p-10 text-center text-[13px] text-[var(--text-muted)]">加载中…</div>
        ) : runs.length === 0 ? (
          <div className="p-10 text-center text-[13px] text-[var(--text-faint)]">暂无历史运行记录</div>
        ) : (
          <div className="divide-y divide-[var(--border)]">
            {runs.map((r) => (
              <div key={r.path} className="flex items-center justify-between px-4 py-3 hover:bg-[var(--card-hover)]">
                <div className="min-w-0 pr-4">
                  <div className="flex items-center gap-2">
                    <span
                      className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                        r.is_success
                          ? "bg-[var(--ok-bg)] text-[var(--ok)]"
                          : "bg-[var(--bg-muted)] text-[var(--text-muted)]"
                      }`}
                    >
                      {r.outcome}
                    </span>
                    <span className="truncate text-[13.5px] font-medium text-[var(--text)]">{r.show}</span>
                  </div>
                  <div className="mt-1 text-[12px] text-[var(--text-faint)]">
                    {r.stamp_text} · {r.label} · {r.line_count} 行
                    {r.chain_ms ? ` · 全链路 ${r.chain_ms}ms` : ""}
                  </div>
                  {r.steps && r.steps.length > 0 && (
                    <div className="mt-1.5 flex flex-wrap gap-1.5">
                      {r.steps.map((st, idx) => (
                        <span
                          key={`${st.state}-${idx}`}
                          className={`rounded px-1.5 py-0.5 font-mono text-[10.5px] tabular-nums ${
                            st.ms >= 800
                              ? "bg-[var(--warn-bg)] text-[var(--warn)]"
                              : "bg-[var(--bg-muted)] text-[var(--text-muted)]"
                          }`}
                        >
                          {st.state} {st.ms >= 1000 ? `${(st.ms / 1000).toFixed(1)}s` : `${st.ms}ms`}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => void handleReplay(r)}
                  className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-[var(--border)] px-3 py-1.5 text-[12px] font-medium text-[var(--text)] hover:bg-[var(--bg-muted)]"
                >
                  <PlayCircle className="h-3.5 w-3.5" /> 回放日志
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
