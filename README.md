# Ticket-Get-Evo

个人自用的安卓真机抢票助手：在**本人手机、本人账号**上通过 `scrcpy` + `uiautomator2` 完成「点购票 → 选场次 → 选票档 → 选数量 → 核对观演人 → 提交订单」全链路 UI 自动化。**不做接口逆向、不自动付款、不拖滑块验证码**。

---

## 核心特性

- **现代桌面端（v2.x）**：基于 PyWebView2 + React/TypeScript 的控制台，支持场次管理、实时日志时间轴、运行历史与内置版本检查更新。
- **零 OCR 极速链路**：预热缓存坐标、单帧快照复用与 `scrcpy` 毫秒级触控/像素探测；支持 `session_indices` / `price_indices` 按容器序号直击，跳过 OCR。
- **高并发容错与安全盾秒识别**：点确定卡在选票页自动补点或切换备选票档/场次，加载过渡态动态延长等待且超时严禁盲滚；秒级识别 `ContainerActivity` 安全盾并响铃转人工。
- **稳妥捡漏引擎**：`scrcpy` 极速下拉刷新、精确周期控时与睡眠窗口像素高亮提前唤醒，守住防风控下限。
- **多平台可插拔**：通过 `selectors/platforms.yaml` 与 `selectors/<平台>.yaml` 解耦控件定位（当前 `damai` 已就绪）。

---

## 快速开始

### 方式一：安装包（推荐）

前往 [GitHub Releases](https://github.com/T4ngent131/Ticket-Get-Evo/releases) 下载最新 `TicketBot-Setup-*.exe` 安装运行；手机开启**开发者选项 + USB 调试**并连接电脑即可。

### 方式二：源码运行

```powershell
# 1. 安装依赖并初始化手机 ATX-Agent（首次）
python -m pip install -r requirements.txt
python -m uiautomator2 init

# 2. 启动桌面端
python app_launcher.py

# 或使用命令行（CLI）
python main.py --config config/shows/example.yaml --precheck-only   # 仅自检
python main.py --config config/shows/example.yaml --now             # 忽略开票时间立即执行
python main.py --config config/shows/example.yaml --leak-only       # 直接进入捡漏
python main.py --config config/shows/example.yaml --auto-leak       # 首开失败自动转捡漏
```

---

## 配置与控件维护

- **场次配置**：放在 `config/shows/<场次>.yaml`，字段说明见 `config/schema.md`，示例见 `config/shows/example.yaml`。支持通过 `session_indices` / `price_indices`（1-based 序号）实现零 OCR 选票。
- **控件回填**：若 App 改版导致定位失效，手机停在目标页面后执行 `python tools/dump_ui.py`，将 `logs/dump_*.txt` 中的 `resourceId` 回填至 `selectors/damai.yaml` 即可，无需修改 `core/` 代码。

---

## 安全红线与退出码

- **硬编码红线（不可关闭）**：`BUYING` 重试间隔 `>= 300ms`、捡漏间隔 `>= 2.0s`；连续命中 3 次风控标记立即停机；观演人数必须与购票数量一致才允许提交；进入付款/滑块/选座页一律响铃转人工。

| 退出码 | 含义 |
|---|---|
| `0` | 成功进入待付款页，或人工接管完成 |
| `2` | 自检未通过（设备/App/页面/配置） |
| `3` | 售罄或捡漏结束未命中 |
| `4` | 触发风控保护停机（当天请勿再高频重试） |
| `1` | 其他异常（详见 `logs/` 下日志堆栈） |

---

## 目录结构与开发验证

```text
├── app_launcher.py   # 桌面端入口（PyWebView2 + 本地 API）
├── main.py           # CLI 入口
├── core/             # 核心状态机、驱动层、scrcpy 帧流、捡漏与更新器
├── gui/              # 桌面端壳与托盘/弹窗组件
├── ui/               # React + TypeScript + Tailwind 前端源码
├── selectors/        # 平台注册表与控件定位表
├── config/           # 配置说明与场次配置
├── tools/            # dump_ui / dry_run / build_exe 打包脚本
└── tests/            # 全量单元测试
```

```powershell
# 运行全量单元测试（无需真机）
.\.venv\Scripts\python.exe -m unittest discover -s tests -q

# 构建桌面端安装包
.\.venv\Scripts\python.exe tools/build_exe.py --installer
```

---

## 免责声明

本工具仅供个人学习与本人账号真机辅助使用，严禁用于任何商业代抢、囤票转售、接口逆向或绕过风控行为；使用本工具产生的一切账号与交易风险由使用者自行承担。
