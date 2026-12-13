import { useState } from "react";
import { Calendar, Edit3, Plus, Trash2, Users } from "lucide-react";
import { api } from "../lib/api";
import { ShowItem } from "../types/ticket";
import { ShowEditorDrawer } from "../components/ShowEditorDrawer";

interface Props {
  shows: ShowItem[];
  selectedShowPath: string;
  serial: string;
  onSelectShow: (path: string) => void;
  onRefreshShows: (selectPath?: string) => void;
}

export function ShowsView({ shows, selectedShowPath, serial, onSelectShow, onRefreshShows }: Props) {
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [editing, setEditing] = useState<ShowItem | null>(null);

  const handleDelete = async (show: ShowItem) => {
    if (!window.confirm(`确定删除场次「${show.display_name}」吗？`)) return;
    await api.deleteShow(show.path);
    onRefreshShows();
  };

  return (
    <div className="flex h-full flex-col gap-4">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-[18px] font-semibold text-[var(--text)]">场次库</h1>
          <p className="text-[12.5px] text-[var(--text-muted)]">管理所有演出配置，支持链接拉取、真机抓取与零 OCR 格子点选</p>
        </div>
        <button
          type="button"
          onClick={() => {
            setEditing(null);
            setDrawerOpen(true);
          }}
          className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--accent)] px-3.5 py-2 text-[13px] font-medium text-[var(--accent-fg)] hover:bg-[var(--accent-hover)]"
        >
          <Plus className="h-4 w-4" /> 新建场次 (Ctrl+N)
        </button>
      </div>

      {shows.length === 0 ? (
        <div className="flex flex-1 flex-col items-center justify-center rounded-xl border border-dashed border-[var(--border-strong)] bg-[var(--card)] p-10 text-center">
          <p className="text-[14px] font-medium text-[var(--text)]">还没有保存任何场次</p>
          <p className="mt-1 text-[12.5px] text-[var(--text-muted)]">点击右上角「新建场次」，粘贴大麦链接或直接从手机抓屏创建</p>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-3 overflow-y-auto md:grid-cols-2">
          {shows.map((show) => {
            const isActive = show.path === selectedShowPath;
            return (
              <div
                key={show.path}
                className={`flex flex-col justify-between rounded-xl border bg-[var(--card)] p-4 transition-all ${
                  isActive ? "border-[var(--accent)] ring-1 ring-[var(--accent)]" : "border-[var(--border)] hover:border-[var(--border-strong)]"
                }`}
              >
                <div>
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="rounded bg-[var(--bg-muted)] px-1.5 py-0.5 text-[10.5px] font-semibold uppercase text-[var(--text-muted)]">
                          {show.platform}
                        </span>
                        {isActive && (
                          <span className="rounded-full bg-[var(--ok-bg)] px-2 py-0.5 text-[10.5px] font-semibold text-[var(--ok)]">
                            当前目标
                          </span>
                        )}
                      </div>
                      <h3 className="mt-1.5 truncate text-[14.5px] font-semibold text-[var(--text)]">{show.display_name}</h3>
                    </div>
                  </div>

                  <div className="mt-3 space-y-1.5 text-[12px] text-[var(--text-muted)]">
                    <div className="flex items-center gap-1.5 font-mono">
                      <Calendar className="h-3.5 w-3.5 text-[var(--text-faint)]" />
                      {show.sale_time || "未设置开票时间"}
                    </div>
                    <div>
                      场次：{show.session_indices.length ? `#${show.session_indices.join(", #")}` : show.sessions.join(" / ") || "未填"} ·
                      票档：{show.price_indices.length ? `#${show.price_indices.join(", #")}` : show.prices.join(" / ") || "未填"}
                    </div>
                    <div className="flex items-center gap-1.5">
                      <Users className="h-3.5 w-3.5 text-[var(--text-faint)]" />
                      {show.quantity} 张 · {show.viewers.join("、") || "未填观演人"}
                    </div>
                  </div>
                </div>

                <div className="mt-4 flex items-center justify-between border-t border-[var(--border)] pt-3">
                  <button
                    type="button"
                    onClick={() => onSelectShow(show.path)}
                    className={`rounded-md px-2.5 py-1 text-[12px] font-medium ${
                      isActive
                        ? "bg-[var(--bg-muted)] text-[var(--text-muted)]"
                        : "bg-[var(--accent)] text-[var(--accent-fg)] hover:bg-[var(--accent-hover)]"
                    }`}
                  >
                    {isActive ? "已设为当前" : "设为当前"}
                  </button>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => {
                        setEditing(show);
                        setDrawerOpen(true);
                      }}
                      className="inline-flex items-center gap-1 rounded-md border border-[var(--border)] px-2.5 py-1 text-[12px] text-[var(--text)] hover:bg-[var(--bg-muted)]"
                    >
                      <Edit3 className="h-3 w-3" /> 编辑
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleDelete(show)}
                      className="inline-flex items-center gap-1 rounded-md border border-[var(--border)] px-2 py-1 text-[12px] text-[var(--err)] hover:bg-[var(--err-bg)]"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {drawerOpen && (
        <ShowEditorDrawer
          editing={editing}
          serial={serial}
          onSaved={(savedPath) => {
            setDrawerOpen(false);
            onRefreshShows(savedPath);
          }}
          onClose={() => setDrawerOpen(false)}
        />
      )}
    </div>
  );
}
