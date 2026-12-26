# optiscout 使用手册

[← 回到项目首页](../README.md)

这里是完整的操作说明，按需查阅即可。第一次用，先看 [Windows 桌面版](#windows-桌面版)，或者[从源码跑一遍离线示例](#从源码运行和离线体验)。

- [Windows 桌面版](#windows-桌面版)
- [v0.2 后端和桌面操作](#v02-后端和桌面操作)
- [从源码运行和离线体验](#从源码运行和离线体验)
- [常用命令](#常用命令)
- [找回历史任务](#找回历史任务)
- [巡逻和审批](#巡逻和审批)
- [两层配置](#两层配置)
- [安全边界](#安全边界)
- [后端对接](#后端对接)
- [构建 Windows 桌面版](#构建-windows-桌面版)

**权限提醒**　只读角色使用无写工具或只读沙箱。执行者只在独立工作树中获得写权限，程序仍会检查目标和运行目录的变化。发现改动会停止、报警、保留现场并作废该次答卷，绝不自动回滚。这是事后检测，不能阻止改动，也无法判定改动来自谁。运行期间请避免同时编辑目标。对于不可信项目，请先使用离线或预演模式。

## Windows 桌面版

[下载安装包](https://github.com/xtsccw-coder/optiscout/releases/latest/download/optiscout-setup-x64.msi) · [下载免安装版](https://github.com/xtsccw-coder/optiscout/releases/latest/download/optiscout-windows-x64.zip)

适用于 Windows 10 / 11 x64，内置 Python。窗口需要 Microsoft Edge WebView2 运行时。安装包只安装到当前用户，提供开始菜单入口，桌面快捷方式可选。免安装版请完整解压，再双击 **Optiscout.exe**，保留旁边的 `app` 文件夹。两个版本均未做代码签名。

1. **选文件夹，点「开始检查」。** 可以全面检查，也可以只找现成库或只看提速。首次使用会按顺序探测 Codex CLI、Claude Code 和 Gemini CLI，也可以在「模型」里填 API 密钥。只分析可信项目，注意源码外发和模型费用。
2. **逐条看建议。** 上方的代码热场显示每条建议在项目里的位置，越热影响越大。左右方向键切换建议。
3. **点「试改这条」。** 先看方案，再点「开始试改」，核对修改范围和将要执行的命令。试改使用独立副本，但命令仍能访问本机其他文件或网络，请只批准可信命令。
4. **看过改动再决定。** 点「写入项目」才会改动你的文件，不会推送。普通文件夹可在关闭窗口前撤销写入，Git 项目用 Git 还原。

没有账号可以先点「看示例报告」，示例使用模拟数据。「只看本机概况」不调用模型，把项目文件夹拖到 EXE 上效果相同。按 Ctrl+K 搜索历史记录。以前窗口里做的检查只能查看，想试改请重新检查一遍。

桌面版配置在 `%USERPROFILE%\.optiscout\config.local.json`，默认记录在同目录的 `runs`，卸载不会删除它们。源码目录中的配置不会自动复制。高级操作仍需命令行，从程序目录打开 PowerShell，将复制的命令开头的 `optiscout` 改成 `.\app\optiscout.cmd`，例如 `.\app\optiscout.cmd doctor`。用命令行试改和采纳需要 Git。

## v0.2 后端和桌面操作

v0.2 增加三类标准 HTTP 模型通道。`openai_compat` 兼容 OpenAI、DeepSeek、通义、智谱、Moonshot、OpenRouter、Ollama 和 LM Studio，另有 `anthropic_api` 与 `gemini_api`。API 密钥优先放在 `%USERPROFILE%\.optiscout\credentials`，不会写入运行记录、报告或调用日志。

桌面版的 `/api/v2` 接口只在原生窗口会话中启用，需要一次性会话令牌。普通浏览器打开面板仍然只有 GET/HEAD 只读接口。联网分析、生成试改方案和应用改动都需要确认。Git 项目使用独立 worktree。普通文件夹只支持已批准的 UTF-8 文本替换，应用前自动备份，支持回滚。

常用目标可以写成 `audit`、`libs` 或 `speed`。性能目标只有在同时使用 `--baseline` 和明确测速命令时才会执行命令，例如 `optiscout run . --goal speed --baseline --profile-cmd "python bench.py"`。

## 从源码运行和离线体验

用 Python 3.12 直接运行源码，无须安装第三方 Python 包。下载并解压 [v0.2.1 源码](https://github.com/xtsccw-coder/optiscout/releases/download/v0.2.1/optiscout-0.2.1.zip)，进入解压目录。也可以用 Git 获取代码。

```sh
git clone https://github.com/xtsccw-coder/optiscout.git
cd optiscout
```

在项目根目录运行下面的示例。它使用固定答卷和模拟检索数据，无须模型账号。若系统用 `python3.12` 启动 Python，请替换命令开头的 `python`。

```powershell
python -B -m optiscout run tests/fixtures/sample_project --config tests/fixtures/fake.json --offline --run-dir runs/sample
```

打开本机的 `runs/sample/report.md`，可以看到保序去重、缓存替换和参数校验三条建议。示例链接和统计值只用于演示。也可以用下面的命令在浏览器里查看报告，按 Ctrl+C 退出服务。

```sh
python -B -m optiscout web --config tests/fixtures/fake.json --run runs/sample --browser
```

在「建议」页点「查看依据」，可以核对文件位置、代码和参考来源。按 Esc 回到列表。「方案」页列出改动范围、检查命令和审批状态。「概况」页提供语言统计、许可风险和原始记录。面板只读，复制命令后需在终端执行。

准备分析自己的项目时，运行 `python -B -m optiscout doctor` 检查环境。试改和采纳需要 Git，GitHub CLI 可选。Windows 源码版可双击 `optiscout.cmd` 打开面板，运行报错时会保留窗口。面板中复制的命令以 `optiscout` 开头，若未加入 PATH，请在源码目录中将它替换为 `python -B -m optiscout`。

没有 Git 或扫描解压目录时，程序也会逐层读取项目内的 `.gitignore`。支持仅限目录的规则、根路径、`**` 跨目录匹配和 `!` 例外。仍请把敏感资料移出目标目录，忽略规则不能替代权限隔离。

## 常用命令

报告和面板会区分“含正文摘录”和“仅列路径”。前者可能只摘了文件开头，后者只告诉分析员还有哪些文件可查。大项目优先给入口和不同目录分配正文。为节省内存，大项目扫描会自动压缩较长的源码快照，可能增加少量处理时间。想看实际交给分析员的内容，可以打开运行目录里的 `scan_input.json`。

只想再评一次 C02 时，在原运行目录执行下面的 `scout ... --only C02`。项目资料和相关设置没有变化、原查询和对比完整时，会沿用已有竞品资料，保留其他建议。要刷新整个项目，请重新运行完整侦察并使用新目录。终端和面板显示本次侦察命令调用模型的次数和输入字符数，包含提示词。单独执行 `report` 只做本地汇总，计数会显示为零。实际收费请以模型服务的账单为准。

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
| `history` | 列出最近 10 条本地记录及运行目录。可以按项目、类型、状态筛选 |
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
- 独立调用 `scan`、`scout`、`report` 会重跑该阶段，成功的检索可复用缓存。目标内容变化后请重新 `scan` 或新建运行。`run` 续跑会先核对纳入扫描的文件和 Git 提交。内容变化时会保留旧记录并停止，请去掉 `--run-dir` 开始新一轮扫描。同一目录请勿同时启动两个流程。

## 找回历史任务

按 `Ctrl+K` 搜索记录。正在看的记录被移走或暂时损坏时，面板会保留原编号；文件恢复后自动重新打开。你也可以直接选择其他记录。详见[巡逻和历史面板优化说明](OPTIMIZATIONS_ZH.md)。

在源码目录中执行下列命令。第一条查看离线示例，第二条只列出上次没做完的巡逻，第三条把当前项目最近 5 条记录以 JSON 输出。

~~~sh
python -B -m optiscout history --config tests/fixtures/fake.json
python -B -m optiscout history --kind patrol --status partial
python -B -m optiscout history --project . --limit 5 --json
~~~

`history` 只读当前配置中 `record_root` 下的记录，不调用模型，不启动任务。若使用过单独的配置文件，请加上同样的 `--config`。放在记录根目录之外的自选运行目录不会自动列出。可按目录或项目键筛选，状态支持 `running`、`done`、`partial`、`failed`，类型支持 `run`、`patrol`、`probe`。状态来自最后一次写入的记录。模拟、预演、检测到改动的记录都有单独标记。

## 巡逻和审批

下面用本地样例演示。把命令中的编号换成报告实际给出的编号。

```powershell
python -B -m optiscout patrol tests/fixtures/sample_project --offline --config tests/fixtures/fake.json
python -B -m optiscout plan runs/sample --only C02 --offline --config tests/fixtures/fake.json
python -B -m optiscout approve 001-C02 --run-dir runs/sample
python -B -m optiscout reject 001-C02 --run-dir runs/sample "需要调整"
```

首次巡逻会寻找同项目、同模式最近的成功完整记录，找不到就先做一次完整侦察。模拟和真实、离线和在线分别保留基线与驳回记录。升级前共用的旧基线保留在原处，不会自动沿用其中的驳回决定。首次巡逻检索失败时，使用原运行目录续跑可重查失败来源。首次不提醒。以后每次都检查工作区和跟踪的参考，默认每 7 天重放净化后的公开接口查询。广搜不调用网页模型。可设 `search.track_readme` 为 `true`，跟踪 GitHub README 的功能段。仅排名、星数或 README 变化不会触发提醒。没有待评审变化时不会调用评审模型。

每次查看运行目录里的 `patrol.md` 或 `patrol.json`。默认每轮最多提醒 3 项。超过 `patrol.max_push` 的建议仍在当轮报告中，后续巡逻优先补发仍有效的内容，单纯补发不再调用评审模型。已驳回、过期或被新版本取代的提醒会跳过。设置 `patrol.notify` 为 `true` 可通过本地事件流订阅 `patrol_notification`，不会向外部服务发送消息。需要驳回时用报告里的命令，也可以用 `--project <目标目录或项目键>` 选择项目。不同运行可重复使用同一编号，建议明确指定运行目录。

巡逻会在本地比较依赖声明和 `package-lock.json`、`npm-shrinkwrap.json`、`Cargo.lock`、`poetry.lock`、`uv.lock` 中可识别的包名和版本。无法解析的 Git、URL、路径来源或损坏清单会标为待核对。大依赖项目只把变化摘要交给评审，原始清单仍留在本地记录中。

对 `go.sum` 和 `go.work.sum`，巡逻会列出新增、移除的模块版本，合并同版本的重复记录。按 [Go 模块文档](https://go.dev/ref/mod#go-sum-files)，校验文件可能保留旧版本。请结合 `go.mod` 确认实际依赖。

默认每轮最多调用模型 20 次，输入共 240000 个字符。看到「未查完」时，使用输出的续跑命令，保留原来的 `--run-dir`，可加 `--max-calls 40 --max-input-chars 480000`。续跑有新一轮预算，已完成的相同答卷不重复计费。失败、未查完、预演和发生只读变动警报的巡逻不会更新基线。项目基线及缓存保存在记录根目录的 `_projects/<项目键>/`，共享接口限流记录在 `_projects/_rate_limit.json`。

任务书在 `plans/`，审批账本单独放在运行目录的 `plan_approvals.json`。请先阅读 Markdown 和 JSON 再批准。手工修改任务书后需要重新审查和批准。若涉及文件或 Git HEAD 变了，旧任务书不能直接重新批准。证据文件没变时可以按原候选另建计划，证据文件变了请先重新侦察。Python 调用方执行前应使用 `verify_plan_approval`，查看动态状态用 `list_plans`。预演只写提示词，不生成可批准计划。

执行者不能改给自己打分的脚本。指标命令和 Guard 请用计划里的内联代码，或基线里已存在、执行者改不到的脚本。比如允许修改 `main.py` 时，`python -c "import main; print(main.cached_square(4))"` 可以测它，`python main.py` 不能给它打分。请确认第 0 轮就能提取数值。验证命令可以跑这次新增的测试，任务书和终端会提醒你检查断言有没有被放宽。旧批准仍有效，遇到同类风险时请查看改进证据里的告警。

### 让模型试改，自己决定是否采纳

目标选有提交的 Git 仓库根目录，运行目录放在仓库外。把下面的目录和编号换成报告里那一份。先核对允许改动和删除的文件、验证命令、指标命令和 Guard。**批准意味着允许这些命令在你的电脑上运行。** 即使用 fake 测试，已批准的检查命令也会真正执行。只批准你信任的项目和命令。

```powershell
python -B -m optiscout approve "运行目录" 001-C02
python -B -m optiscout improve "运行目录" 001-C02
```

`approve`、`reject`、`improve`、`adopt` 和 `discard` 都支持把目录写在前面，也可以写成 `optiscout improve 001-C02 --run-dir "运行目录"`。在配置的记录目录中，计划编号只有一份时可以直接写 `optiscout improve 001-C02`。

主工作区可以有未提交的内容。试改从批准时的提交开始，不会带上这些内容。如果批准后又改了计划涉及的文件或 HEAD，需要重新定方案和批准。运行期间请暂停编辑。结束后看 `improve/001-C02/evidence.md`，按其中的人工验收项检查。网页面板只展示结果和命令。方案页按待验收、可续跑、待审批或待启动的顺序排列。点击操作按钮只会复制命令，需要在终端执行。自动检查失败时，可在卡片上打开对应日志。

- 满意时，先确认当前分支正确、工作区干净、HEAD 仍是原提交，再运行 `python -B -m optiscout adopt "运行目录" 001-C02`。
- 不想要，或采纳后想清理，运行 `python -B -m optiscout discard "运行目录" 001-C02`。它会删除独立工作树，里面手工改过但未提交的内容也会丢失。已经采纳的代码会保留，且状态保持为已采纳并记录工作树已清理。
- 遇到 Antigravity 账号验证提示时，请在浏览器完成验证。Codex 额度用完时，请等提示的恢复时间，未给出时间时查看 Codex 用量页面。处理好后，按输出的命令续跑。若写入状态未确认，先人工检查工作树。
- 看到 `partial` 就按提示续跑。模型预算按计划累计，预算耗尽时续跑命令会建议更高的上限。只读审查超时或答复格式不对时，可以只重试审查。写入中断或发现异常改动时，先检查现场，工具不会自动重派执行者。
- 独立工作树中只要出现符号链接、目录联接、其他重解析点或硬链接，改进就会停止。确认不需要现场后再用 `discard`，它会先摘掉工作树里的链接，保留外部目标文件。

配置里的 `improve` 可以调整上限。默认每轮最多 20 个文件、增删合计 1000 行，禁止二进制文件。可用 `protected_paths` 追加保护规则。默认最多返工 2 次，每条检查命令限时 120 秒。需要实测时，计划可带 `metric`，默认最多实验 8 轮；每轮会记录执行者的尝试摘要（`attempt`），向下一轮执行者传入精简历史和已失败尝试列表（`tried_and_failed`），避免重复相同改法。已有保留改进后连续 `stop_after`（默认 3）轮未进一步改善即提前结束实验进入最终验证；尚无任何保留改进时，连续 `pivot_after`（默认 3，兼容旧配置键名 `fork_after`，两者同写以 `pivot_after` 为准）轮无进展会向下一轮发送换思路信号（不改分支名、不切分支），换思路后再连续 `pivot_after` 轮仍无突破则停止实验（无改进时最多跑 2×`pivot_after` 轮，仍受 `max_rounds` 硬上限约束）。进入最终验证和审查前，程序会将保留改动整理为单个提交（`optiscout: <计划标题>（计划 <编号>）`）。总时限默认 3600 秒，模型预算 16 次、输入 480000 字符。详见[指标格式和安全边界](design.md#4-improve-改进第三批)。

### 怎么判断真的快了

性能方案优先使用可重复计数的指标。对于适合计时的 Python 函数，工具也能从方案员给出的样例或函数文档里的示例生成计时命令。审批时请核对输入、期望输出和导入的模块。**只有批准并启动改进后，才会运行计时命令。** 导入模块可能执行顶层代码，请只批准可信、无副作用、不依赖缓存的函数。

- 自动计时会补入函数文档中的简单样例。方案员提供 `python_benchmark` 时，还会从已扫描的 Python 测试里找直接断言。例如 `assert unique([]) == []`。这些样例只核对答案，定方案时不会导入测试文件。
- 任务书会列出采用的测试文件。来源文件变了需要重新定方案。对同一输入出现不同答案时先核对函数约定。动态生成的输入、依赖环境的测试仍要单独运行。
- 先检查原版能否答对全部样例。答错就停止，不派模型改代码。
- 审批时请看第一组输入的规模。后面的样例只核对答案，大输入放在后面也不会计时。
- Python 自动计时默认还会生成最多 256 组原版对照输入。每次改动都和基线逐组比较，发现返回值、异常类型或输入状态变化就回退。标准库替换也可只做原版对照，不据此宣称提速。
- 换库时，方案员若给出 `python_compare`，工具还会从函数文档和项目测试中找输入。它只对照新旧行为，原来的测试仍要单独运行。看到“未做原版对照”时，请在批准前确认其他测试足以覆盖这次改动。
- 审批时显示计划输入的最大长度。运行后再看正常返回的最大长度。如果发进去了 4,097 项，只有 3 项以内能算完，就要检查输入条件。更大规模和特定业务条件请补固定样例或独立测试。
- 普通列表和文本会尝试抽查 512、1,000、1,024、2,048、4,096 及前后各一项。样例中等长的参数会一起变化。不同长度的样例都显示某个整数表示数量时，也会同步改变它。可在定方案前用 `improve.comparison_cases` 调整组数，范围 0 至 512，设为 0 关闭对照。
- 即使内容相同，对照也会检查返回的列表或字典是否和输入或其他结果共用同一份数据。例如把 `return items.copy()` 改成 `return items`，调用方再修改结果就会改动原列表。
- 两个版本都抛出异常时，只核对异常类型，单独显示组数。发生差异时，摘要优先显示较短的失败输入。点“查看失败日志”可查看这组位置参数，疑似敏感内容会隐藏。
- 用第一组输入预热并测 7 批，取每次调用耗时的中位数。只有耗时至少下降 5%，且下降幅度达到两次测量中较大波动的 3 倍，才保留改动。计时前后都核对样例和输入。
- 结果只代表这组输入。其他功能仍要靠独立测试和人工验收。任务书提示“未设置性能指标”时，不能据此认定提速。

详见[样例格式和计时规则](design.md#自动生成-python-计时命令)。

**升级提示**　带有旧版原版对照的任务书需要重新生成并批准。已完成的历史记录仍可查看。面板会隐藏失效方案的续跑和采纳命令，保留证据与清理入口。

### 手动设置 Windows 定时巡逻

需要定时运行时，由你打开「任务计划程序」，选择「创建基本任务」，设置每天或每周触发，操作选「启动程序」。程序填写本机 Python 3.12 的完整路径，参数填写 `-B -m optiscout patrol "目标项目完整路径" --config "配置文件完整路径"`，起始目录填写 optiscout 所在目录。可先加 `--offline` 用假配置试跑。请自行确认真实调用预算。工具不会注册计划任务、开机自启或修改注册表。

## 两层配置

[config.default.json](../config.default.json) 是发布默认值。启动时递归合并根目录的 `config.local.json`，数组整体替换。`--config <文件>` 可指定另一份本地层，适合隔离测试。本地层必须带 `schema_version`。例如只读、不使用任何真实模型的配置如下。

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
| `antigravity` | 默认查词、评审和复核者。仅支持能核验 Google LLC 签名的 Windows 官方 agy.exe |
| `claude` | 可选，清理继承的会话变量，排除用户级设置 |
| `magpie` | 可选本地网关。配置回环地址、完整模型名和可选思考档位。密钥和模型名不会写入运行记录。 |
| `fake` | [离线样例](../tests/fixtures/fake.json) 展示固定应答、按编号应答及模拟搜索数据 |

默认角色分成 `scout_analyst`、`fixer` 和 `reviewer`。旧角色名仍可读取历史配置。默认允许同一模型家族做独立复核。将 `review_policy` 设为 `cross_family` 后，执行者与复核者必须来自不同家族。可通过 `role_options` 按角色覆盖模型和思考档位。

## 安全边界

- 检索前会做黑名单脱敏，拦截密钥、Webhook、路径、邮箱、IP、当前用户名、主机名、远端仓库名称和 `private_terms`。常见技术词直接保留，仍会拒绝无法确认公开的项目内部名称。查询原文只留在本地 `queries.json`。
- 仓库文本、外部描述和模型答卷都是不可信数据。不会克隆、下载或运行外部项目。普通参考链接须命中本次候选结果，标准库限已知官方文档站点。GPL/AGPL 只借思路，许可结论还需人工确认。
- agy 每次实际启动前检查签名，用命名互斥量串行，两次调用之间至少留 10 秒。不读取其用户数据、不抽取凭据、保留系统网络代理设置。magpie 禁用 Gemini、Google、Antigravity、Vertex、auto/ 和 openai/ 渠道。
- 报告和日志对疑似密钥做遮蔽。**运行目录仍属于敏感材料**，可能包含私有源码、查询原文和模型原始输出。请保存在受控位置，勿直接发布。技术词过滤只管公开检索，不能阻止授权的模型服务看到输入，也不能证明模型自带搜索工具完全遵循提示词。

详见[设计文档](design.md)和[路线图](roadmap.md)。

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

`state.json` 包含阶段、进度和篡改警报。`events.jsonl` 按递增序号记录脱敏事件。`report.json` 提供前三项、完整卡片、替换清单、竞品、未核实项和驳回项。每条建议都说明问题、收益、代价。只写“待确认”“待验证”等占位词的建议保留在未核实清单，不计入前三名和换库统计。写明具体预期后可以标注“待验证”。复制方案命令并在终端运行，即可生成待审批计划。

改进结果在 `report.json` 的 `improvements`，实时进度从 `load_run_state` 读取。Python 入口为 `from optiscout.improve import improve, adopt, discard`，三个函数都接收运行目录和计划编号。

候选检索词支持随项目级查词合并生成，判定按 `judge_batch_size` 分批（默认 8 项，上限 10 项）。`max_feature_gaps` 独立控制竞品差距条数，并与已有同主题候选自动去重合并。`search.web_timeout` 默认 180 秒。`json_repair_retry` 默认允许一次格式修复，限额错误和超时不重试。Codex 沙箱支持 `full`、`write`、`read` 及其 CLI 长名称。agy 的时间戳位置和互斥量可配置，默认间隔 10 秒。

## 构建 Windows 桌面版

在干净的 Windows x64 源码目录运行 `python -B tools/build_windows.py`。需要 Python 3.12 和 .NET Framework 4.8 的 C# 编译器。脚本下载并校验固定版本的 CPython 嵌入包、WebView2 SDK 和 WiX，生成 `dist` 下的 ZIP、MSI 和 SHA-256 校验文件。可用 `--cache` 指定缓存目录。Python 和 WebView2 的许可与来源随包放在 `app/runtime` 和 `app/desktop`。

解压 ZIP 后，在 PowerShell 运行 `(Start-Process .\Optiscout.exe -ArgumentList --self-test -Wait -PassThru).ExitCode`。自测在临时用户目录中打开真实窗口并检查离线示例和项目概况，返回 0 表示通过。测试截图和记录位于系统临时目录下的 `Optiscout-Test-*` 文件夹。
