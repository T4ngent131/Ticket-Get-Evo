import { useCallback, useEffect, useState } from "react";
import { api, connectEvents, exitTauriApp } from "./lib/api";
import { AppSnapshot, DeviceInfo, ShowItem } from "./types/ticket";
import { NavTab, Sidebar } from "./components/Sidebar";
import { UpdateBanner } from "./components/UpdateBanner";
import { ConsoleView } from "./views/ConsoleView";
import { ShowsView } from "./views/ShowsView";
import { HistoryView } from "./views/HistoryView";
import { SettingsUpdateView } from "./views/SettingsUpdateView";

const EMPTY_SNAPSHOT: AppSnapshot = {
  version: "2.6.0",
  selected_serial: "",
  current_config_path: "",
  auto_leak: false,
  run: {
    phase: "IDLE",
    state: "IDLE",
    running: false,
    finished: false,
    exit_code: null,
    message: "",
    elapsed_s: 0,
    state_elapsed_ms: 0,
    steps: [],
    risk_count: 0,
    attempts: 0,
    chain_ms: 0,
    takeover_reason: null,
    waiting_for_human: false,
    ntp_offset_s: null,
    scrcpy_ready: false,
    takeover_screenshot: "",
  },
  logs: { version: 0, items: [] },
  update: {
    phase: "idle",
    current_version: "2.6.0",
    message: "",
    downloaded_bytes: 0,
    total_bytes: 0,
    speed_bps: 0,
    eta_s: null,
    progress_ratio: 0,
    should_show_banner: false,
    banner_dismissed: false,
    skipped_version: "",
    installer_path: "",
    release: null,
  },
};

export default function App() {
  const [tab, setTab] = useState<NavTab>("console");
  const [theme, setTheme] = useState<"light" | "dark">(() =>
    localStorage.getItem("tg_theme") === "dark" ? "dark" : "light"
  );
  const [mockMode, setMockMode] = useState(false);
  const [snapshot, setSnapshot] = useState<AppSnapshot>(EMPTY_SNAPSHOT);
  const [shows, setShows] = useState<ShowItem[]>([]);
  const [selectedShowPath, setSelectedShowPath] = useState("");
  const [devices, setDevices] = useState<DeviceInfo[]>([]);
  const [selectedSerial, setSelectedSerial] = useState("");
  const [replayData, setReplayData] = useState<{ title: string; lines: { level: string; text: string }[] } | null>(null);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", theme === "dark");
    localStorage.setItem("tg_theme", theme);
  }, [theme]);

  const refreshShows = useCallback(
    async (preferPath?: string) => {
      try {
        const res = await api.getShows(mockMode);
        setShows(res.shows);
        if (preferPath) {
          setSelectedShowPath(preferPath);
        } else if (res.shows.length > 0) {
          setSelectedShowPath((cur) => (res.shows.some((s) => s.path === cur) ? cur : res.shows[0].path));
        }
      } catch {
        // ignore
      }
    },
    [mockMode]
  );

  const refreshDevices = useCallback(async () => {
    try {
      const res = await api.getDevices();
      setDevices(res.devices);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    void api.getHealth().then((h) => {
      if (h.mock_default) setMockMode(true);
    }).catch(() => {});
    void api.getState().then(setSnapshot).catch(() => {});
    void refreshDevices();
    void api.checkUpdate(true).catch(() => {});
    const disconnect = connectEvents(setSnapshot);
    return disconnect;
  }, [refreshDevices]);

  useEffect(() => {
    void refreshShows();
  }, [refreshShows]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Enter" && snapshot.run.waiting_for_human) {
        void api.confirmHuman();
      } else if (e.key === "Escape" && snapshot.run.running) {
        void api.stopRun();
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "n") {
        e.preventDefault();
        setTab("shows");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [snapshot.run.waiting_for_human, snapshot.run.running]);

  const handleRestartInstall = async () => {
    if (
      snapshot.run.running &&
      !window.confirm("当前正在执行抢票或倒计时任务，立即重启安装会中断任务。确认要停止并立即升级吗？")
    ) {
      return;
    }
    await api.installReadyUpdate(true);
    await exitTauriApp();
  };

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-[var(--bg)] text-[var(--text)]">
      <Sidebar
        active={tab}
        onSelect={setTab}
        theme={theme}
        onToggleTheme={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
        mockMode={mockMode}
        onToggleMock={() => setMockMode((m) => !m)}
        devices={devices}
        selectedSerial={selectedSerial}
        update={snapshot.update}
        version={snapshot.version}
      />

      <main className="flex min-w-0 flex-1 flex-col p-4">
        <UpdateBanner
          update={snapshot.update}
          isRunning={snapshot.run.running}
          onOpen={() => setTab("settings")}
          onDownload={() => void api.downloadUpdate()}
          onCancel={() => void api.cancelUpdate()}
          onRestart={() => void handleRestartInstall()}
          onDismiss={() => void api.dismissBanner()}
        />

        <div className="min-h-0 flex-1">
          {tab === "console" && (
            <ConsoleView
              snapshot={snapshot}
              shows={shows}
              devices={devices}
              selectedShowPath={selectedShowPath}
              onSelectShow={setSelectedShowPath}
              selectedSerial={selectedSerial}
              onSelectSerial={setSelectedSerial}
              onRefreshDevices={() => void refreshDevices()}
              mockMode={mockMode}
              replayData={replayData}
              onExitReplay={() => setReplayData(null)}
            />
          )}
          {tab === "shows" && (
            <ShowsView
              shows={shows}
              selectedShowPath={selectedShowPath}
              serial={selectedSerial}
              onSelectShow={(p) => {
                setSelectedShowPath(p);
                setTab("console");
              }}
              onRefreshShows={(p) => void refreshShows(p)}
            />
          )}
          {tab === "history" && (
            <HistoryView
              onReplay={(title, lines) => {
                setReplayData({ title, lines });
                setTab("console");
              }}
            />
          )}
          {tab === "settings" && <SettingsUpdateView update={snapshot.update} isRunning={snapshot.run.running} />}
        </div>
      </main>
    </div>
  );
}
