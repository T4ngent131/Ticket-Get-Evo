# 本项目工作规则（从实际踩坑里总结，不是通用套话）

> 优先级高于「尽快做完」。每条都对应一次真实事故，违反前先想清楚代价。

## 一、循环 / 生成脚本：先小跑，再全跑

**事故**：`tools/make_logo.py` 里 `while tick < 352: ... top += 18` —— 判据变量和递增变量不是同一个，
死循环。我连续重跑、重定向到 /dev/null、写日志文件去「找输出」，堆积了 10 个挂起后台任务，
打满 job 配额，一小时打了水漂。

规则：
1. 任何带 `while` / `for` 的生成脚本，第一次运行必须 `timeout 30`，且**用最小参数**（小尺寸、少样本）。
2. 输出「看不到」时，先怀疑进程没结束，而不是怀疑输出被吞：`timeout 5` + `echo RC=$?`。
   看到 `RC=124` 就是超时，不是没输出。
3. 脚本挂起立刻 `job_kill`，不要让挂起任务累积。同时跑的后台任务不超过 3 个。

## 二、打包 / 启动失败：先让报错说话

**事故**：PyInstaller 打的 `抢票框架.exe` 双击闪退、无任何输出。我先后试了 Start-Process、
cmd start、bash 后台、换 ASCII 目录……四五轮才想到打一个 `--console` 版本，
一行就看到 `Failed to start embedded python interpreter!`（中文 exe 文件名导致）。

规则：
1. GUI 程序启动失败，**第一步**就是：`pyinstaller --console` 打一个调试版，直接看 stderr。
   不要猜启动方式，不要猜路径。
2. GUI 程序必须有全局异常兜底，写进 exe 旁边的 `crash.log`（`app_launcher.py` 已实现）。
3. PyInstaller 相关两条硬约束，改 `tools/build_exe.py` 时不许动：
   - exe 文件名必须 ASCII（`TicketBot.exe`）
   - EXCLUDES 里不许排 `email` / `http` / `html` / `xmlrpc`（urllib 间接依赖）

## 三、工具调用：合并，不要单步

**事故**：整场几十次 `run_code` 只做一件小事（查一个 PID、echo 一句、读一个行号），
每次都是一个完整往返。插件提示了十几次「把独立操作放进同一个 Promise.all」，没完全照做。

规则：
1. 无依赖的查询一律 `Promise.all` 放进同一个程序：查进程 + 查目录 + 读文件头，一次拿全。
2. 依赖的也放同一个程序里用两次 await，不要拆成两轮。
3. 调工具前先自问：这一步要拿到什么？能不能和下一步合并？答不上来就别调。
4. 同一个文件不重复读；已确认的信息不重复验证。

## 四、截图 / 时序类验证：先量时长再定等待点

**事故**：GUI 模拟流程只跑约 4 秒，我 `sleep 3` 再截图，拿到的永远是「已结束」。
重试了三四次才想到在 0.9 秒处截。

规则：
1. 要截「运行中」的状态，先跑一次测出流程真实时长，再把等待点定在 30% 左右。
2. 截不到就对时序建模，不要靠调 sleep 数值反复试。

## 五、失败两次必须停

**事故**：logo 死循环和 exe 闪退，都是「同一做法失败 ≥2 次仍在试」。

规则：
1. 同一做法连续失败两次，立刻停下，换思路或向用户说明卡在哪，不许第三次照旧重试。
2. 报错先读完整错误信息，读不到就想办法让它吐出来（console 版、crash.log、`RC=$?`）。

## 六、收尾

做完给三项：做了什么（含路径）、怎么验证、还有什么没做。不确定就说不确定。

## 七、GUI 设计体系与禁止原生控件红线

所有现有与后续新增的 `gui/` 界面与弹窗，必须统一使用自绘/封装的现代浅色控件体系：
- 控件库（`gui/widgets.py`）：`Card`、`Pill`、`ToggleSwitch`、`SlimScrollbar`、`ModernEntry`、`ModernSelect`、`SegmentControl`、`ChipGroup`、`Badge`、`ActionBanner`。
- 弹窗库（`gui/dialogs.py`）：`ask_text`、`ask_confirm`、`show_info`、`apply_window_icon`。
- **禁止**在 `gui/` 中使用 `simpledialog`、`messagebox`、`tk.Checkbutton`、`tk.Radiobutton`、`tk.Button`、`tk.Scrollbar`、`tk.OptionMenu`、`tk.Spinbox`、`tk.Menu`，以及在 `gui/widgets.py` 之外直接实例化裸 `tk.Entry`（统一用 `ModernEntry`）。系统文件选择器 `filedialog` 允许用于选择本地文件。
- 每个 `tk.Toplevel` 必须调用 `apply_window_icon(self)`。该红线由 `tests/test_gui.py` 的 AST 单元测试自动门禁校验。

## 八、版本发布规范

- 小改动与 UI 修复统一按 `0.0.x` 递增补丁号（如 `1.0.0 → 1.0.1 → 1.0.2`），同步更新 `core/version.py`、`pyproject.toml`、`tools/installer.iss`。
- 每次发版使用 `tools/build_exe.py --installer` 重新构建安装包，并创建新的 GitHub Release Tag（不覆盖旧 Release，确保已安装客户端可触发在线静默升级）。
- 每次完成代码改动并测试通过后，默认自动提交并推送至 `origin/main`（保持工作区干净）。
