# optiscout

先找出代码里值得改的地方，再查标准库、现成库和同类项目，最后给出带出处的中文建议。第一批实现了 `scan → scout → report`。工具不会自动修改目标源码、提交或推送。显式启用基线时，你提供的命令会在目标目录执行。

**权限提醒**　Codex 和 agy 默认使用完全权限。分析员在目标项目内只读浏览，程序对每次调用前后的目标目录做哈希和 Git 状态比较。发现改动会停止、报警、保留现场并作废该次答卷，绝不自动回滚。这是事后检测，不能阻止改动，也无法判定改动来自谁。运行期间请避免同时编辑目标。对于不可信项目，请先使用离线或预演模式。

## 安装和离线体验

需要 Python 3.12，只用标准库。在项目根目录运行，无须安装包。Git 用于读取版本信息，GitHub CLI 可选。Windows 下也可以使用 `optiscout.cmd` 或 `python -B optiscout.py`。

```powershell
python -B -m optiscout doctor
python -B -m optiscout run tests/fixtures/sample_project --config tests/fixtures/fake.json --offline --run-dir runs/sample
python -B -m unittest discover -s tests -v
```

打开 [演示报告](runs/sample/report.md)。这个示例用固定的模型答卷和搜索数据，展示了缓存替换、去重、重试取舍和竞品反馈。示例链接和统计值只用于演示。报告和本机配置均已忽略，首次使用要先生成报告。

## 常用命令

```powershell
python -B -m optiscout --help
python -B -m optiscout run . --dry-run --run-dir runs/preview
python -B -m optiscout scan . --offline --run-dir runs/local
python -B -m optiscout report runs/local
python -B -m optiscout scout runs/sample --only C02 --config tests/fixtures/fake.json --offline
python -B -m optiscout report runs/sample --only C02
```

| 命令 | 用法 |
|---|---|
| `doctor` | 检查可执行文件、必要脚本、agy 签名和本地代理地址。只读本机端口表，不请求模型或检查账号额度 |
| `scan <目录>` | 读取项目画像，启用分析员时生成并核实候选 |
| `scout <运行目录>` | 从已有画像和候选查找参考、对比竞品、形成卡片 |
| `report <运行目录>` | 读取本地记录，重新生成中文报告。未查参考的候选会标为待评审 |
| `run <目录>` | 顺序执行上述三步。同一目标和参数使用相同 `--run-dir` 可以续跑 |
| `probe github "python cachetools"` | 试查一次。还支持 `probe pypi tenacity`、`probe npm "lru cache"`、`probe web "python lru"`。web 会使用模型 |
| `plan`、`improve` | 接口占位，分别计划在第二批和第三批开放 |

**真实执行可能消耗模型额度并把源码片段发送给所选模型。** 先用 `--dry-run` 查看提示词和净化结果。没有真实模型时可以将分析、查词、评审角色分别设为 `none`。没有分析结果时仍可生成项目画像和项目级检索词。

- `--offline` 禁用真实模型、联网检索及基线命令，可以使用本地缓存和 fake。`--dry-run` 连 fake 都不调用，已有正式运行的预演写到其 `preview/`。首次预演没有模型候选，只生成画像和项目级查询。可对已有运行执行 `scout <运行目录> --dry-run` 查看逐项查询。
- `--only C01` 限定候选。`--max-candidates 5` 限制处理数量。项目级比较单独进行。
- `--baseline --test "python -B -m unittest discover -s tests" --bench "python -B bench.py" --timeout 120` 显式执行可信的基线命令。也可在配置的 `baseline` 中指定命令字符串或参数数组。仅提供命令不会自动执行。不会运行画像猜测的命令和模型提出的验证命令。
- 独立调用 `scan`、`scout`、`report` 会重跑该阶段，成功的检索可复用缓存。目标内容变化后请重新 `scan` 或新建运行。`run` 续跑使用上次快照，不监视文件变动。同一目录请勿同时启动两个流程。

## 两层配置

[config.default.json](config.default.json) 是发布默认值。启动时递归合并根目录的 `config.local.json`，数组整体替换。`--config <文件>` 可指定另一份本地层，适合隔离测试。本地层必须带 `schema_version`。例如只读、不使用任何真实模型的配置如下。

```json
{
  "schema_version": 1,
  "record_root": "runs",
  "roles": {"analyst": "none", "scout": "none", "judge": "none"},
  "private_terms": ["internal-project"],
  "public_terms": ["cachetools"],
  "search": {"providers": ["github", "npm"], "project_hints": ["python cli"]}
}
```

