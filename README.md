# Ticket-Get-Evo

个人自用的安卓真机抢票助手：在**你的手机、你的账号**上，用 UI 自动化把「点购票 → 选场次 → 选票档 → 选数量 → 勾观演人 → 提交订单」跑得比手快、比手稳。
付款永远由你自己完成。

---

## 1. 这是什么 / 不是什么

**是：**

- 真机（USB 连接的安卓手机）+ uiautomator2 的 UI 自动化，全程只走 App 界面
- 个人自用：本人账号、本人实名观演人、1-2 台真机
- 目标：开票瞬间全链路（BUYING 第一次点击到 SUBMIT 点击）< 3 秒（不含页面加载等待）
- 成功定义：进入「待付款」页，或停在滑块/选座页等人工 = 脚本成功

**不是：**

- 不是接口级抢票，不做任何逆向、不调用大麦非公开 API
- 不自动付款、不输入支付密码、不拖滑块
- 不用模拟器/云手机/代理池/多账号号池，不为他人代抢、不囤票转售
- 选座场次、特权码场次不在承诺范围内：到对应页面就转人工，这本身就是正确行为

**成功率预期（说实话）：** 中热门场次有用；顶流首开秒空大概率陪跑。这套东西的上限是「比手动快且稳」，不是保证有票。

---

## 2. 环境准备

- Windows 11 + PowerShell
- Python 3.11+（README 里的命令默认 `python` 在 PATH 中）
- 安卓真机：开发者选项 + USB 调试，首次连接时在手机上点「允许 USB 调试」
- ADB：uiautomator2 自带 adbutils，一般无需单独安装；能跑 `adb devices` 更好排查
- scrcpy（可选）：人工接管时投屏用，程序只负责可选拉起，不依赖它运行

---

## 3. 安装与初始化

```powershell
python -m pip install -r requirements.txt
python -m uiautomator2 init      # 给手机装 ATX-Agent，只需首次
python tools/dump_ui.py          # 验证连接 + 抓控件（成功会生成 logs/dump_*.xml/.txt）
python main.py --config config/shows/example.yaml --precheck-only
```

`--precheck-only` 的退出码：`0` 通过、`2` 自检不过。

---

## 4. 抓控件并回填 selectors（小白版）

大麦每次改版，第一个坏的就是 `selectors/damai.yaml`。回填流程：

1. 手机停在大麦目标页面（详情页 → 点购票 → 选票页 → 观演人/订单页，逐页各抓一次）
2. 电脑跑：

   ```powershell
   python tools/dump_ui.py
   ```

   会生成 `logs/dump_时间戳.xml` 和同名的 `.txt`；txt 每行是：
   `text=... resourceId=... class=... clickable=... bounds=...`（只列有 text/resourceId 或 clickable 的节点）
3. 在 txt 里找到目标控件（例如「立即购票」），把它的 `resourceId` 回填到 `selectors/damai.yaml` 对应项，删掉那一行的 `TODO` 注释
4. 每抓完一页，在 `selectors/damai.yaml` 顶部记一行：
   `# verified: 2026-xx-xx 详情页 @机型/安卓版本`

> 注意：没有真机依据的 `resourceId` **一律留空字符串 + TODO**，代码会退回按 `texts` 精确匹配。不要凭印象编 resourceId。

---

## 5. 写一份场次配置

配置放在 `config/shows/<场次>.yaml`，完整字段说明见 `config/schema.md`，最小示例：

