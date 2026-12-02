# 场次配置字段说明（config/shows/<场次>.yaml）

> 加载器：`core/config_loader.py` 的 `load_config()`。任何一项校验不通过都会抛 `ConfigError` 并直接退出，不会带着错配置开跑。

## 顶层结构

| 字段 | 类型 | 必填 | 校验规则 | 说明 |
|---|---|---|---|---|
| `platform` | str | 是 | 必须是 `selectors/platforms.yaml` 里注册的 key | 平台 id，如 `damai`；包名由注册表提供，config 里不写包名 |
| `show.name` | str | 是 | 非空 | 演出全名，仅日志/文件名用 |
| `show.keyword` | str | 是 | 非空，且 precheck 时必须出现在当前详情页文本中 | 防停错页面 |
| `show.sale_time` | str | 是 | 可解析为 `%Y-%m-%d %H:%M:%S`，且未过期（过期只警告不拦截，捡漏要用） | 开票时间，Asia/Shanghai |
| `target.sessions` | list[str] | 是 | 至少 1 个，按优先级排序 | 场次文字，与 App 显示逐字一致 |
| `target.prices` | list[str] | 是 | 至少 1 个 | 票档文字，如 `"680"` 或 `"680元"`，以 App 实际显示为准 |
| `target.quantity` | int | 是 | 1-4，且必须等于 `len(viewers)` | 人数对不上直接报错退出（防提交单人票的硬校验） |
| `target.fallback` | bool | 否，默认 false | — | true=场次/票档售罄时自动试下一个优先级 |
| `viewers` | list[str] | 是 | 每项非空 | 与大麦 App 内已实名观演人逐字同名 |
| `seat.mode` | enum | 否 | 只能是 `no_seat`/`manual` | `manual`=到选座页转人工。本期不实现自动选座；`flow_profile: seat_first` 的平台默认值为 `manual` |
| `strategy.preheat_seconds` | int | 否，默认 60 | 10-600 | 提前停到详情页待命的秒数 |
| `strategy.early_ms` | int | 否，默认 200 | 钳制到 0-500 | 提前触发补偿延迟 |
| `strategy.retry_interval_ms` | int | 否，默认 400 | 钳制到下限 300、上限 2000 | 首开重试间隔（安全红线，配置写得再小也按 300ms 执行） |
| `strategy.retry_timeout_s` | int | 否，默认 90 | 10-600 | 首开重试总超时，超时转捡漏询问 |
| `strategy.leak_interval_s` | int/float | 否，默认 3 | 下限 2 | 捡漏轮询间隔 |
| `strategy.leak_duration_min` | int | 否，默认 30 | 1-240 | 捡漏最长持续 |
| `strategy.leak_refresh` | enum | 否，默认 pull | `none`/`pull` | 捡漏每轮刷新方式（`pull`=下拉刷新） |
| `human.beep` | bool | 否，默认 true | — | 接管/成功时响铃（Windows 用 `winsound.Beep`） |
| `human.launch_scrcpy` | bool | 否，默认 false | — | 启动时尝试拉起 scrcpy，失败只警告 |
| `device.serial` | str | 否，默认空 | — | 空=默认 USB 设备；双机时填 `adb devices` 里的序列号 |
| `platform_extra` | dict | 否，默认 `{}` | 必须是映射 | 平台特有字段一律放这里，不许改顶层结构 |

## 重要约束

1. **不再支持 `device.package`**：包名从 `selectors/platforms.yaml` 按 `platform` 读取；旧配置里写了也只警告并忽略。
2. **`target.quantity` 必须等于观演人数量**，这是防提交单人票的硬校验。
3. **重试间隔硬下限 300ms**：`strategy.retry_interval_ms` 小于 300 会被钳到 300 并打 WARN，运行期还会再钳一次，无法绕过。
4. 未注册平台、缺字段、YAML 语法错误都会在启动时直接失败，不会开跑。

## 最小可用示例

```yaml
platform: "damai"
show:
  name: "示例歌手巡演-广州站"
  keyword: "示例歌手"
  sale_time: "2026-01-01 12:00:00"
target:
  sessions: ["2026-01-10 周六 19:30"]
  prices: ["680"]
  quantity: 2
  fallback: false
viewers: ["张三", "李四"]
seat:
  mode: "no_seat"
strategy:
  preheat_seconds: 60
  early_ms: 200
  retry_interval_ms: 400
  retry_timeout_s: 90
  leak_interval_s: 3
  leak_duration_min: 30
human:
  beep: true
  launch_scrcpy: false
device:
  serial: ""
```
