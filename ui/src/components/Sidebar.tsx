import { CalendarClock, History, Moon, Settings2, Smartphone, Sun, Terminal } from "lucide-react";
import { DeviceInfo, UpdateSnapshot } from "../types/ticket";

export type NavTab = "console" | "shows" | "history" | "settings";

interface Props {
  active: NavTab;
  onSelect: (tab: NavTab) => void;
  theme: "light" | "dark";
  onToggleTheme: () => void;
  mockMode: boolean;
  onToggleMock: () => void;
  devices: DeviceInfo[];
  selectedSerial: string;
  update: UpdateSnapshot;
  version: string;
}

export function Sidebar({
  active,
  onSelect,
  theme,
  onToggleTheme,
  mockMode,
  onToggleMock,
  devices,
  selectedSerial,
  update,
  version,
}: Props) {
  const onlineCount = devices.filter((d) => d.online).length;
  const activeDev = devices.find((d) => d.serial === selectedSerial) || devices.find((d) => d.online);
  const hasUpdateDot = update.phase === "update_available" || update.phase === "ready";

  const navItems: { id: NavTab; label: string; icon: typeof Terminal; dot?: boolean }[] = [
    { id: "console", label: "抢票台", icon: Terminal },
    { id: "shows", label: "场次库", icon: CalendarClock },
    { id: "history", label: "运行历史", icon: History },
    { id: "settings", label: "设置与更新", icon: Settings2, dot: hasUpdateDot },
  ];

  return (
    <aside className="flex h-full w-52 shrink-0 flex-col border-r border-[var(--border)] bg-[var(--card)] px-3 py-4">
      <div className="mb-5 flex items-center gap-2.5 px-2">
        <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[var(--accent)] text-[13px] font-bold text-[var(--accent-fg)]">
          TG
        </div>
        <div className="min-w-0">
          <div className="truncate text-[14px] font-semibold tracking-tight text-[var(--text)]">Ticket-Get</div>
          <div className="text-[11px] text-[var(--text-faint)]">v{version} · Evo</div>
        </div>
      </div>

      <nav className="flex-1 space-y-1">
        {navItems.map((item) => {
          const Icon = item.icon;
          const isActive = active === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => onSelect(item.id)}
              className={`flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-[13px] font-medium transition-colors ${
                isActive
                  ? "bg-[var(--accent)] text-[var(--accent-fg)]"
                  : "text-[var(--text-muted)] hover:bg-[var(--bg-muted)] hover:text-[var(--text)]"
              }`}
            >
              <span className="flex items-center gap-2.5">
                <Icon className="h-4 w-4" />
                {item.label}
              </span>
              {item.dot && (
                <span className={`h-2 w-2 rounded-full ${isActive ? "bg-[var(--ok)]" : "bg-[var(--ok)]"}`} />
              )}
            </button>
          );
        })}
      </nav>

      <div className="space-y-2 border-t border-[var(--border)] pt-3">
        <div className="flex items-center gap-2 rounded-lg bg-[var(--bg-muted)] px-2.5 py-2 text-[11.5px]">
          <Smartphone className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]" />
          <div className="min-w-0 flex-1">
            <div className="truncate font-medium text-[var(--text)]">
              {mockMode ? "演示模拟设备" : activeDev ? activeDev.short_label : "未连接真机"}
            </div>
            <div className="text-[10.5px] text-[var(--text-faint)]">
              {mockMode ? "不操作真手机" : `${onlineCount} 台在线`}
            </div>
          </div>
          <span
            className={`h-2 w-2 shrink-0 rounded-full ${
              mockMode ? "bg-[var(--info)]" : onlineCount > 0 ? "bg-[var(--ok)]" : "bg-[var(--err)]"
            }`}
          />
        </div>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={onToggleMock}
            className={`flex-1 rounded-md border px-2 py-1.5 text-[11.5px] font-medium transition-colors ${
              mockMode
                ? "border-[var(--info)] bg-[var(--info-bg)] text-[var(--info)]"
                : "border-[var(--border)] text-[var(--text-muted)] hover:bg-[var(--bg-muted)]"
            }`}
          >
            {mockMode ? "演示模式" : "真机模式"}
          </button>
          <button
            type="button"
            onClick={onToggleTheme}
            title={theme === "light" ? "切换深色" : "切换浅色"}
            className="rounded-md border border-[var(--border)] p-1.5 text-[var(--text-muted)] hover:bg-[var(--bg-muted)] hover:text-[var(--text)]"
          >
            {theme === "light" ? <Moon className="h-3.5 w-3.5" /> : <Sun className="h-3.5 w-3.5" />}
          </button>
        </div>
      </div>
    </aside>
  );
}
