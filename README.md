# optiscout

先找出值得改的代码，再查标准库、现成库和同类项目，最后给出带出处的中文建议。完整侦察按 `scan → scout → report` 运行。之后可以定期巡逻，也可以让模型在独立副本里试改。**只有你运行 adopt，改动才会进入当前分支。工具不会推送。**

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
| `patrol <目录>` | 首次建立基线，此后比较工作区和已跟踪的公开参考。加 `--broad` 立即扩大搜索 |
| `dismiss <变化编号> [理由] --run-dir <巡逻目录>` | 压住这一条变化。新版本等实质证据仍可重新提醒 |
| `plan <运行目录> [--only C01]` | 从已核实候选生成待审批任务书。默认取推荐榜第一项，也可用 `--from-patrol P01` 选择巡逻变化 |
| `approve <计划编号> --run-dir <运行目录>` | 批准当前版本的任务书，绑定涉及文件的摘要与 Git HEAD |
| `reject <计划编号> [理由] --run-dir <运行目录>` | 驳回任务书并保留理由 |
| `improve <运行目录> <计划编号>` | 从已批准的 Git 提交建独立工作树，试改、检查、请另一家模型审查。再次执行可续跑 |
| `adopt <运行目录> <计划编号>` | 把通过审查的改动快进合并到当前分支 |
| `discard <运行目录> <计划编号>` | 删除本次独立工作树和分支，保留证据 |

**真实执行可能消耗模型额度并把源码片段发送给所选模型。** 先用 `--dry-run` 查看提示词和净化结果。没有真实模型时可以将分析、查词、评审角色分别设为 `none`。没有分析结果时仍可生成项目画像和项目级检索词。

- `--offline` 禁用真实模型、联网检索及基线命令，可以使用本地缓存和 fake。`--dry-run` 连 fake 都不调用，已有正式运行的预演写到其 `preview/`。首次预演没有模型候选，只生成画像和项目级查询。可对已有运行执行 `scout <运行目录> --dry-run` 查看逐项查询。
- `--only C01` 限定候选。`--max-candidates 5` 限制处理数量。项目级比较单独进行。
- `--baseline --test "python -B -m unittest discover -s tests" --bench "python -B bench.py" --timeout 120` 在目标目录执行可信的基线命令。也可在配置的 `baseline` 中指定命令字符串或参数数组。仅提供命令不会自动执行。侦察阶段不会运行画像猜测的命令和模型提出的验证命令。
- 独立调用 `scan`、`scout`、`report` 会重跑该阶段，成功的检索可复用缓存。目标内容变化后请重新 `scan` 或新建运行。`run` 续跑使用上次快照，不监视文件变动。同一目录请勿同时启动两个流程。

## 巡逻和审批

下面用本地样例演示。把命令中的编号换成报告实际给出的编号。

```powershell
python -B -m optiscout patrol tests/fixtures/sample_project --offline --config tests/fixtures/fake.json
python -B -m optiscout plan runs/sample --only C02 --offline --config tests/fixtures/fake.json
python -B -m optiscout approve 001-C02 --run-dir runs/sample
python -B -m optiscout reject 001-C02 --run-dir runs/sample "需要调整"
```

首次巡逻会寻找同项目最近的成功完整记录，找不到就先做一次完整侦察。首次不提醒。以后每次都检查工作区和跟踪的参考，默认每 7 天重放净化后的公开接口查询。广搜不调用网页模型。可设 `search.track_readme` 为 `true`，跟踪 GitHub README 的功能段。仅排名、星数或 README 变化不会触发提醒。没有待评审变化时不会调用评审模型。

每次查看运行目录里的 `patrol.md` 或 `patrol.json`。默认最多列出 3 项行动建议。设置 `patrol.notify` 为 `true` 可通过本地事件流订阅 `patrol_notification`，不会向外部服务发送消息。需要驳回时用报告里的命令，也可以用 `--project <目标目录或项目键>` 选择项目。不同运行可重复使用同一编号，建议明确指定运行目录。