```yaml
platform: "damai"                 # 必须是 selectors/platforms.yaml 里注册的 key
show:
  name: "示例歌手巡演-广州站"
  keyword: "示例歌手"             # precheck 用它确认你停在正确的详情页
  sale_time: "2026-01-01 12:00:00"
target:
  sessions: ["2026-01-10 周六 19:30", "2026-01-11 周日 19:30"]
  prices: ["680", "580"]
  quantity: 2                    # 必须等于 viewers 人数，否则直接报错
  fallback: false
viewers: ["张三", "李四"]         # 与大麦 App 内实名观演人逐字一致
seat:
  mode: "no_seat"
strategy:
  preheat_seconds: 60
  early_ms: 200
  retry_interval_ms: 400         # 写小于 300 也会被强制按 300ms 执行
  retry_timeout_s: 90
  leak_interval_s: 3
  leak_duration_min: 30
human:
  beep: true
  launch_scrcpy: false
device:
  serial: ""                     # 空=默认 USB 设备；双机时填 adb devices 里的序列号
```

**关键校验**：`target.quantity` 必须等于 `viewers` 人数（防提交单人票）；`platform` 必须已注册；包名不在 config 里写（由注册表按平台提供）。

---

## 6. 开票前一天：dry-run 演练

1. 找一场**已开票、冷门、有票**的演出，按 §5 写一份它的 config
2. 手机打开该演出详情页，跑：

   ```powershell
   python main.py --config config/shows/<该场>.yaml --precheck-only
   python main.py --config config/shows/<该场>.yaml --now
   # 或者跑演练版，会额外打印分步计时表：
   python tools/dry_run.py --config config/shows/<该场>.yaml
   ```

3. 看日志里的分步耗时：`BUYING → SELECT_SESSION → SELECT_PRICE → CONFIRM → SELECT_VIEWER → SUBMIT` 应逐行齐全
4. 故意把某个观演人名字写错再跑一次：必须在 `SELECT_VIEWER` 停下转人工，**不许提交**

---

## 7. 开票当天时间线

| 时点 | 要做什么 |
|---|---|
| T-3d | 写好 config；`--precheck-only` 跑通；确认观演人姓名逐字一致 |
| T-1d | 用同类型冷门演出做一次 `--now` 演练；确认手机电量/网络/常亮 |
| T-10min | 手机打开目标详情页并停在上面；关代理/VPN；跑 `python main.py --config ...`（脚本会自己倒计时） |
| T-60s | 脚本进入预热窗口：最后一次确认停在详情页；此时不要动手机 |
| T-0 | 脚本自动点购票 → 选场次 → 选票档 → 数量 → 观演人 → 提交，进入待付款页后**响铃停机**；你立刻手动付款 |
| T+15min | 若首开失败，脚本会问「转入捡漏模式？」（或 `--auto-leak` 直接转）；开票后 15-20 分钟的未付款回流最值得盯 |

---

## 8. 捡漏模式

```powershell
python main.py --config config/shows/xxx.yaml --leak-only    # 跳过首开，直接捡漏
python main.py --config config/shows/xxx.yaml --auto-leak    # 首开失败不询问，直接转捡漏
```

捡漏逻辑：停在详情页，每 `leak_interval_s` 秒检查一次购票按钮是否可点且没有「开售提醒/售罄」标记，命中就回到 BUYING 重新走链路；
持续 `leak_duration_min` 分钟或 Ctrl+C 结束；日志每 30 秒一行心跳，不会刷屏。

---

## 9. 退出码

| 退出码 | 含义 |
|---|---|
| `0` | 成功到待付款页，或人工接管完成 |
| `2` | 自检未通过（设备/App/页面/配置） |
| `3` | 售罄 / 捡漏无果 |
| `4` | 风控停机（连续 3 次风控提示，当天别再刷） |
| `1` | 其他异常（日志里有堆栈） |

---

## 10. 常见报错对照表

