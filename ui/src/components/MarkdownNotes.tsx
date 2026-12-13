import React from "react";

function renderInline(text: string): React.ReactNode[] {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return parts.map((part, idx) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return (
        <strong key={idx} className="font-semibold text-[var(--text)]">
          {part.slice(2, -2)}
        </strong>
      );
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return (
        <code
          key={idx}
          className="rounded bg-[var(--bg-muted)] px-1.5 py-0.5 font-mono text-[11px] text-[var(--text)]"
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    return <React.Fragment key={idx}>{part}</React.Fragment>;
  });
}

export function MarkdownNotes({ markdown }: { markdown: string }) {
  const lines = (markdown || "").replace(/\r\n/g, "\n").split("\n");
  return (
    <div className="space-y-1.5 text-[13px] leading-relaxed text-[var(--text)]">
      {lines.map((raw, idx) => {
        const trimmed = raw.trim();
        if (!trimmed) return <div key={idx} className="h-1.5" />;
        const heading = trimmed.match(/^(#{1,3})\s+(.+)$/);
        if (heading) {
          return (
            <h4 key={idx} className="pt-1.5 text-[14px] font-semibold text-[var(--text)]">
              {renderInline(heading[2])}
            </h4>
          );
        }
        const subBullet = raw.match(/^(?:\s{2,}|\t)[-*•]\s+(.+)$/);
        if (subBullet) {
          return (
            <div key={idx} className="flex items-start gap-2 pl-5 text-[12.5px] text-[var(--text-muted)]">
              <span className="mt-0.5 select-none text-[var(--text-faint)]">◦</span>
              <span>{renderInline(subBullet[1])}</span>
            </div>
          );
        }
        const bullet = trimmed.match(/^[-*•]\s+(.+)$/);
        if (bullet) {
          return (
            <div key={idx} className="flex items-start gap-2 pl-1.5">
              <span className="mt-0.5 select-none text-[var(--text-faint)]">•</span>
              <span>{renderInline(bullet[1])}</span>
            </div>
          );
        }
        return <p key={idx}>{renderInline(trimmed)}</p>;
      })}
    </div>
  );
}
