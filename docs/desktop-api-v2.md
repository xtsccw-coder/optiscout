# Optiscout v2 桌面后端接口

这些接口只由原生桌面窗口使用。普通浏览器打开 `optiscout web` 时接口不存在，仍然只有只读页面接口。

## 会话和通用规则

桌面子进程启动后，通过原生管道返回一次性 `session_token`。窗口只把令牌交给本机面板页，页面读取后立即从 `window` 上删除。请求必须发送 `X-Optiscout-Session` 和 `Content-Type: application/json`。请求只接受 `127.0.0.1`，也会校验 `Origin`。写入、执行和应用操作没有令牌时返回 `403`。

确认令牌绑定请求内容和当前配置，五分钟后失效，使用一次后立即失效。所有路径必须是绝对路径，所有模型响应和日志都会先脱敏。

## 模型通道

`GET /api/v2/providers` 返回可用通道、服务地址 `base_url`、模型名、密钥是否已配置和推荐角色，不会返回完整密钥。

`POST /api/v2/providers/test` 请求示例是 `{"name":"openai_compat","settings":{"base_url":"http://127.0.0.1:11434/v1","model":"llama3"}}`。返回 `ok`、`latency_ms`、`model_used`、`message_zh` 和 `fix_hint_zh`。

`POST /api/v2/providers/save` 请求包含 `name`、`settings` 和 `roles`。API 密钥单独写入用户目录的 credentials 文件，不进入 `config.local.json`。

## 检查任务

`POST /api/v2/jobs/analyze` 请求包含 `target`、`goal` 和 `allow_network`。`goal` 可为 `audit`、`libs` 或 `speed`。`speed` 只有同时提供 `allow_network:true`、`profile_cmd` 并确认后才会执行测速命令。

联网请求第一次返回 `status: needs_confirmation`、`summary_zh` 和 `confirm_token`。确认后再次发送相同请求并带令牌，返回 `job_id`、`run_id` 和阶段进度。轮询 `GET /api/v2/jobs/{job_id}`。

`POST /api/v2/jobs/{job_id}/cancel` 终止整个子进程树。Windows 使用 Job Object 管理进程树。

## 试改和应用

`POST /api/v2/fixes/prepare` 请求 `run_id` 和 `candidate_id`，返回计划编号、目标目录 `target`、摘要 `content_digest`、允许范围 `allowed_scope`、删除清单 `allow_delete`、验证命令 `commands_to_run`、原版对照标志 `has_comparison`、风险和 `workspace_mode`。窗口在试改前展示范围与实际命令，确认后再启动。Git 项目使用 `git_worktree`，普通文件夹使用 `local_backup_copy`。

`POST /api/v2/fixes/run` 请求 `run_id`、`plan_id` 和 `confirm_token`，只接受当前桌面会话刚刚生成的计划。

`GET /api/v2/fixes/{run_id}/{plan_id}/result` 返回结构化差异、检查、指标和复核结论。复核结论包含 `verdict`、`review_mode`、`summary_zh` 和 `issues`。计划还没开始试改时，每次查询都会返回新的 `confirm_token`，窗口刷新后可以接着操作。

`POST /api/v2/fixes/apply` 会再次核对 Git HEAD、批准计划、差异摘要和验证记录。Git 成功后默认清理 worktree 和分支。普通文件夹先备份原文，再原子写回。

`POST /api/v2/fixes/rollback` 只适用于普通文件夹，使用应用结果返回的 `rollback_token` 恢复备份。仅在原窗口会话中可用。

`POST /api/v2/fixes/discard` 删除尚未应用的试改副本，不会修改项目原文件。

## 错误

- `400` 请求结构、路径或配置无效
- `403` 缺少会话令牌、会话已关闭或确认令牌失效
- `404` 任务或结果不存在
- `413` 请求体超过 64 KiB
- `500` 任务执行失败，详细错误保存在本地运行记录
