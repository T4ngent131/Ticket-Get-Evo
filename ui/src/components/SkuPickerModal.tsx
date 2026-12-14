import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { SkuBox, SkuCaptureResult } from "../types/ticket";

interface Props {
  snapshot: SkuCaptureResult;
  initialSessions: number[];
  initialPrices: number[];
  onApply: (sessions: number[], prices: number[]) => void;
  onClose: () => void;
}

export function SkuPickerModal({ snapshot, initialSessions, initialPrices, onApply, onClose }: Props) {
  const [selSessions, setSelSessions] = useState<number[]>(initialSessions);
  const [selPrices, setSelPrices] = useState<number[]>(initialPrices);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  const scale = Math.min(1, 620 / Math.max(1, snapshot.height));
  const cw = Math.max(240, Math.round(snapshot.width * scale));
  const ch = Math.max(360, Math.round(snapshot.height * scale));

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const img = new Image();
    img.onload = () => {
      ctx.clearRect(0, 0, cw, ch);
      ctx.drawImage(img, 0, 0, cw, ch);

      const drawBoxes = (boxes: SkuBox[], selected: number[], baseColor: string) => {
        for (const b of boxes) {
          const x1 = b.x1 * scale;
          const y1 = b.y1 * scale;
          const w = (b.x2 - b.x1) * scale;
          const h = (b.y2 - b.y1) * scale;
          const idx = selected.indexOf(b.index);
          const isSel = idx >= 0;
          const color = isSel ? "#169454" : b.available === false ? "#989891" : baseColor;

          ctx.strokeStyle = color;
          ctx.lineWidth = isSel ? 3 : 1.5;
          ctx.strokeRect(x1, y1, w, h);

          if (isSel) {
            ctx.fillStyle = "rgba(22, 148, 84, 0.16)";
            ctx.fillRect(x1, y1, w, h);
          }

          const tag = isSel ? `#${b.index} (${idx + 1})` : `#${b.index}`;
          ctx.font = "bold 11px sans-serif";
          const tw = ctx.measureText(tag).width + 8;
          ctx.fillStyle = color;
          ctx.fillRect(x1, Math.max(0, y1 - 16), tw, 16);
          ctx.fillStyle = "#ffffff";
          ctx.fillText(tag, x1 + 4, Math.max(12, y1 - 4));
        }
      };

      drawBoxes(snapshot.sessions, selSessions, "#2563eb");
      drawBoxes(snapshot.prices, selPrices, "#d97706");
    };
    img.src = snapshot.image;
  }, [snapshot, selSessions, selPrices, cw, ch, scale]);

  const handleClick = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const x = (e.clientX - rect.left) / scale;
    const y = (e.clientY - rect.top) / scale;

    const hitSession = snapshot.sessions.find((b) => x >= b.x1 && x <= b.x2 && y >= b.y1 && y <= b.y2);
    if (hitSession) {
      setSelSessions((prev) =>
        prev.includes(hitSession.index) ? prev.filter((i) => i !== hitSession.index) : [...prev, hitSession.index]
      );
      return;
    }
    const hitPrice = snapshot.prices.find((b) => x >= b.x1 && x <= b.x2 && y >= b.y1 && y <= b.y2);
    if (hitPrice) {
      setSelPrices((prev) =>
        prev.includes(hitPrice.index) ? prev.filter((i) => i !== hitPrice.index) : [...prev, hitPrice.index]
      );
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 backdrop-blur-xs">
      <div className="flex flex-col rounded-xl border border-[var(--border)] bg-[var(--card)] p-4 shadow-xl">
        <div className="mb-2 flex items-center justify-between gap-4">
          <div>
            <h3 className="text-[14px] font-semibold text-[var(--text)]">从选票页点选格子（零 OCR 序号）</h3>
            <p className="text-[12px] text-[var(--text-muted)]">
              蓝框为场次、橙框为票档，按点击顺序排序 · 已选场次：{selSessions.join(",") || "无"} · 票档：
              {selPrices.join(",") || "无"}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-md p-1 text-[var(--text-muted)] hover:bg-[var(--bg-muted)]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <canvas
          ref={canvasRef}
          width={cw}
          height={ch}
          onClick={handleClick}
          className="cursor-pointer self-center rounded-lg border border-[var(--border)] bg-black"
        />

        <div className="mt-3 flex items-center justify-between">
          <button
            type="button"
            onClick={() => {
              setSelSessions([]);
              setSelPrices([]);
            }}
            className="rounded-md border border-[var(--border)] px-3 py-1.5 text-[12px] font-medium text-[var(--text-muted)] hover:bg-[var(--bg-muted)]"
          >
            清空重选
          </button>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-md border border-[var(--border)] px-3 py-1.5 text-[12px] font-medium text-[var(--text)] hover:bg-[var(--bg-muted)]"
            >
              取消
            </button>
            <button
              type="button"
              onClick={() => onApply(selSessions, selPrices)}
              className="rounded-md bg-[var(--accent)] px-3.5 py-1.5 text-[12px] font-medium text-[var(--accent-fg)] hover:bg-[var(--accent-hover)]"
            >
              应用序号
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