默认每轮最多调用模型 20 次，输入共 240000 个字符。看到「未查完」时，使用输出的续跑命令，保留原来的 `--run-dir`，可加 `--max-calls 40 --max-input-chars 480000`。续跑有新一轮预算，已完成的相同答卷不重复计费。失败、未查完、预演和发生只读变动警报的巡逻不会更新基线。项目基线及缓存保存在记录根目录的 `_projects/<项目键>/`，共享接口限流记录在 `_projects/_rate_limit.json`。

任务书在 `plans/`，审批账本单独放在运行目录的 `plan_approvals.json`。请先阅读 Markdown 和 JSON 再批准。修改任务书、涉及文件或 Git HEAD 后，原批准失效，需重新审查和批准。Python 调用方执行前应使用 `verify_plan_approval`，查看动态状态用 `list_plans`。预演只写提示词，不生成可批准计划。

执行者不能改给自己打分的脚本。指标命令和 Guard 请用计划里的内联代码，或基线里已存在、执行者改不到的脚本。比如允许修改 `main.py` 时，`python -c "import main; print(main.cached_square(4))"` 可以测它，`python main.py` 不能给它打分。请确认第 0 轮就能提取数值。验证命令可以跑这次新增的测试，任务书和终端会提醒你检查断言有没有被放宽。旧批准仍有效，遇到同类风险时请查看改进证据里的告警。

### 让模型试改，自己决定是否采纳

目标选有提交的 Git 仓库根目录，运行目录放在仓库外。把下面的目录和编号换成报告里那一份。先核对允许改动和删除的文件、验证命令、指标命令和 Guard。**批准意味着允许这些命令在你的电脑上运行。** 即使用 fake 测试，已批准的检查命令也会真正执行。只批准你信任的项目和命令。

```powershell
python -B -m optiscout approve "运行目录" 001-C02
python -B -m optiscout improve "运行目录" 001-C02
```

`approve`、`reject`、`improve`、`adopt` 和 `discard` 都支持把目录写在前面，也可以写成 `optiscout improve 001-C02 --run-dir "运行目录"`。在配置的记录目录中，计划编号只有一份时可以直接写 `optiscout improve 001-C02`。

主工作区可以有未提交的内容。试改从批准时的提交开始，不会带上这些内容。如果批准后又改了计划涉及的文件或 HEAD，需要重新定方案和批准。运行期间请暂停编辑。结束后看 `improve/001-C02/evidence.md`，按其中的人工验收项检查。网页面板只展示结果和命令。

- 满意时，先确认当前分支正确、工作区干净、HEAD 仍是原提交，再运行 `python -B -m optiscout adopt "运行目录" 001-C02`。
- 不想要，或采纳后想清理，运行 `python -B -m optiscout discard "运行目录" 001-C02`。它会删除独立工作树，里面手工改过但未提交的内容也会丢失。已经采纳的代码会保留，且状态保持为已采纳并记录工作树已清理。
- 看到 `partial` 就按提示续跑。模型预算按计划累计，预算耗尽时续跑命令会建议更高的上限。只读审查超时或答复格式不对时，可以只重试审查。写入中断或发现异常改动时，先检查现场，工具不会自动重派执行者。
- 独立工作树中只要出现符号链接、目录联接、其他重解析点或硬链接，改进就会停止。确认不需要现场后再用 `discard`，它会先摘掉工作树里的链接，保留外部目标文件。