| 现象 | 怎么办 |
|---|---|
| `DeviceError`：连接安卓设备失败 | 换 USB 线/换口；手机重开 USB 调试；`adb devices` 看到设备后再跑；必要时 `python -m uiautomator2 init` |
| 出现 `F-10012` / 「下单人数过多」/「访问被拒绝」 | 风控。脚本累计 3 次会自己停（退出码 4）。**当天别再用该号高频重试**，换时间段再来 |
| 观演人勾不上 / 人数对不上 | 脚本会停在该步转人工（`viewer_confirm`），绝不带着错人数提交。先核对 App 内姓名是否逐字一致、该观演人是否已实名 |
| 按钮找不到（`not_found`） | 大麦可能改版了：按 §4 跑 `dump_ui.py` 更新 `selectors/damai.yaml`，**不要改 Flow 代码** |
| 停在选座页不动 | 正常：选座场次不在自动范围内，脚本转人工，由你选座并手动提交 |
| 停在滑块/验证码 | 正常：脚本不碰验证码，响铃等你手动完成后继续 |
| 停错页面 | `--precheck-only` 会 FAIL；先在手机上打开目标演出详情页 |
| 时间对不上 | 脚本会尝试 NTP（ntp.aliyun.com）校时；失败时用本机时间，请开手机自动时间并校准电脑时间 |

---

## 11. 多平台

### 11.1 结构

- `selectors/platforms.yaml`：平台注册表（key = config 里的 `platform`）
- `selectors/<平台>.yaml`：每个平台一份控件定位，**各平台的风控/滑块/售罄文案不许共用**
- `core/flow_hooks.py`：三种 `flow_profile` 的差异点（`after_price_selected` / `viewer_required` / `on_seat_page` 对应的钩子）
- 主状态机只有一份 `core/flow.py`；**新增平台不改 `core/` 任何代码**

| profile | 链路差异 | 适用 |
|---|---|---|
| `standard` | 场次→票档→确认→观演人→提交（同大麦） | 大麦、淘票票、票星球、缤玩岛 |
| `simple` | 检测不到观演人区就跳过观演人；人数读不到只 WARN | 秀动 |
| `seat_first` | 票档后必然先到选座页：转人工选座后回到观演人/提交 | 猫眼 |

当前状态：**大麦（damai）= ready**，其余 5 个平台 = `skeleton`（控件全 TODO，`--precheck-only` 会被拦截并提示，不能实抢）。

### 11.2 新增平台适配流程

1. 在 `platforms.yaml` 确认/新增条目，`flow_profile` 选最接近的，拿不准选 `standard`
2. 真机装该平台 App、登录、预填观演人，停在目标演出详情页
3. 逐页跑 `dump_ui.py` 回填该平台 selectors：详情页 → 选票页 → 观演人/订单页 → 付款页（只抓标记文字，**不要真付款**）→ 能触发的售罄/未开售页
4. 回填包名，把 `status` 改为 `ready`，在 selectors 文件顶部加 verified 注释（日期/机型/安卓版本）
5. 写该平台一份 config（改 `platform`，其余照大麦示例），找已开票冷门演出 `--now` 实测
6. 全程不改 `core/`：如果发现必须改 core 才能适配，停下来在多平台章节记一条「待重构」说明原因，不要硬塞平台判断进 Flow

**适配优先级**：秀动（练手首选，多数不选座、弱观演人校验）→ 淘票票 → 猫眼 → 票星球 → 缤玩岛。

### 11.3 平台差异速查

| 平台 | 热门场次渠道 | 选座 | 实名观演人 | 风控强度 | 第二档可行性 |
|---|---|---|---|---|---|
| 大麦 | App 独占为主 | 部分场次 | 强，逐人实名 | 最高 | 中热门可，顶流陪跑 |
| 淘票票 | App 为主 | 部分场次 | 强 | 高 | 与大麦最接近，迁移成本最低 |
| 猫眼 | App 独占为主 | **多数必选座** | 强 | 高 | 能跑，但多数停在选座转人工 |
| 秀动 | App | 多数不选座 | 弱/无 | 低 | **最高，练手和 dry-run 首选** |
| 票星球 | App + 部分网页 | 部分场次 | 中 | 中 | 较高 |
| 缤玩岛 | App（抖音生态内） | 部分场次 | 强 | 中高 | 可跑，但改版频繁、维护最累 |

