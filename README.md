# 本机订阅额度分配器

运行 `python3 allocator.py`。另一个终端执行 `python3 client.py` 查看实时快照。
要求 PATH 中有已登录的 codex 和 codexbar。仅监听 127.0.0.1:18763。
本机后端从 ~/.subscription-allocator/token 读取 Bearer 令牌，勿发送至前端。
GET /v1/quotas 返回各窗口剩余百分比、Unix 秒重置时间和派单状态。
POST /v1/claim 接受 {"eligible":["codex","claude","spark"]}。每次成功消耗一次启动机会，包括调用方随后失败的情况。
审批后由 worker 调用 client.wait_for_slot(lambda: ["codex","claude"])，用返回的池启动一个任务。调用方负责模型映射、任务去重和并发上限，只传已批准且空闲的池。无可选池时请先在调用方等待。

每轮采集完成后等 30 秒，快照 90 秒过期。重置后需读到新窗口。每个窗口按单任务预估百分点乘剩余秒数除以剩余百分点估算间隔，取最长值，最低 30 秒。不能保证实际消耗。配置修改后重启。

可选 ~/.subscription-allocator/config.json 示例

```json
{"cost":{"codex":0.1,"claude":0.2},"commands":{"vendor":["/absolute/path/to/read-quota"]}}
```

命令仅使用本机可信程序，输出 JSON，例如 {"updatedAt":1798388500,"primary":{"usedPercent":9,"resetsAt":1798929502}}。支持 primary、secondary、tertiary，属于同一池的共同限制。独立模型分池。缺失时间或比例不会派单。不要直接混用账单余额与订阅额度。

## 单页看板

[GitHub Pages 演示](https://8iops.github.io/subscription-allocator/) 使用模拟数据。启动采集器后在同一台电脑打开 http://127.0.0.1:18763/ 查看真实用量。仅 docs 目录用于发布。页面不持有派单令牌。本机只读数据可被本机其他进程访问，请在可信的个人电脑上运行。

Codex 使用 app-server，Claude、Gemini、Antigravity 使用 CodexBar，Spark 只认独立限额。没有登录或未返回有效窗口的服务会显示暂无数据。采集器运行期间按分钟将每个池最低的窗口余量保存到 ~/.subscription-allocator/history.db，保留七天。页面显示最近 1、6 或 24 小时。关闭进程会停止采集。