配置里的 `improve` 可以调整上限。默认每轮最多 20 个文件、增删合计 1000 行，禁止二进制文件。可用 `protected_paths` 追加保护规则。默认最多返工 2 次，每条检查命令限时 120 秒。需要实测时，计划可带 `metric`，默认最多实验 8 轮；每轮会记录执行者的尝试摘要（`attempt`），向下一轮执行者传入精简历史和已失败尝试列表（`tried_and_failed`），避免重复相同改法。已有保留改进后连续 `stop_after`（默认 3）轮未进一步改善即提前结束实验进入最终验证；尚无任何保留改进时，连续 `pivot_after`（默认 3，兼容旧配置键名 `fork_after`，两者同写以 `pivot_after` 为准）轮无进展会向下一轮发送换思路信号（不改分支名、不切分支），换思路后再连续 `pivot_after` 轮仍无突破则停止实验（无改进时最多跑 2×`pivot_after` 轮，仍受 `max_rounds` 硬上限约束）。进入最终验证和审查前，程序会将保留改动整理为单个提交（`optiscout: <计划标题>（计划 <编号>）`）。总时限默认 3600 秒，模型预算 16 次、输入 480000 字符。详见[指标格式和安全边界](docs/design.md#4-improve-改进第三批)。

### 手动设置 Windows 定时巡逻

需要定时运行时，由你打开「任务计划程序」，选择「创建基本任务」，设置每天或每周触发，操作选「启动程序」。程序填写本机 Python 3.12 的完整路径，参数填写 `-B -m optiscout patrol "目标项目完整路径" --config "配置文件完整路径"`，起始目录填写 optiscout 所在目录。可先加 `--offline` 用假配置试跑。请自行确认真实调用预算。工具不会注册计划任务、开机自启或修改注册表。

## 两层配置

[config.default.json](config.default.json) 是发布默认值。启动时递归合并根目录的 `config.local.json`，数组整体替换。`--config <文件>` 可指定另一份本地层，适合隔离测试。本地层必须带 `schema_version`。例如只读、不使用任何真实模型的配置如下。

```json
{
  "schema_version": 1,
  "record_root": "runs",
  "roles": {"analyst": "none", "scout": "none", "judge": "none"},
  "private_terms": ["internal-project"],
  "public_terms": ["cachetools"],
  "search": {"providers": ["github", "npm"], "project_hints": ["python cache deduplication"]}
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

默认角色由 `roles` 指定，名称是 `analyst`、`scout`、`judge`、`planner`、`executor`、`reviewer`。到 improve 执行前才校验执行者与复核者必须来自不同家族。`compare` 任务交给 judge，`web` 任务交给 scout。可通过 `backends.<后端>.roles.<角色>` 或顶层 `role_options.<角色>` 按角色覆盖 `model` 和 `effort`（默认 `antigravity` 对 `scout` 使用 `Gemini 4 Neon (High)`，对 `compare` 和 `judge` 使用 `Gemini 4 Neon (XHigh)`）。可在 `search.providers` 启用模型网页搜索，在 `search.code` 启用可选的 GitHub 代码检索。

## 安全边界

- 只有技术白名单内的词可以发往检索接口（静态词表打包在 `optiscout/vocab_data.json`，可离线运行 `tools/build_vocab.py` 更新，运行时不联网；支持各段均为公开词的下划线/点号标识符，净化后信息不足或过于泛化的查询不会外发）。当前用户名、主机名、目录名、远端仓库名称和 `private_terms` 优先拦截。可将确认公开的英文技术词加入 `public_terms`。原始查询只在本地留档。查不到冷门词时先看 `queries.json`。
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

`state.json` 包含阶段、进度和篡改警报。`events.jsonl` 按递增序号记录脱敏事件。`report.json` 提供前三项、完整卡片、替换清单、竞品、未核实项和驳回项。每条建议都说明问题、收益、代价。复制下一步命令即可生成待审批计划。

改进结果在 `report.json` 的 `improvements`，实时进度从 `load_run_state` 读取。Python 入口为 `from optiscout.improve import improve, adopt, discard`，三个函数都接收运行目录和计划编号。

候选检索词支持随项目级查词合并生成，判定按 `judge_batch_size` 分批（默认 8 项，上限 10 项）。`max_feature_gaps` 独立控制竞品差距条数，并与已有同主题候选自动去重合并。`search.web_timeout` 默认 180 秒。`json_repair_retry` 默认允许一次格式修复，限额错误和超时不重试。Codex 沙箱支持 `full`、`write`、`read` 及其 CLI 长名称。agy 的时间戳位置和互斥量可配置，默认间隔 10 秒。