---

## 12. 安全红线（写死在代码里，不可配置关闭）

1. **不自动付款、不输入支付密码、不拖滑块验证码**：进入付款/滑块/选座页一律停机响铃，等你人工处理
2. **不用模拟器、不用代理/VPN、不做接口逆向、不调用任何非公开 API**：只走 App UI
3. **重试间隔硬下限 300ms**：配置写得再小也按 300ms 执行（`core/config_loader.py` 加载时钳一次、运行时再钳一次）
4. **连续 3 次风控提示立即停机**：`F-10012`、「下单人数过多」、「访问被拒绝」等关键词来自 selectors，达 3 次停机 + 响铃 + 退出码 4
5. **提交前断言不可跳过**：观演人数必须等于购票数量、当前页无风控标记、存在提交按钮，三条缺一不提交

---

## 13. 风险提示

- 风控是真实存在的：可能限购、封号。这套工具只是「同号同 IP 低频真机操作」，是**最低风险姿势，不是零风险**
- 只用本人账号自购，不囤票、不转售、不代抢
- 触发风控停机后，当天收手
- 大麦改版会导致控件失效，按 §4 重新抓一遍即可，不需要改 Flow 代码

---

## 14. 目录结构

```text
ticket-bot/
├── README.md
├── requirements.txt
├── .gitignore
├── main.py                     # CLI 入口
├── config/
│   ├── schema.md               # 字段说明
│   └── shows/example.yaml      # 示例配置
├── selectors/
│   ├── platforms.yaml          # 平台注册表
│   ├── damai.yaml              # 大麦（完整）
│   └── taopiaopiao.yaml / maoyan.yaml / showstart.yaml / piaoxingqiu.yaml / binwandao.yaml  # 骨架
├── core/
│   ├── errors.py               # 异常定义
│   ├── config_loader.py        # 配置加载+校验+钳制
│   ├── logger.py               # 日志/截图路径
│   ├── device.py               # uiautomator2 连接层
│   ├── driver.py               # 原子操作层
│   ├── selectors.py            # 注册表/控件表加载
│   ├── scheduler.py            # 校时/倒计时
│   ├── precheck.py             # 自检
│   ├── flow.py                 # 状态机（核心）
│   ├── flow_hooks.py           # 三种 flow_profile 钩子
│   ├── monitor.py              # 捡漏
│   └── takeover.py             # 接管检测/响铃/等待
├── tools/
│   ├── dump_ui.py              # 导出控件树
│   └── dry_run.py              # 演练 + 分步计时
└── tests/
    ├── test_config_loader.py
    ├── test_scheduler.py
    └── test_flow_mock.py
```

## 15. 跑测试

```powershell
python -m unittest discover -s tests -v
```

全部用例都不连真机（用 FakeDriver / 假时钟 + 模拟设备）。

---

## 16. 终端界面（TUI）

不想记命令行参数时，用终端控制台：

```powershell
python -m tui                                   # 打开控制台，自动列出 config/shows 下的场次配置
python -m tui --config config/shows/xxx.yaml    # 指定某一份配置
python -m tui --mock                            # 演示模式：内置模拟设备，不需要真机
python -m tui --list                            # 只打印可用配置后退出
```

Windows 上也可以直接双击仓库根目录的 `run_tui.bat`（真机）或 `run_tui_mock.bat`（演示）。

### 16.1 界面布局

