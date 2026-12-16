import { useEffect, useState } from "react";
import { ChevronDown, ChevronRight, Globe, Grid3X3, Plus, Smartphone, X } from "lucide-react";
import { api } from "../lib/api";
import { ShowItem, SkuCaptureResult } from "../types/ticket";
import { SkuPickerModal } from "./SkuPickerModal";

interface Props {
  editing: ShowItem | null;
  serial: string;
  onSaved: (path: string) => void;
  onClose: () => void;
}

export function ShowEditorDrawer({ editing, serial, onSaved, onClose }: Props) {
  const f = editing?.form || {};
  const [name, setName] = useState(String(f.show_name || editing?.name || ""));
  const [platform, setPlatform] = useState(String(f.platform || editing?.platform || "damai"));
  const [keyword, setKeyword] = useState(String(f.keyword || ""));
  const [saleTime, setSaleTime] = useState(String(f.sale_time || editing?.sale_time || ""));
  const [itemId, setItemId] = useState(String(f.item_id || editing?.item_id || ""));
  const [sessions, setSessions] = useState(String(f.sessions || (editing?.sessions || []).join(", ")));
  const [prices, setPrices] = useState(String(f.prices || (editing?.prices || []).join(", ")));
  const [sessionIndices, setSessionIndices] = useState(
    String(f.session_indices || (editing?.session_indices || []).join(", "))
  );
  const [priceIndices, setPriceIndices] = useState(
    String(f.price_indices || (editing?.price_indices || []).join(", "))
  );
  const [quantity, setQuantity] = useState(String(f.quantity ?? editing?.quantity ?? 1));
  const [viewers, setViewers] = useState(String(f.viewers || (editing?.viewers || []).join(", ")));
  const [fallback, setFallback] = useState(Boolean(f.fallback ?? editing?.fallback ?? false));
  const [preheat, setPreheat] = useState(String(f.preheat_seconds ?? 60));
  const [earlyMs, setEarlyMs] = useState(String(f.early_ms ?? 200));
  const [retryMs, setRetryMs] = useState(String(f.retry_interval_ms ?? 400));
  const [leakSec, setLeakSec] = useState(String(f.leak_interval_s ?? 3.0));
  const [webUrl, setWebUrl] = useState("");

  const [savedViewers, setSavedViewers] = useState<string[]>([]);
  const [newViewer, setNewViewer] = useState("");
  const [advOpen, setAdvOpen] = useState(false);
  const [busyMsg, setBusyMsg] = useState("");
  const [errMsg, setErrMsg] = useState("");
  const [skuSnap, setSkuSnap] = useState<SkuCaptureResult | null>(null);

  useEffect(() => {
    api.getViewers().then((r) => setSavedViewers(r.viewers)).catch(() => {});
  }, []);

  const parseNums = (raw: string) =>
    raw
      .replace(/，/g, ",")
      .split(",")
      .map((s) => parseInt(s.trim(), 10))
      .filter((n) => !Number.isNaN(n) && n > 0);

  const toggleViewerChip = (v: string) => {
    const list = viewers
      .replace(/，/g, ",")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    const next = list.includes(v) ? list.filter((x) => x !== v) : [...list, v];
    setViewers(next.join(", "));
  };

  const handleAddViewer = async () => {
    const v = newViewer.trim();
    if (!v) return;
    try {
      const res = await api.addViewers([v]);
      setSavedViewers(res.viewers);
      toggleViewerChip(v);
      setNewViewer("");
    } catch (e) {
      setErrMsg((e as Error).message);
    }
  };

  const handleCapturePhone = async () => {
    setErrMsg("");
    setBusyMsg("正在从手机抓取当前页面…");
    try {
      const res = await api.capturePage(serial, platform);
      if (res.show_name) setName(res.show_name);
      if (res.keyword) setKeyword(res.keyword);
      if (res.sale_time) setSaleTime(res.sale_time);
      if (res.sessions.length) setSessions(res.sessions.join(", "));
      if (res.prices.length) setPrices(res.prices.join(", "));
      if (res.viewers.length) setViewers(res.viewers.join(", "));
      setBusyMsg("抓取完成");
    } catch (e) {
      setErrMsg((e as Error).message);
      setBusyMsg("");
    }
  };

  const handleFetchWeb = async () => {
    if (!webUrl.trim()) return;
    setErrMsg("");
    setBusyMsg("正在从大麦链接拉取…");
    try {
      const res = await api.fetchWeb(webUrl.trim());
      if (res.item_id) setItemId(res.item_id);
      if (res.show_name) setName(res.show_name);
      if (res.keyword) setKeyword(res.keyword);
      if (res.sale_time) setSaleTime(res.sale_time);
      if (res.sessions.length) setSessions(res.sessions.join(", "));
      if (res.prices.length) setPrices(res.prices.join(", "));
      setBusyMsg("链接拉取成功");
    } catch (e) {
      setErrMsg((e as Error).message);
      setBusyMsg("");
    }
  };

  const handleOpenSku = async () => {
    setErrMsg("");
    setBusyMsg("正在抓取手机选票页格子…");
    try {
      const res = await api.captureSku(serial, platform);
      setSkuSnap(res);
      setBusyMsg("");
    } catch (e) {
      setErrMsg((e as Error).message);
      setBusyMsg("");
    }
  };

  const handleSave = async () => {
    setErrMsg("");
    try {
      const res = await api.saveShow(
        {
          show_name: name.trim(),
          platform,
          keyword: keyword.trim() || name.trim().slice(0, 6),
          sale_time: saleTime.trim(),
          item_id: itemId.trim(),
          sessions,
          prices,
          session_indices: sessionIndices,
          price_indices: priceIndices,
          quantity: Number(quantity) || 1,
          viewers,
          fallback,
          preheat_seconds: Number(preheat) || 60,
          early_ms: Number(earlyMs) || 200,
          retry_interval_ms: Number(retryMs) || 400,
          leak_interval_s: Number(leakSec) || 3.0,
        },
        editing?.path
      );
      onSaved(res.path);
    } catch (e) {
      setErrMsg((e as Error).message);
    }
  };

  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-black/40 backdrop-blur-xs">
      <div className="flex h-full w-full max-w-xl flex-col border-l border-[var(--border)] bg-[var(--card)] shadow-2xl">
        <div className="flex items-center justify-between border-b border-[var(--border)] px-5 py-4">
          <div>
            <h2 className="text-[15px] font-semibold text-[var(--text)]">
              {editing ? "编辑场次配置" : "新建抢票场次"}
            </h2>
            <p className="text-[12px] text-[var(--text-muted)]">支持链接拉取、真机抓取或可视化点选 SKU 序号</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-md p-1.5 text-[var(--text-muted)] hover:bg-[var(--bg-muted)]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4">
          {/* 快捷导入区 */}
          <div className="rounded-lg border border-[var(--border)] bg-[var(--bg)] p-3">
            <div className="mb-2 flex items-center gap-2">
              <input
                value={webUrl}
                onChange={(e) => setWebUrl(e.target.value)}
                placeholder="粘贴大麦分享链接或演出 ID…"
                className="flex-1 rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-[12.5px] text-[var(--text)] outline-none focus:border-[var(--accent)]"
              />
              <button
                type="button"
                onClick={handleFetchWeb}
                className="inline-flex items-center gap-1 rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-[12px] font-medium text-[var(--text)] hover:bg-[var(--card-hover)]"
              >
                <Globe className="h-3.5 w-3.5" /> 链接拉取
              </button>
            </div>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={handleCapturePhone}
                className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1 text-[12px] font-medium text-[var(--text)] hover:bg-[var(--card-hover)]"
              >
                <Smartphone className="h-3.5 w-3.5" /> 从手机当前页抓取
              </button>
              <button
                type="button"
                onClick={handleOpenSku}
                className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1 text-[12px] font-medium text-[var(--text)] hover:bg-[var(--card-hover)]"
              >
                <Grid3X3 className="h-3.5 w-3.5" /> 点选选票页格子
              </button>
              {busyMsg && <span className="self-center text-[12px] text-[var(--info)]">{busyMsg}</span>}
            </div>
          </div>

          {errMsg && (
            <div className="rounded-md border border-[var(--err)] bg-[var(--err-bg)] px-3 py-2 text-[12.5px] text-[var(--err)]">
              {errMsg}
            </div>
          )}

          <div className="grid grid-cols-3 gap-3">
            <div className="col-span-2">
              <label className="mb-1 block text-[12px] font-medium text-[var(--text-muted)]">演出名称</label>
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="例如：单依纯巡回演唱会-广州站"
                className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-3 py-1.5 text-[13px] text-[var(--text)] outline-none focus:border-[var(--accent)]"
              />
            </div>
            <div>
              <label className="mb-1 block text-[12px] font-medium text-[var(--text-muted)]">平台</label>
              <select
                value={platform}
                onChange={(e) => setPlatform(e.target.value)}
                className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-[13px] text-[var(--text)] outline-none focus:border-[var(--accent)]"
              >
                <option value="damai">大麦</option>
                <option value="maoyan">猫眼</option>
                <option value="piaoxingqiu">票星球</option>
                <option value="showstart">秀动</option>
                <option value="taopiaopiao">淘票票</option>
                <option value="binwandao">纷玩岛</option>
              </select>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block text-[12px] font-medium text-[var(--text-muted)]">详情页校验关键字</label>
              <input
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
                placeholder="如：单依纯"
                className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-3 py-1.5 text-[13px] text-[var(--text)] outline-none focus:border-[var(--accent)]"
              />
            </div>
            <div>
              <label className="mb-1 block text-[12px] font-medium text-[var(--text-muted)]">开票时间</label>
              <input
                value={saleTime}
                onChange={(e) => setSaleTime(e.target.value)}
                placeholder="YYYY-MM-DD HH:MM:SS"
                className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-3 py-1.5 font-mono text-[12.5px] text-[var(--text)] outline-none focus:border-[var(--accent)]"
              />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block text-[12px] font-medium text-[var(--text-muted)]">候选场次（逗号分隔）</label>
              <input
                value={sessions}
                onChange={(e) => setSessions(e.target.value)}
                placeholder="如：2026-12-19 周六"
                className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-3 py-1.5 text-[13px] text-[var(--text)] outline-none focus:border-[var(--accent)]"
              />
            </div>
            <div>
              <label className="mb-1 block text-[12px] font-medium text-[var(--text-muted)]">候选票档（逗号分隔）</label>
              <input
                value={prices}
                onChange={(e) => setPrices(e.target.value)}
                placeholder="如：1088, 888"
                className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-3 py-1.5 text-[13px] text-[var(--text)] outline-none focus:border-[var(--accent)]"
              />
            </div>
          </div>

          <div className="grid grid-cols-3 gap-3">
            <div>
              <label className="mb-1 block text-[12px] font-medium text-[var(--text-muted)]">场次序号（零OCR）</label>
              <input
                value={sessionIndices}
                onChange={(e) => setSessionIndices(e.target.value)}
                placeholder="如：1, 2"
                className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-3 py-1.5 text-[13px] text-[var(--text)] outline-none focus:border-[var(--accent)]"
              />
            </div>
            <div>
              <label className="mb-1 block text-[12px] font-medium text-[var(--text-muted)]">票档序号（零OCR）</label>
              <input
                value={priceIndices}
                onChange={(e) => setPriceIndices(e.target.value)}
                placeholder="如：3, 2"
                className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-3 py-1.5 text-[13px] text-[var(--text)] outline-none focus:border-[var(--accent)]"
              />
            </div>
            <div>
              <label className="mb-1 block text-[12px] font-medium text-[var(--text-muted)]">购票张数</label>
              <input
                type="number"
                min={1}
                max={6}
                value={quantity}
                onChange={(e) => setQuantity(e.target.value)}
                className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-3 py-1.5 text-[13px] text-[var(--text)] outline-none focus:border-[var(--accent)]"
              />
            </div>
          </div>

          <div>
            <label className="mb-1 block text-[12px] font-medium text-[var(--text-muted)]">实名观演人（逗号分隔）</label>
            <input
              value={viewers}
              onChange={(e) => setViewers(e.target.value)}
              placeholder="与大麦 App 内实名姓名逐字一致"
              className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-3 py-1.5 text-[13px] text-[var(--text)] outline-none focus:border-[var(--accent)]"
            />
            {savedViewers.length > 0 && (
              <div className="mt-2 flex flex-wrap gap-1.5">
                {savedViewers.map((v) => {
                  const active = viewers
                    .replace(/，/g, ",")
                    .split(",")
                    .map((s) => s.trim())
                    .includes(v);
                  return (
                    <button
                      key={v}
                      type="button"
                      onClick={() => toggleViewerChip(v)}
                      className={`rounded-full border px-2.5 py-0.5 text-[11.5px] font-medium transition-colors ${
                        active
                          ? "border-[var(--accent)] bg-[var(--accent)] text-[var(--accent-fg)]"
                          : "border-[var(--border)] text-[var(--text-muted)] hover:bg-[var(--bg-muted)]"
                      }`}
                    >
                      {v}
                    </button>
                  );
                })}
              </div>
            )}
            <div className="mt-2 flex items-center gap-2">
              <input
                value={newViewer}
                onChange={(e) => setNewViewer(e.target.value)}
                placeholder="新增常用观演人…"
                className="w-44 rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1 text-[12px] text-[var(--text)] outline-none"
              />
              <button
                type="button"
                onClick={handleAddViewer}
                className="inline-flex items-center gap-1 rounded-md border border-[var(--border)] px-2.5 py-1 text-[12px] text-[var(--text-muted)] hover:bg-[var(--bg-muted)]"
              >
                <Plus className="h-3 w-3" /> 添加
              </button>
            </div>
          </div>

          <label className="flex items-center gap-2 text-[13px] text-[var(--text)]">
            <input type="checkbox" checked={fallback} onChange={(e) => setFallback(e.target.checked)} />
            开启候补降级（主选场次/票档不可用时自动切换下一候选）
          </label>

          <div className="border-t border-[var(--border)] pt-3">
            <button
              type="button"
              onClick={() => setAdvOpen((v) => !v)}
              className="flex items-center gap-1 text-[12px] font-semibold text-[var(--text-muted)] hover:text-[var(--text)]"
            >
              {advOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
              高级时序参数
            </button>
            {advOpen && (
              <div className="mt-3 grid grid-cols-2 gap-3">
                <div>
                  <label className="mb-1 block text-[11.5px] text-[var(--text-muted)]">提前预热秒数</label>
                  <input
                    value={preheat}
                    onChange={(e) => setPreheat(e.target.value)}
                    className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1 text-[12.5px] text-[var(--text)]"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11.5px] text-[var(--text-muted)]">提前触发毫秒</label>
                  <input
                    value={earlyMs}
                    onChange={(e) => setEarlyMs(e.target.value)}
                    className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1 text-[12.5px] text-[var(--text)]"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11.5px] text-[var(--text-muted)]">重试间隔毫秒</label>
                  <input
                    value={retryMs}
                    onChange={(e) => setRetryMs(e.target.value)}
                    className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1 text-[12.5px] text-[var(--text)]"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11.5px] text-[var(--text-muted)]">捡漏刷新秒数</label>
                  <input
                    value={leakSec}
                    onChange={(e) => setLeakSec(e.target.value)}
                    className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1 text-[12.5px] text-[var(--text)]"
                  />
                </div>
              </div>
            )}
          </div>
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-[var(--border)] px-5 py-3">
          <button
            type="button"
            onClick={onClose}
            className="rounded-md border border-[var(--border)] px-3.5 py-1.5 text-[13px] font-medium text-[var(--text)] hover:bg-[var(--bg-muted)]"
          >
            取消
          </button>
          <button
            type="button"
            onClick={handleSave}
            className="rounded-md bg-[var(--accent)] px-4 py-1.5 text-[13px] font-medium text-[var(--accent-fg)] hover:bg-[var(--accent-hover)]"
          >
            保存场次
          </button>
        </div>
      </div>

      {skuSnap && (
        <SkuPickerModal
          snapshot={skuSnap}
          initialSessions={parseNums(sessionIndices)}
          initialPrices={parseNums(priceIndices)}
          onApply={(s, p) => {
            setSessionIndices(s.join(", "));
            setPriceIndices(p.join(", "));
            setSkuSnap(null);
          }}
          onClose={() => setSkuSnap(null)}
        />
      )}
    </div>
  );
}