默认记录根目录是 `~/.optiscout/runs`。每次运行新建 `YYYY-MM-DD_HHMMSS_目标名`，重名时加编号。`state.json` 记录状态，`profile`、`candidates`、`queries`、`references`、`report` 都有 JSON，默认仅生成最终报告 Markdown，`--verbose-md` 可额外生成中间摘要。`calls/` 保存本地提示词、答卷与断点，`search_cache/` 保存检索结果，`log.txt` 记录阶段和错误类型。

| 后端 | 配置和限制 |
|---|---|
| `codex_exec` | 公开默认分析员、规划者和执行者。使用 PATH 或 `backends.codex_exec.exe`，直接运行 Codex CLI。默认全权限，可设置 sandbox |
| `codex_script` | 本机可选。配置 `exe`、`task_script`、`via`，由本机脚本处理线路和默认速度档 |
| `antigravity` | 默认查词、评审和将来的复核者。仅支持能核验 Google LLC 签名的 Windows 官方 agy.exe |
| `claude` | 可选，清理继承的会话变量，排除用户级设置 |
| `magpie` | 必须显式配置回环地址 `base_url` 和 `model`，例如 `pick:deepseek,kimi`。每次现查并排除禁用渠道 |
| `fake` | [离线样例](tests/fixtures/fake.json) 展示固定应答、按编号应答及模拟搜索数据 |

默认角色由 `roles` 指定，名称是 `analyst`、`scout`、`judge`、`planner`、`executor`、`reviewer`。到 improve 执行前才校验执行者与复核者必须来自不同家族。`compare` 任务交给 judge，`web` 任务交给 scout。可在 `search.providers` 启用模型网页搜索，在 `search.code` 启用可选的 GitHub 代码检索。

## 安全边界

- 只有技术白名单内的词可以发往检索接口。当前用户名、主机名、目录名、远端仓库名称和 `private_terms` 优先拦截。可将确认公开的英文技术词加入 `public_terms`。原始查询只在本地留档。查不到冷门词时先看 `queries.json`。
- 仓库文本、外部描述和模型答卷都是不可信数据。不会克隆、下载或运行外部项目。普通参考链接须命中本次候选结果，标准库限已知官方文档站点。GPL/AGPL 只借思路，许可结论还需人工确认。
- agy 每次实际启动前检查签名，用命名互斥量串行，两次调用之间至少留 10 秒。不读取其用户数据、不抽取凭据、保留系统网络代理设置。magpie 禁用 Gemini、Google、Antigravity、Vertex、auto/ 和 openai/ 渠道。
- 报告和日志对疑似密钥做遮蔽。**运行目录仍属于敏感材料**，可能包含私有源码、查询原文和模型原始输出。请保存在受控位置，勿直接发布。技术词过滤只管公开检索，不能阻止授权的模型服务看到输入，也不能证明模型自带搜索工具完全遵循提示词。

详见[设计文档](docs/design.md)和[路线图](docs/roadmap.md)。

## 后端对接

`--json` 可置于命令前后。成功时标准输出只有一个 JSON 对象，失败时返回非零退出码，原因和处理建议在 `error` 中。`doctor` 不打开敏感目录中的配置或脚本，网关检查只读本机端口表。`--verbose-md` 可以额外生成画像、候选、查询、参考四份 Markdown。

```python
from optiscout.pipeline import RunOptions, run_pipeline, list_runs, read_events, load_run_state

opts = RunOptions(target="tests/fixtures/sample_project", config="tests/fixtures/fake.json",
                  offline=True, max_candidates=3)
result = run_pipeline(opts)
if result["ok"]:
    print(result["report"]["summary"])
    print(read_events(result["run_dir"], after_seq=0))
```

`state.json` 包含阶段、进度和篡改警报。`events.jsonl` 按递增序号记录脱敏事件。`report.json` 提供前三项、完整卡片、替换清单、竞品、未核实项和驳回项。每条建议都说明问题、收益、代价。下一步命令供第二批计划功能接入，当前尚不能生成计划。

候选检索词一次生成，判定按 `judge_batch_size` 分批，每批最多 5 项。`max_feature_gaps` 独立控制竞品差距条数。`search.web_timeout` 默认 180 秒。`json_repair_retry` 默认允许一次格式修复，限额错误和超时不重试。Codex 沙箱支持 `full`、`write`、`read` 及其 CLI 长名称。agy 的时间戳位置和互斥量可配置，默认间隔 10 秒。