```text
┌ 顶部品牌条 ──────────────────────────────────────────────────────────┐
│ Ticket-Get  真机半自动                   [演示模式]  ● 运行中         │
│ 平台 大麦 · damai   流程 standard   演出 示例歌手巡演-广州站  ex.yaml │
├ 状态时间轴 ──────────────────────────────────────────────────────────┤
│ [勾观演人]  ● ● ● ● ● ● ◉ ○ ○ ○      链路 1840ms  风控 0/3  尝试 1   │
├──────────────────────────────┬───────────────────────────────────────┤
│ 运行日志                     │ 任务面板                              │
│ 15:40:02 INF flow  …         │ 阶段 / 开票 / 票数 / 观演人           │
│ …（实时滚动，ERROR 红、      │ 候选场次 / 票档                       │
│    RESULT 青加粗）           │ 分步耗时 + 点击链路合计               │
├──────────────────────────────┴───────────────────────────────────────┤
│ s 启动  p 自检  l 捡漏  x 停止  ↑↓ 滚动  f 过滤  n 换配置  h 帮助 …  │
└──────────────────────────────────────────────────────────────────────┘
```

- 中英混排按**显示宽度**对齐（中文算 2 列）；窄终端自动裁剪，编码不支持 Unicode 时自动降级成 ASCII 符号，不会花屏
- **需要人工接管**（滑块/选座/付款）时底部整条变黄，告诉你现在该做什么；处理完按 `Enter` 让脚本继续

### 16.2 快捷键

| 键 | 作用 |
|---|---|
| `s` | 启动完整流程（自检 → 等开票 → 首开抢票） |
| `p` | 只跑自检 |
| `l` | 捡漏模式 |
| `x` | 停止当前任务（安全中断） |
| `↑` / `↓` | 滚动日志 |
| `f` | 显示/隐藏调试日志 |
| `c` | 清空日志面板 |
| `n` / `Tab` | 切换 `config/shows` 下的配置 |
| `Enter` | 人工接管后：确认已处理完，继续 |
| `h` | 帮助浮层 |
| `q` | 退出（运行中会先安全停止） |

### 16.3 演示模式（没有真机也能看整套界面）

```powershell
python -m tui --mock


模拟设备会完整走一遍：详情页「开售提醒」→ 约 1 秒后开售 → 点购票 → 选场次 → 选票档 → 选数量 → 勾观演人 → 提交 → 待付款页。
面板上的状态、分步耗时全部来自真实流程代码，可以直接用来熟悉界面。演示模式**不会**操作真手机，也**不会**真的下单。

### 16.4 两种入口怎么选

| 场景 | 用哪个 |
|---|---|
| 日常开票、想看实时状态 | `python -m tui` |
| 脚本化 / 远程 / 只看日志文件 | `python main.py --config ...` |
| 第一次装好先熟悉界面 | `python -m tui --mock` |

两个入口共用同一套 `core/` 逻辑，行为、退出码、安全红线完全一致。

### 16.5 TUI 实现说明（不需要第三方依赖）

- 全屏、按键、颜色全部用**标准库**：`[?1049h` 切备用屏、`msvcrt`(Windows)/`termios`(POSIX) 读键、ANSI 上色；没有引入 curses / textual / rich
- 渲染是纯函数 `tui/views.py::render_frame`，给定宽高和状态就能算出整屏字符，方便测试与截图
- 后台抢票线程与界面解耦：`tui/runner.py` 只复用 `core/` 的流程，阻塞点换成 `stop_event` / `human_event`
- 相关测试：`tests/test_tui.py`（渲染/状态桥接/模拟设备/演示模式端到端）、`tests/test_tui_app.py`（应用层渲染与按键）

---

## 17. 图形界面（GUI）

不想用命令行也不喜欢终端界面时，用图形控制台：

```powershell
python -m gui                                   # 打开图形界面
python -m gui --config config/shows/xxx.yaml    # 指定某一份配置
python -m gui --mock                            # 演示模式：内置模拟设备，不需要真机
```

Windows 上也可以直接双击仓库根目录的 `run_gui.bat`（真机）或 `run_gui_mock.bat`（演示）。

### 17.1 界面结构

- **顶部**：品牌标题、演示模式标记、运行状态徽章
- **左栏（可滚动）**：任务卡（配置下拉、平台/演出/开票/票数/观演人/座位，启动·自检·捡漏·停止四个按钮）、实时指标卡（点击链路 ms、尝试次数、风控计数 0/3 带进度条、当前阶段）、分步耗时卡（两列）
- **右侧**：状态时间轴（就绪 → 等待 → 购票 → 场次 → 票档 → 数量 → 观演 → 提交 → 付款）+ 运行日志（按级别着色、自动滚动开关）
- **底部**：操作结果提示；需要人工接管时，这里会出现「已处理，继续」按钮

### 17.2 视觉风格

参考 recent.design 的克制风格：中性灰底 `#F5F5F4`、纯白卡片、1px 浅描边、8px 圆角、不用阴影；
强调色只有一个（近黑 `#0A0A0A`，用于主按钮与选中态），语义色（绿/黄/红/蓝）只在状态与日志级别里出现。
字体用「Microsoft YaHei UI + Consolas」组合，数字走等宽。

### 17.3 实现说明

- **纯标准库 tkinter**，不引入 PyQt / Electron / 浏览器内核，`requirements.txt` 不变
- 卡片、胶囊按钮、时间轴、进度条、徽章都是 Canvas 自绘（`gui/widgets.py`），因为 tkinter 原生控件在 Windows 上外观过旧
- 界面每 120ms 读一次 `AppState` 快照刷新；业务跑在后台线程，UI 不阻塞，任务可随时停止
- 复用 `tui/runner.py` 作为流程驱动器，`core/` 一行未改

### 17.4 三种入口怎么选

| 场景 | 用哪个 |
|---|---|
| 想看清楚每一步、点按钮操作 | `python -m gui` |
| 纯终端 / SSH 远程 | `python -m tui` |
| 脚本化、只看日志文件 | `python main.py --config ...` |

三者共用同一套 `core/`，行为、退出码、安全红线完全一致。

---

## 18. 打包成 exe

不想装 Python 的机器上，可以直接用打好的可执行文件。

### 18.1 用现成的

```text
dist/TicketBot/
├── TicketBot.exe      ← 双击运行
├── _internal/         ← 运行时依赖，不要删
├── config/            ← 首次运行自动生成，改这里的 yaml
├── selectors/         ← 首次运行自动生成，抓完控件改这里
└── logs/              ← 运行后自动生成
```

整个 `dist/TicketBot/` 目录一起拷到目标机器即可（**不能只拷 exe**）。
首次运行会在 exe 旁边生成 `config/`、`selectors/`、`logs/` 三个目录，之后改配置就改 exe 旁边的文件。

### 18.2 自己重新打包

```powershell
python -m pip install pyinstaller
python tools/make_logo.py        # 生成图标（如果还没生成）
python tools/build_exe.py        # 单目录版（推荐，启动快）
python tools/build_exe.py --onefile   # 单文件版（一个 exe，启动稍慢）
```

### 18.3 踩过的两个坑（改代码时注意）

1. **exe 文件名必须是 ASCII**。PyInstaller 的 bootloader 在中文文件名下会启动失败，弹窗报
   `Failed to start embedded python interpreter!`。所以 exe 叫 `TicketBot.exe`，界面标题仍是中文。
2. **不要 exclude 标准库 `email` / `http` / `html` / `xmlrpc`**。`urllib.parse` 会间接 import 它们，
   排掉之后运行期报 `ModuleNotFoundError: No module named 'email'`。`tools/build_exe.py` 的 EXCLUDES 里已经避开了。

另外 `app_launcher.py` 会捕获所有未处理异常写进 exe 旁边的 `crash.log`，
打包版出问题时先看这个文件。

### 18.4 关于杀毒软件误报

PyInstaller 打的包偶尔会被杀软标记。这是打包器的通用问题，不是本项目特有。
如果被拦，可以：加白名单 / 改用单目录版（误报更少）/ 自己在目标机上用源码跑。



