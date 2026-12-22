"use strict";
/* 桌面窗口的操作界面：新建检查、试改、应用、模型设置。
   只有原生窗口交来会话令牌时，app.js 才会启用这里。普通浏览器面板保持只读。 */
window.optiscoutDesk = (ctx) => {
  const { $, $$, esc, T, S, toast, ICON } = ctx;
  const shell = window.chrome.webview;
  const enc = encodeURIComponent;

  Object.assign(ctx.I18N.zh, {
    dk_new: "新建检查", dk_busy: "正在检查…", dk_home: "检查一个项目",
    dk_home_sub: "找出值得改的代码，查有没有现成的做法。你点头之前，项目文件不会变。",
    dk_say: ["检查", "，重点看"], dk_pick: "选择文件夹", dk_recent: "最近",
    dk_goal: "重点看什么",
    dk_goals: { audit: "全面检查", libs: "找现成库", speed: "提速" },
    dk_goal_tips: { audit: "正确性、性能、重复造轮子都看，适合第一次检查。", libs: "看看哪些手写代码可以换成标准库或成熟的库。", speed: "找慢的地方。填了测速命令，会先在项目里跑一遍，量完再给建议。" },
    dk_cmd: "测速命令", dk_cmd_ph: "例如 python bench.py，可以不填",
    dk_models: "模型", dk_model_line: (a, b, c) => (a === b && b === c ? `检查、试改和复核都用 ${a}` : `检查用 ${a}，试改用 ${b}，复核用 ${c}`),
    dk_model_none: "还没有连上可用的模型。", dk_model_wait: "正在查看可用的模型…", dk_change: "更改", dk_connect: "连接模型", dk_reload: "再试一次",
    dk_start: "开始检查", dk_starting: "正在开始…", dk_need_folder: "先选一个项目文件夹。",
    dk_sample: "看示例报告", dk_preview: "只看本机概况，不联网",
    dk_ask_run: "开始联网检查？", dk_ask_run_ok: "确认，开始", dk_back: "返回", dk_cancel: "取消",
    dk_ask_trust: "只检查你信得过的项目。本机模型工具可能有完全权限，如果它擅自改了文件，程序只能事后发现。发出的内容会先去掉疑似密钥。",
    dk_stop: "停止", dk_stopping: "正在停止…",
    dk_fix: "试改这条", dk_fix_wait: "正在写方案…",
    dk_fix_tip: "先写一份方案给你看，不会动项目文件。",
    dk_ask_fix: "为这条建议写试改方案？", dk_ask_fix_ok: "写方案",
    dk_old_title: "这是以前的检查", dk_old_body: "想直接在窗口里试改，请先重新检查一遍。", dk_recheck: "重新检查",
    dk_dry_title: "只看了本机概况", dk_dry_body: "还没有调用模型，所以没有建议。", dk_dry_go: "用模型检查",
    dk_problem: "没有完成", dk_dismiss: "知道了",
    dk_job_lost: "找不到这次任务。请重新打开窗口，查看运行记录。", dk_err_net: "连不上本地服务。请关闭窗口后重新打开。", dk_err_ticket: "等得太久，确认已过期。请再点一次。",
    dk_stage: { prepared: "待你确认", running: "试改中", ready: "等你决定", applied: "已写入项目", rolled_back: "已撤销", discarded: "已放弃", failed: "没改成", cancelled: "已停止" },
    dk_prep_title: "看一眼方案，再开始试改",
    dk_mode_git: "改动在独立副本里进行，你的当前分支不受影响。", dk_mode_folder: "先在副本里改，你确认后才写回，原文件会自动备份。",
    dk_approve: "确认试改范围和命令", dk_commands: "以下命令会在本机运行。请确认内容可信，副本无法隔离命令对其他文件或网络的访问。", dk_expired_plan: "方案已变化或尚未加载完整，请重新查看方案。", dk_limit_undo: "普通文件夹可在关闭本窗口前撤销写入。",
    dk_run_fix: "开始试改", dk_drop: "不做了",
    dk_run_title: "正在试改", dk_run_body: "在副本里改代码、跑检查，再请模型复核。可以先去看别的。", dk_elapsed: "已用",
    dk_ready_title: "改好了，看看要不要用",
    dk_files_n: (n) => `${n} 个文件`, dk_checks_ok: (n) => `${n} 项检查通过`, dk_checks_bad: (n) => `${n} 项检查没通过`, dk_checks_no: "没有自动检查",
    dk_review: { pass: "复核通过" }, dk_same_family: "复核和试改用的是同一家模型，请多看一眼改动。",
    dk_apply: "写入项目", dk_discard: "放弃改动", dk_view_changes: "改动内容", dk_checks: "检查结果", dk_issues: "复核意见",
    dk_manual: "写入前请自己确认",
    dk_ask_apply: (n) => `把改动写入 ${n}？`, dk_ask_apply_git: "会快进合并到当前分支，不会推送。请先提交或收起手头没提交的改动。", dk_ask_apply_folder: "原文件会先备份，写入后可以撤销。",
    dk_changed: "改动内容和刚才看到的不一样了。请重新看一遍再写入。",
    dk_applied_title: "已写入项目", dk_applied_folder: "关闭窗口前可以撤销，恢复原来的文件。", dk_undo: "撤销写入",
    dk_applied_git: "已合并到当前分支，没有推送。临时副本已清理。", dk_applied_git_left: "已合并到当前分支，没有推送。临时副本没清理干净，不影响使用。",
    dk_ask_undo: "恢复成写入之前的文件？", dk_ask_undo_body: "如果你在写入后又改过这些文件，会停下来，不会覆盖。", dk_ask_undo_ok: "恢复",
    dk_undone: "已恢复原来的文件。", dk_dropped: "已放弃，项目文件没有动过。",
    dk_ask_drop: "放弃这次改动？", dk_ask_drop_body: "会删掉副本里的改动。项目文件没有动过。",
    dk_fail_title: "这次没改成，项目文件没有动过", dk_stop_title: "已停止，项目文件没有动过", dk_retry: "重新写方案", dk_clean: "清理副本",
    dk_more_lines: (n) => `还有 ${n} 行，展开查看`, dk_metric: "实测",
    dk_done_run: "检查完成", dk_done_fix: "改好了，等你决定", dk_done_plan: "方案写好了",
    dk_m_who: "谁来做", dk_m_roles: { scout_analyst: "检查", fixer: "试改", reviewer: "复核" },
    dk_m_tip: "复核换一家模型，更容易挑出问题。", dk_m_ways: "连接方式",
    dk_m_names: { codex_exec: "Codex CLI", claude: "Claude Code", gemini: "Gemini CLI", antigravity: "Antigravity（agy）", magpie: "magpie 本机代理", openai_compat: "OpenAI 兼容接口", anthropic_api: "Anthropic API", gemini_api: "Gemini API", fake: "离线演示", none: "不使用" },
    dk_m_subs: { codex_exec: "用电脑上已登录的 Codex", claude: "用电脑上已登录的 Claude Code", gemini: "用电脑上已登录的 Gemini CLI", antigravity: "用电脑上已登录的反重力", magpie: "本机代理转接的各家模型", openai_compat: "DeepSeek、通义、智谱、Kimi、Ollama 等", anthropic_api: "用 API 密钥", gemini_api: "用 API 密钥" },
    dk_m_on: "可用", dk_m_off: "没找到", dk_m_unset: "未设置", dk_m_set: "设置", dk_m_test: "测试", dk_m_testing: "正在测试…",
    dk_m_save: "保存", dk_m_saving: "正在保存…", dk_m_saved: "已保存", dk_m_url: "服务地址", dk_m_model: "模型名称", dk_m_key: "API 密钥",
    dk_m_key_keep: (h) => `已保存（${h}），留空就不改`, dk_m_key_ph: "只存在这台电脑上，不写进记录", dk_m_preset: "常用服务", dk_m_use: "用它来",
    dk_m_local: "本机检查通过，未向模型发送请求。", dk_m_url_need: "请填写服务地址。", dk_m_need: "请填写模型名称。", dk_m_ms: (n) => `连接成功，用时 ${n} 毫秒`,
    plan_empty_body: "在“建议”页点“试改这条”，写好的方案会记在这里。",
  });
  Object.assign(ctx.I18N.en, {
    dk_new: "New check", dk_busy: "Checking…", dk_home: "Check a project",
    dk_home_sub: "Find code worth improving and see what already exists. Project files stay as they are until you say so.",
    dk_say: ["Check", "for"], dk_pick: "choose a folder", dk_recent: "Recent",
    dk_goal: "Focus on",
    dk_goals: { audit: "everything", libs: "existing libraries", speed: "speed" },
    dk_goal_tips: { audit: "Correctness, performance and reinvented code. Best for a first check.", libs: "See which hand-written code a standard or mature library could replace.", speed: "Find what's slow. A timing command runs in the project first, so there's a measurement to compare." },
    dk_cmd: "Timing command", dk_cmd_ph: "e.g. python bench.py (optional)",
    dk_models: "Models", dk_model_line: (a, b, c) => (a === b && b === c ? `${a} checks, edits and reviews` : `${a} checks, ${b} edits, ${c} reviews`),
    dk_model_none: "No model is connected yet.", dk_model_wait: "Looking for available models…", dk_change: "Change", dk_connect: "Connect a model", dk_reload: "Try again",
    dk_start: "Start check", dk_starting: "Starting…", dk_need_folder: "Choose a project folder first.",
    dk_sample: "View a sample report", dk_preview: "Local overview only, offline",
    dk_ask_run: "Start an online check?", dk_ask_run_ok: "Start", dk_back: "Back", dk_cancel: "Cancel",
    dk_ask_trust: "Only check projects you trust. Local model tools may have full access, so unwanted file changes can only be detected afterwards. Likely secrets are removed before anything is sent.",
    dk_sum_run: (d, cmd) => `Checking ${d} may send source excerpts to your models and use quota.${cmd ? ` It will also run ${cmd} in the project.` : ""}`,
    dk_sum_fix: "The suggestion and its evidence will be sent to the planning model. This may use quota.",
    dk_stop: "Stop", dk_stopping: "Stopping…",
    dk_fix: "Try this change", dk_fix_wait: "Writing a plan…",
    dk_fix_tip: "You'll see a plan first. Project files aren't touched.",
    dk_ask_fix: "Write a plan for this suggestion?", dk_ask_fix_ok: "Write plan",
    dk_old_title: "This is an earlier check", dk_old_body: "Check the project again to try changes from this window.", dk_recheck: "Check again",
    dk_dry_title: "Local overview only", dk_dry_body: "No model was used, so there are no suggestions.", dk_dry_go: "Check with a model",
    dk_problem: "Not finished", dk_dismiss: "Dismiss",
    dk_job_lost: "Task not found. Reopen the window to check its history.", dk_err_net: "Can't reach the local service. Close the window and open it again.", dk_err_ticket: "The confirmation expired. Click once more.",
    dk_stage: { prepared: "Needs your OK", running: "Trying", ready: "Your decision", applied: "Applied", rolled_back: "Undone", discarded: "Discarded", failed: "Didn't work", cancelled: "Stopped" },
    dk_prep_title: "Read the plan, then start",
    dk_mode_git: "Changes are made in a separate copy. Your current branch isn't touched.", dk_mode_folder: "Changes are made in a copy and written back only when you confirm. Originals are backed up.",
    dk_approve: "Review scope and commands", dk_commands: "These commands run on this PC. Only approve trusted commands. A project copy does not isolate other files or network access.", dk_expired_plan: "The plan changed or has not loaded yet. Review it again.", dk_limit_undo: "Folder changes can be undone until you close this window.",
    dk_run_fix: "Start", dk_drop: "Never mind",
    dk_run_title: "Trying the change", dk_run_body: "Editing a copy, running checks, then asking a model to review. You can look around meanwhile.", dk_elapsed: "Elapsed",
    dk_ready_title: "Done. Do you want to use it?",
    dk_files_n: (n) => `${n} file${n === 1 ? "" : "s"}`, dk_checks_ok: (n) => `${n} check${n === 1 ? "" : "s"} passed`, dk_checks_bad: (n) => `${n} check${n === 1 ? "" : "s"} failed`, dk_checks_no: "no automatic checks",
    dk_review: { pass: "review passed" }, dk_same_family: "The same model family wrote and reviewed this. Take a closer look at the changes.",
    dk_apply: "Apply to project", dk_discard: "Discard", dk_view_changes: "Changes", dk_checks: "Checks", dk_issues: "Review notes",
    dk_manual: "Check these yourself before applying",
    dk_ask_apply: (n) => `Apply the changes to ${n}?`, dk_ask_apply_git: "This fast-forwards your current branch. Nothing is pushed. Commit or stash other changes first.", dk_ask_apply_folder: "Originals are backed up first, and you can undo this.",
    dk_changed: "The changes differ from what you just read. Please look again before applying.",
    dk_applied_title: "Applied to the project", dk_applied_folder: "Undo is available until you close this window.", dk_undo: "Undo",
    dk_applied_git: "Merged into your current branch. Nothing was pushed, and the temporary copy is gone.", dk_applied_git_left: "Merged into your current branch. Nothing was pushed. The temporary copy couldn't be fully removed.",
    dk_ask_undo: "Restore the original files?", dk_ask_undo_body: "If you've edited these files since, nothing will be overwritten.", dk_ask_undo_ok: "Restore",
    dk_undone: "The original files are back.", dk_dropped: "Discarded. Project files were never touched.",
    dk_ask_drop: "Discard these changes?", dk_ask_drop_body: "The edited copy will be deleted. Project files were never touched.",
    dk_fail_title: "That didn't work. Project files are untouched", dk_stop_title: "Stopped. Project files are untouched", dk_retry: "Write a new plan", dk_clean: "Remove copy",
    dk_more_lines: (n) => `Show ${n} more lines`, dk_metric: "Measured",
    dk_done_run: "Check finished", dk_done_fix: "The change is ready for you", dk_done_plan: "Plan ready",
    dk_m_who: "Who does what", dk_m_roles: { scout_analyst: "Check", fixer: "Edit", reviewer: "Review" },
    dk_m_tip: "A reviewer from another provider catches more.", dk_m_ways: "Connections",
    dk_m_names: { codex_exec: "Codex CLI", claude: "Claude Code", gemini: "Gemini CLI", antigravity: "Antigravity (agy)", magpie: "magpie local proxy", openai_compat: "OpenAI-compatible API", anthropic_api: "Anthropic API", gemini_api: "Gemini API", fake: "Offline demo", none: "Off" },
    dk_m_subs: { codex_exec: "Uses Codex signed in on this PC", claude: "Uses Claude Code signed in on this PC", gemini: "Uses Gemini CLI signed in on this PC", antigravity: "Uses Antigravity signed in on this PC", magpie: "Models behind the local proxy", openai_compat: "DeepSeek, Qwen, GLM, Kimi, Ollama and others", anthropic_api: "With an API key", gemini_api: "With an API key" },
    dk_m_on: "Available", dk_m_off: "Not found", dk_m_unset: "Not set up", dk_m_set: "Set up", dk_m_test: "Test", dk_m_testing: "Testing…",
    dk_m_save: "Save", dk_m_saving: "Saving…", dk_m_saved: "Saved", dk_m_url: "Service URL", dk_m_model: "Model name", dk_m_key: "API key",
    dk_m_key_keep: (h) => `Saved (${h}). Leave empty to keep it`, dk_m_key_ph: "Stays on this PC, never written to records", dk_m_preset: "Common services", dk_m_use: "Use it to",
    dk_m_local: "Local check passed. No request was sent to a model.", dk_m_url_need: "Enter a service URL.", dk_m_need: "Enter a model name.", dk_m_ms: (n) => `Connected in ${n} ms`,
    plan_empty_body: "Choose “Try this change” on a suggestion and the plan will show up here.",
  });

  const API_NAMES = new Set(["openai_compat", "anthropic_api", "gemini_api"]);
  const PRESETS = [
    ["DeepSeek", "https://api.deepseek.com/v1"], ["通义", "https://dashscope.aliyuncs.com/compatible-mode/v1"],
    ["智谱", "https://open.bigmodel.cn/api/paas/v4"], ["Kimi", "https://api.moonshot.cn/v1"],
    ["OpenRouter", "https://openrouter.ai/api/v1"], ["Ollama", "http://127.0.0.1:11434/v1"], ["LM Studio", "http://127.0.0.1:1234/v1"],
  ];
  const ROLES = ["scout_analyst", "fixer", "reviewer"];
  const noEdit = () => ({ name: "", values: {}, use: null, status: null, busy: false });
  const D = {
    models: null, modelsError: "", shellBusy: false, starting: false, preparing: null, polling: false,
    jobs: new Map(), fixes: new Map(), problem: null,
    form: { target: "", goal: "audit", cmd: "", error: "" },
    edit: noEdit(), dialog: "", onAnswer: null, homeSig: "",
  };
  const sub = (k, name) => (T(k) || {})[name] ?? name;
  const baseName = (p) => String(p || "").split(/[\\/]/).filter(Boolean).pop() || String(p || "");
  const fixKey = (run, pid) => `${run}/${pid}`;
  const dlg = () => $("#desktopDialog");
  const live = (x) => x.status === "running" || x.status === "cancelling";

  async function call(method, path, body) {
    let r;
    try {
      r = await fetch(`/api/v2/${path}`, {
        method, cache: "no-store",
        headers: { "X-Optiscout-Session": ctx.session, "Content-Type": "application/json" },
        body: method === "POST" ? JSON.stringify(body || {}) : undefined,
      });
    } catch { throw new Error(T("dk_err_net")); }
    const d = await r.json().catch(() => null);
    if (!d || typeof d !== "object") throw new Error(T("dk_err_net"));
    if (!r.ok) { const e = new Error(r.status === 403 ? T("dk_err_ticket") : d.error || String(r.status)); e.http = r.status; throw e; }
    return d;
  }

  const btn = (act, label, opt = {}) => `<button type="button" class="btn ${opt.cls || ""}" data-act="d-${act}"${opt.id ? ` data-id="${esc(opt.id)}"` : ""}${opt.disabled ? " disabled" : ""}${opt.tip ? ` title="${esc(opt.tip)}"` : ""}>${opt.busy ? '<i class="spin" aria-hidden="true"></i>' : ""}${esc(label)}</button>`;

  function fail(run, message) {
    D.problem = { run, message }; ctx.redraw();
    const banner = $("#banner");
    if (S.current === run && banner?.querySelector(".notice.bad")) banner.scrollIntoView({ block: "nearest" });
    else toast(message);
  }

  // 窗口内的任务会随窗口一起停止，所以有任务时要让原生窗口在关闭前提醒。
  let working = false;
  function tellShell() {
    const now = D.starting || !!D.preparing || [...D.jobs.values(), ...D.fixes.values()].some((x) => live(x) || x.busy);
    if (now !== working) { working = now; shell.postMessage(now ? "working" : "idle"); }
  }

  // ---------- 对话框 ----------
  function show(kind, html) {
    const el = dlg();
    D.dialog = kind;
    el.innerHTML = html;
    if (!el.open) el.showModal();
  }
  function hide() { if (dlg().open) dlg().close(); }
  const head = (title) => `<header><h2>${esc(title)}</h2><button type="button" class="icon-btn" data-act="d-close" aria-label="${esc(T("close"))}">${ICON.close}</button></header>`;

  // 确认框。关闭、按 Esc 或返回都算没有同意。
  function ask({ title, lines, ok, back }) {
    return new Promise((resolve) => {
      D.onAnswer?.(false);
      D.onAnswer = (value) => { D.onAnswer = null; resolve(value); };
      show("ask", `${head(title)}<div class="ask">${lines.filter(Boolean).map((x) => (Array.isArray(x) ? `<ul class="ask-files">${x.map((f) => `<li><code>${esc(f)}</code></li>`).join("")}</ul>` : `<p>${esc(x)}</p>`)).join("")}</div>
        <footer>${btn("no", back || T("dk_cancel"))}${btn("yes", ok, { cls: "primary" })}</footer>`);
      $('[data-act="d-no"]', dlg())?.focus({ preventScroll: true });
      dlg().scrollTop = 0;
    });
  }
  function answer(value) {
    const done = D.onAnswer;
    if (!done) return;
    hide();
    done(value);
  }

  // ---------- 新建检查 ----------
  function recent() {
    const out = [];
    for (const r of S.runs) {
      if (!r.target || r.simulated || out.includes(r.target)) continue;
      out.push(r.target);
      if (out.length === 3) break;
    }
    return out;
  }
  const provider = (name) => (D.models?.providers || []).find((x) => x.name === name);
  const usable = (name) => name === "fake" || !!provider(name)?.configured;
  const modelName = (name) => { const m = provider(name)?.model; return sub("dk_m_names", name) + (m ? ` · ${m}` : ""); };

  function modelLine() {
    if (D.modelsError) return `<span class="warn-txt">${esc(D.modelsError)}</span>${btn("reload", T("dk_reload"), { cls: "btn-xs" })}`;
    if (!D.models) return `<span class="muted">${esc(T("dk_model_wait"))}</span>`;
    const r = D.models.roles;
    if (!usable(r.scout_analyst)) return `<span class="warn-txt">${esc(T("dk_model_none"))}</span>${btn("models", T("dk_connect"), { cls: "btn-xs" })}`;
    return `<span>${esc(T("dk_model_line", ...ROLES.map((k) => modelName(r[k]))))}</span>${btn("models", T("dk_change"), { cls: "btn-xs quiet" })}`;
  }

  function formHtml() {
    const f = D.form;
    const list = recent().filter((x) => x !== f.target);
    const ready = f.target && D.models && usable(D.models.roles.scout_analyst) && !D.starting && !D.shellBusy;
    const alt = (mode, label) => `<button type="button" class="link-btn" data-act="d-shell" data-mode="${mode}"${D.shellBusy ? " disabled" : ""}>${esc(label)}</button>`;
    const say = T("dk_say");
    return `<div class="nc">
      <div class="say"><span>${esc(say[0])}</span><button type="button" class="blank${f.target ? " nc-target" : ""}" data-act="d-pick"${f.target ? ` title="${esc(f.target)}"` : ""}>${esc(f.target ? baseName(f.target) : T("dk_pick"))}</button><span class="say-mid">${esc(say[1])}</span><div class="seg" role="radiogroup" aria-label="${esc(T("dk_goal"))}">${["audit", "libs", "speed"].map((g) => `<button type="button" role="radio" aria-checked="${g === f.goal}" tabindex="${g === f.goal ? 0 : -1}" data-act="d-goal" data-id="${g}">${esc(sub("dk_goals", g))}</button>`).join("")}</div></div>
      ${f.target ? `<p class="nc-path mono">${esc(f.target)}</p>` : ""}
      <p class="nc-tip">${esc(sub("dk_goal_tips", f.goal))}</p>
      ${f.goal === "speed" ? `<label class="nc-cmd"><span>${esc(T("dk_cmd"))}</span><input data-desk="cmd" type="text" spellcheck="false" autocomplete="off" value="${esc(f.cmd)}" placeholder="${esc(T("dk_cmd_ph"))}"></label>` : ""}
      ${f.error ? `<p class="nc-error" role="alert">${esc(f.error)}</p>` : ""}
      <div class="nc-foot">${btn("start", T(D.starting ? "dk_starting" : "dk_start"), { cls: "primary big", disabled: !ready, busy: D.starting, tip: f.target ? "" : T("dk_need_folder") })}
        <div class="nc-model">${modelLine()}</div></div>
      <div class="nc-alt">${list.length ? `<span class="nc-recent">${esc(T("dk_recent"))}${list.map((x) => `<button type="button" class="link-btn" data-act="d-target" data-id="${esc(x)}" title="${esc(x)}">${esc(baseName(x))}</button>`).join("")}</span>` : ""}${alt("sample", T("dk_sample"))}${alt("preview", T("dk_preview"))}</div>
    </div>`;
  }
  const homeHtml = () => {
    D.homeSig = JSON.stringify([ctx.lang(), recent()]);
    return `<div class="empty"><div class="home" data-desk-home><h1 class="sr-only">${esc(T("dk_home"))}</h1>${formHtml()}<p class="home-sub">${esc(T("dk_home_sub"))}</p></div></div>`;
  };

  // 表单可能在首页，也可能在对话框里。重画时保留输入内容和焦点。
  function drawForm() {
    const inDialog = dlg().open && D.dialog === "new";
    const box = inDialog ? dlg() : $("[data-desk-home]");
    if (!box) return;
    const el = document.activeElement;
    const key = box.contains(el) ? [el.dataset.act, el.dataset.id, el.dataset.desk] : null;
    const caret = el?.selectionStart;
    if (inDialog) show("new", head(T("dk_new")) + formHtml());
    else box.closest(".empty").outerHTML = homeHtml();
    if (!key) return;
    const back = $$("[data-act],[data-desk]", inDialog ? dlg() : $("[data-desk-home]"))
      .find((x) => x.dataset.act === key[0] && x.dataset.id === key[1] && x.dataset.desk === key[2]);
    back?.focus();
    if (key[2] && typeof caret === "number") back?.setSelectionRange(caret, caret);
  }
  function selectTarget(path) {
    if (path !== D.form.target) D.form.cmd = "";
    D.form.target = path;
    D.form.error = "";
  }
  function openNew(target) {
    if (target) selectTarget(target);
    D.form.error = "";
    if ($("[data-desk-home]")) { drawForm(); $("[data-desk-home] .blank")?.focus(); return; }
    show("new", head(T("dk_new")) + formHtml());
    if (!D.models) loadModels();
  }

  async function start() {
    const f = D.form;
    if (!f.target || D.starting) return;
    const fromDialog = D.dialog === "new";
    const online = D.models?.roles.scout_analyst !== "fake";
    const body = { target: f.target, goal: f.goal, allow_network: online };
    if (online && f.goal === "speed" && f.cmd.trim()) body.profile_cmd = f.cmd.trim();
    const reopen = (error = "") => {
      D.starting = false; tellShell();
      if (fromDialog && D.dialog !== "new") openNew();
      f.error = error; drawForm();
    };
    f.error = ""; D.starting = true; tellShell(); drawForm();
    try {
      let job = await call("POST", "jobs/analyze", body);
      if (job.status === "needs_confirmation") {
        const summary = ctx.lang() === "en" ? T("dk_sum_run", f.target, body.profile_cmd) : job.summary_zh;
        if (!await ask({ title: T("dk_ask_run"), lines: [summary, T("dk_ask_trust")], ok: T("dk_ask_run_ok"), back: T("dk_back") })) { reopen(); return; }
        job = await call("POST", "jobs/analyze", { ...body, confirm_token: job.confirm_token });
      }
      D.jobs.set(job.run_id, { ...job, project: baseName(f.target) });
      D.starting = false; f.cmd = "";
      hide();
      ctx.follow(job.run_id, "actions");
      tick();
    } catch (e) { reopen(e.message); }
  }

  // ---------- 任务轮询 ----------
  let timer = 0;
  async function jobStatus(job) {
    try {
      const state = await call("GET", `jobs/${job.job_id}`);
      job.offline = false;
      return state;
    } catch (e) {
      if (e.http === 404 || e.http === 403) return { status: "failed", detail_zh: T("dk_job_lost") };
      if (!job.offline) toast(e.message);
      job.offline = true;
      return null;
    }
  }
  async function tick() {
    tellShell();
    clearTimeout(timer);
    if (D.polling) return;
    D.polling = true;
    let changed = false;
    try {
      for (const job of [...D.jobs.values()].filter(live)) {
        const v = await jobStatus(job);
        if (!v || v.status === "running" || v.status === "cancelling") continue;
        Object.assign(job, v); changed = true;
        if (v.status === "done") toast(`${job.project} · ${T("dk_done_run")}`);
        else if (v.status === "failed") fail(job.run_id, v.detail_zh || T("dk_problem"));
      }
      for (const fix of [...D.fixes.values()].filter(live)) {
        const v = await jobStatus(fix.job);
        if (!v || v.status === "running" || v.status === "cancelling") continue;
        fix.message = v.detail_zh; changed = true;
        if (v.status !== "done") { fix.status = v.status; continue; }
        try {
          const result = await call("GET", resultPath(fix));
          if (result.status !== "ready_to_apply" || !result.apply_token || !Array.isArray(result.diffs) || !result.diffs.length)
            throw new Error(T("dk_changed"));
          fix.result = result;
          fix.status = "ready";
          toast(T("dk_done_fix"));
        } catch (e) { fix.status = "failed"; fix.message = e.message; }
      }
    } finally { D.polling = false; }
    tellShell();
    if (changed) { await ctx.refresh(); ctx.redraw(); }
    if (working) timer = setTimeout(tick, 1200);
  }
  const clock = (since) => { const s = Math.max(0, Math.floor((Date.now() - since) / 1000)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };
  const ticktock = () => $$("[data-since]").forEach((el) => { el.textContent = clock(Number(el.dataset.since)); });
  setInterval(ticktock, 1000);

  // ---------- 试改 ----------
  const resultPath = (fix) => `fixes/${enc(fix.run)}/${enc(fix.pid)}/result`;
  const fixIds = (fix) => ({ run_id: fix.run, plan_id: fix.pid });
  const fixFor = (run, cid) => [...D.fixes.values()].reverse().find((x) => x.run === run && x.cid === cid && !["discarded", "rolled_back"].includes(x.status));

  async function prepare(run, cid) {
    if (D.preparing) return;
    D.problem = null; D.preparing = { run, cid };
    ctx.redraw(); tellShell();
    try {
      const body = { run_id: run, candidate_id: cid };
      let card = await call("POST", "fixes/prepare", body);
      if (card.status === "needs_confirmation") {
        const summary = ctx.lang() === "en" ? T("dk_sum_fix") : card.summary_zh;
        if (!await ask({ title: T("dk_ask_fix"), lines: [summary, T("dk_fix_tip")], ok: T("dk_ask_fix_ok") })) return;
        card = await call("POST", "fixes/prepare", { ...body, confirm_token: card.confirm_token });
      }
      D.fixes.set(fixKey(run, card.plan_id), { run, cid, pid: card.plan_id, card, status: "prepared" });
      toast(T("dk_done_plan"));
      await ctx.refresh();
      if (S.current === run) ctx.focus(cid);
    } catch (e) { fail(run, e.message); } finally { D.preparing = null; tellShell(); ctx.redraw(); }
  }

  async function act(fix, work) {
    if (!fix || fix.busy) return;
    fix.busy = true; D.problem = null; tellShell(); ctx.redraw();
    try { await work(); } catch (e) { fail(fix.run, e.message); }
    fix.busy = false; tellShell();
    await ctx.refresh(); ctx.redraw();
  }
  const runFix = (fix) => act(fix, async () => {
    const card = fix.card;
    const plan = S.view?.plans?.find((p) => p.id === fix.pid);
    if (S.current !== fix.run || !ctx.canRun(S.view) || !plan || plan.content_digest !== card.content_digest ||
        !["pending", "draft"].includes(plan.status)) throw new Error(T("dk_expired_plan"));
    const commands = card.commands_to_run.map((x) => x.cmd);
    const lines = [card.target, card.title_zh, T("plan_scope_title"), card.allowed_scope];
    if (card.allow_delete.length) lines.push(T("plan_allow_delete"), card.allow_delete);
    if (commands.length) lines.push(T("dk_commands"), commands);
    if (card.has_comparison) lines.push(T("plan_compare_caution"));
    if (!commands.length && !card.has_comparison) lines.push(T("dk_checks_no"));
    if (!await ask({ title: T("dk_approve"), lines, ok: T("dk_run_fix") })) return;
    // 方案可能看了很久，开始前换一张新的确认令牌。
    const fresh = await call("GET", resultPath(fix));
    if (fresh.status !== "prepared" || fresh.content_digest !== card.content_digest || !fresh.confirm_token)
      throw new Error(T("dk_expired_plan"));
    fix.job = await call("POST", "fixes/run", { ...fixIds(fix), confirm_token: fresh.confirm_token });
    fix.status = "running"; fix.since = Date.now();
    tick();
  });
  const isGit = (fix) => fix.card.workspace_mode === "git_worktree";
  const applyFix = (fix) => act(fix, async () => {
    if (!await ask({ title: T("dk_ask_apply", S.view?.project_name || ""), lines: [fix.card.target, fix.result.diffs.map((d) => d.file), T(isGit(fix) ? "dk_ask_apply_git" : "dk_ask_apply_folder"), !isGit(fix) && T("dk_limit_undo")], ok: T("dk_apply") })) return;
    const fresh = await call("GET", resultPath(fix));
    if (fresh.status !== "ready_to_apply" || !fresh.apply_token) throw new Error(T("dk_changed"));
    const reviewed = (r) => JSON.stringify([r.diffs, r.checks, r.review, r.metrics_compare]);
    if (reviewed(fresh) !== reviewed(fix.result)) { fix.result = fresh; throw new Error(T("dk_changed")); }
    fix.delivery = await call("POST", "fixes/apply", { ...fixIds(fix), apply_token: fresh.apply_token });
    fix.status = "applied";
  });
  const undoFix = (fix) => act(fix, async () => {
    if (!await ask({ title: T("dk_ask_undo"), lines: [fix.result.diffs.map((d) => d.file), T("dk_ask_undo_body")], ok: T("dk_ask_undo_ok") })) return;
    const fresh = await call("GET", resultPath(fix));
    await call("POST", "fixes/rollback", { ...fixIds(fix), rollback_token: fresh.rollback_token });
    fix.status = "rolled_back";
    toast(T("dk_undone"));
  });
  const dropFix = (fix) => act(fix, async () => {
    if (fix.status === "ready" && !await ask({ title: T("dk_ask_drop"), lines: [T("dk_ask_drop_body")], ok: T("dk_discard") })) return;
    await call("POST", "fixes/discard", fixIds(fix));
    fix.status = "discarded";
    toast(T("dk_dropped"));
  });
  async function stop(item) {
    if (!item || item.status !== "running") return;
    item.status = "cancelling"; ctx.redraw();
    try { await call("POST", `jobs/${item.job ? item.job.job_id : item.job_id}/cancel`); } catch (e) { item.status = "running"; fail(S.current, e.message); }
    tick();
  }

  // ---------- 改动对照 ----------
  // 解析统一 diff：跳过文件头，从第一个 @@ 开始编行号。
  function diffRows(text) {
    const rows = []; let a = 0; let b = 0; let on = false;
    for (const raw of String(text || "").replace(/\n$/, "").split("\n")) {
      const line = raw.replace(/\r$/, "");
      const h = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(.*)$/);
      if (h) { a = Number(h[1]); b = Number(h[2]); on = true; rows.push(["hunk", "", "", h[3].trim()]); continue; }
      if (!on) continue;
      if (line.startsWith("\\")) { rows.push(["hunk", "", "", line]); continue; }
      if (line[0] === "+") rows.push(["add", "", b++, line.slice(1)]);
      else if (line[0] === "-") rows.push(["del", a++, "", line.slice(1)]);
      else rows.push(["ctx", a++, b++, line.slice(1)]);
    }
    return rows;
  }
  const SIGN = { add: "+", del: "−" };
  const diffTable = (rows) => `<div class="diff-scroll" tabindex="0"><table class="diff"><tbody>${rows.map(([k, a, b, s]) => `<tr class="${k}"><td class="ln">${a}</td><td class="ln">${b}</td><td class="sig">${SIGN[k] || ""}</td><td class="src">${k === "hunk" ? esc(s) || "⋯" : esc(s) || " "}</td></tr>`).join("")}</tbody></table></div>`;
  const fold = (key, title, inner, open) => `<details class="more" data-key="${esc(key)}"${(S.open[key] ?? open) ? " open" : ""}><summary>${esc(title)}</summary><div class="more-body">${inner}</div></details>`;

  function diffHtml(fix) {
    const LIMIT = 300;
    return fix.result.diffs.map((d, i) => {
      const rows = diffRows(d.diff);
      const key = `diff-${fix.pid}-${i}`;
      const rest = rows.slice(LIMIT);
      return `<details class="diff-file" data-key="${esc(key)}"${(S.open[key] ?? i < 5) ? " open" : ""}><summary><code>${esc(d.file)}</code><span class="plus">+${esc(d.added)}</span><span class="minus">−${esc(d.deleted)}</span></summary>
        ${rows.length ? diffTable(rows.slice(0, LIMIT)) : `<pre class="doc-pre">${esc(d.diff)}</pre>`}
        ${rest.length ? fold(`${key}-rest`, T("dk_more_lines", rest.length), diffTable(rest)) : ""}</details>`;
    }).join("");
  }

  function metricHtml(m) {
    if (!m) return "";
    const val = (x) => esc(`${typeof x === "number" ? Number(x.toPrecision(4)) : x}${m.unit ? ` ${m.unit}` : ""}`);
    const pct = typeof m.delta_pct === "number" ? ` <b>${m.delta_pct > 0 ? "+" : "−"}${Math.abs(m.delta_pct).toFixed(1)}%</b>` : "";
    return `<p class="fix-metric" title="${esc(m.measured_by)}"><span class="muted">${esc(T("dk_metric"))}</span> <code>${val(m.before)}</code> → <code>${val(m.after)}</code>${pct}</p>`;
  }

  function resultHtml(fix, manual) {
    const r = fix.result;
    if (!r) return "";
    const issues = r.review?.issues || [];
    const checks = r.checks || [];
    const title = (k) => `<div class="plan-subhead"><span>${esc(T(k))}</span></div>`;
    return `<section class="fix-result">
      ${fix.status === "ready" && manual.length ? `<div>${title("dk_manual")}<ul class="plain-list">${manual.slice(0, 5).map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>` : ""}
      <div>${title("dk_view_changes")}${diffHtml(fix)}</div>
      ${issues.length ? `<div>${title("dk_issues")}<ul class="review-issues">${issues.map((x) => { const s = ctx.severity(x?.severity); return `<li><span class="sev ${s.cls}">${esc(s.label)}</span><span>${esc(x?.message || "")}</span></li>`; }).join("")}</ul></div>` : ""}
      ${checks.length ? fold(`fixchk-${fix.pid}`, `${T("dk_checks")} · ${checks.length}`, checks.map((c) => `<div class="fix-check"><span class="${c.ok ? "ok-txt" : "danger-txt"}">${c.ok ? "✓" : "✕"}</span><span>${esc(c.explain_zh)}</span><small>${esc(Number(c.duration_s || 0).toFixed(1))} s</small>${c.log_tail ? `<pre class="doc-pre">${esc(c.log_tail)}</pre>` : ""}</div>`).join(""), checks.some((c) => !c.ok)) : ""}
    </section>`;
  }

  function parts(fix) {
    const id = fixKey(fix.run, fix.pid);
    const b = (a, label, opt = {}) => btn(a, label, { ...opt, id, disabled: fix.busy });
    const retry = () => btn("retry", T("dk_retry"), { id, cls: "primary big", disabled: fix.busy || !!D.preparing });
    const out = (tone, title, note, acts = "", body = "") => ({ tone, title, note, acts, body });
    if (fix.status === "prepared") return out("accent", T("dk_prep_title"), esc(T(isGit(fix) ? "dk_mode_git" : "dk_mode_folder")), b("drop", T("dk_drop"), { cls: "quiet" }) + b("run", T("dk_run_fix"), { cls: "primary big" }));
    if (live(fix)) {
      const ending = fix.status === "cancelling";
      return out("accent", T("dk_run_title"), `${esc(T("dk_elapsed"))} <span data-since="${fix.since}"></span>`, btn("stopfix", T(ending ? "dk_stopping" : "dk_stop"), { id, disabled: ending, cls: "big" }), `<p class="next-status">${esc(T("dk_run_body"))}</p>`);
    }
    if (fix.status === "ready") {
      const r = fix.result;
      const bad = (r.checks || []).filter((c) => !c.ok).length;
      const sum = (k) => r.diffs.reduce((n, d) => n + (Number(d[k]) || 0), 0);
      const note = `<span class="fix-facts"><span>${esc(T("dk_files_n", r.diffs.length))} <span class="plus">+${sum("added")}</span> <span class="minus">−${sum("deleted")}</span></span><span class="${bad ? "danger-txt" : ""}">${esc(bad ? T("dk_checks_bad", bad) : r.checks?.length ? T("dk_checks_ok", r.checks.length) : T("dk_checks_no"))}</span>${r.review?.verdict ? `<span>${esc(sub("dk_review", r.review.verdict))}</span>` : ""}</span>`;
      return out("ok", T("dk_ready_title"), note, b("drop", T("dk_discard"), { cls: "quiet" }) + b("apply", T("dk_apply"), { cls: "primary big" }),
        metricHtml(r.metrics_compare) + (r.review?.review_mode === "same_family_independent" ? `<p class="next-hint">${esc(T("dk_same_family"))}</p>` : ""));
    }
    if (fix.status === "applied") return out("ok", T("dk_applied_title"), esc(isGit(fix) ? T(fix.delivery?.worktree_cleaned ? "dk_applied_git" : "dk_applied_git_left") : T("dk_applied_folder")), isGit(fix) ? "" : b("undo", T("dk_undo"), { cls: "big" }), metricHtml(fix.result?.metrics_compare));
    if (fix.status === "rolled_back") return out("muted", T("dk_undone"), "");
    if (fix.status === "discarded") return out("muted", T("dk_dropped"), "");
    const stopped = fix.status === "cancelled";
    return out(stopped ? "muted" : "bad", T(stopped ? "dk_stop_title" : "dk_fail_title"), "", b("drop", T("dk_clean"), { cls: "quiet" }) + retry(),
      stopped || !fix.message ? "" : `<p class="next-text fail">${esc(fix.message)}</p>`);
  }
  const sayHtml = (tone, title, note) => `<b class="tone-${tone}">${esc(title)}</b>${note ? `<span>${note}</span>` : ""}`;
  function fixHtml(fix) {
    const x = parts(fix);
    return `<div class="next tone-${x.tone}"><div class="next-title">${esc(x.title)}</div>${x.note ? `<p class="next-text">${x.note}</p>` : ""}${x.body}${x.acts ? `<div class="fix-acts">${x.acts}</div>` : ""}</div>`;
  }

  // ---------- 模型 ----------
  async function loadModels() {
    if (D.loadingModels) return;
    D.loadingModels = true;
    try { D.models = await call("GET", "providers"); D.modelsError = ""; } catch (e) { D.modelsError = e.message; }
    D.loadingModels = false;
    drawForm();
    if (dlg().open && D.dialog === "models" && !D.edit.busy) drawModels();
  }
  function modelRow(p) {
    const e = D.edit;
    const mine = e.name === p.name;
    const keyed = API_NAMES.has(p.name);
    const editable = keyed || p.name === "magpie";
    const state = p.configured ? "on" : editable ? "unset" : "off";
    const field = (k, label, ph, type = "text") => `<label><span>${esc(label)}</span><input data-desk="m-${k}" type="${type}" spellcheck="false" autocomplete="off" value="${k === "api_key" ? "" : esc(e.values[k] || "")}" placeholder="${esc(ph)}"></label>`;
    let more = mine ? modelStatus() : "";
    if (mine && e.use) {
      more = `<div class="m-form">
        ${p.name === "openai_compat" ? `<div class="m-presets"><span>${esc(T("dk_m_preset"))}</span>${PRESETS.map(([n, url]) => `<button type="button" class="link-btn" data-act="d-preset" data-id="${esc(url)}">${esc(n)}</button>`).join("")}</div>` : ""}
        ${keyed ? field("base_url", T("dk_m_url"), "https://…/v1") : p.name === "magpie" ? field("base_url", T("dk_m_url"), "http://127.0.0.1:3425") : ""}
        ${field("model", T("dk_m_model"), "")}
        ${keyed ? field("api_key", T("dk_m_key"), p.key_hint && e.values.base_url === p.base_url ? T("dk_m_key_keep", p.key_hint) : T("dk_m_key_ph"), "password") : ""}
        <div class="m-use"><span>${esc(T("dk_m_use"))}</span>${ROLES.map((r) => `<label><input type="checkbox" data-desk="use" value="${r}"${e.use.has(r) ? " checked" : ""}>${esc(sub("dk_m_roles", r))}</label>`).join("")}</div>
        ${more}<div class="fix-acts">${btn("msave", T("dk_m_save"), { cls: "primary", disabled: e.busy })}${btn("mtest", T("dk_m_test"), { id: p.name, disabled: e.busy })}</div></div>`;
    }
    const action = editable ? btn("medit", T("dk_m_set"), { id: p.name, cls: "btn-xs" }) : state === "on" ? btn("mtest", T("dk_m_test"), { id: p.name, cls: "btn-xs", disabled: e.busy }) : "";
    return `<div class="m-row"><div class="m-head"><i class="dot ${state === "on" ? "st-done" : "st-idle"}" aria-hidden="true"></i><div><b>${esc(sub("dk_m_names", p.name))}</b><small>${esc(p.model || sub("dk_m_subs", p.name))}</small></div><span class="m-state">${esc(T("dk_m_" + state))}</span>${action}</div>${more}</div>`;
  }
  function modelStatus() {
    const s = D.edit.status;
    return s ? `<p class="m-status ${s.ok === true ? "ok-txt" : s.ok === false ? "danger-txt" : "muted"}" role="status">${esc(s.text)}</p>` : "";
  }
  function drawModels() {
    const m = D.models;
    if (!m) { show("models", `${head(T("dk_models"))}<p class="note">${esc(D.modelsError || T("dk_model_wait"))}</p>`); return; }
    const options = (cur) => [...new Set([...m.providers.map((p) => p.name).filter(usable), cur])]
      .map((n) => `<option value="${esc(n)}"${n === cur ? " selected" : ""}>${esc(modelName(n))}${usable(n) || n === "none" ? "" : ` · ${esc(T(API_NAMES.has(n) ? "dk_m_unset" : "dk_m_off"))}`}</option>`).join("");
    const top = dlg().scrollTop;
    // 能用的排前面，懒得配置的人一眼就能看到现成的选择。
    const list = [...m.providers].sort((a, b) => Number(b.configured) - Number(a.configured));
    show("models", `${head(T("dk_models"))}
      <h3>${esc(T("dk_m_who"))}</h3><div class="m-roles">${ROLES.map((r) => `<label><span>${esc(sub("dk_m_roles", r))}</span><select data-desk="role" data-id="${r}"${D.edit.busy ? " disabled" : ""}>${options(m.roles[r])}</select></label>`).join("")}</div>
      <p class="nc-tip">${esc(T("dk_m_tip"))}</p>${D.edit.name ? "" : modelStatus()}
      <h3>${esc(T("dk_m_ways"))}</h3><div class="m-list">${list.map(modelRow).join("")}</div>`);
    const key = $('[data-desk="m-api_key"]', dlg());
    if (key) key.value = D.edit.values.api_key || "";
    if (D.edit.busy) for (const el of $$(".m-form input, .m-form button", dlg())) el.disabled = true;
    dlg().scrollTop = top;
  }
  function openModels() {
    D.returnToNew = D.dialog === "new";
    D.edit = noEdit(); drawModels();
    if (!D.models) loadModels();
  }
  function editModel(name) {
    if (D.edit.busy) return;
    if (D.edit.name === name && D.edit.use) { D.edit = noEdit(); drawModels(); return; }
    const used = ROLES.filter((r) => D.models.roles[r] === name);
    // 还没有可用模型时，默认三件事都交给它。
    D.edit = { ...noEdit(), name, values: { model: provider(name)?.model || "", base_url: provider(name)?.base_url || "" }, use: new Set(usable(D.models.roles.scout_analyst) ? used : ROLES) };
    drawModels();
    $('[data-desk^="m-"]', dlg())?.focus();
  }
  const settings = () => Object.fromEntries(Object.entries(D.edit.values).map(([k, v]) => [k, v.trim()]).filter(([, v]) => v));
  async function modelJob(text, work) {
    const edit = D.edit;
    const draw = () => { if (dlg().open && D.dialog === "models" && D.edit === edit) drawModels(); };
    edit.busy = true; edit.status = { text }; draw();
    try { edit.status = await work(edit); } catch (e) { edit.status = { ok: false, text: e.message }; }
    edit.busy = false; draw(); drawForm();
  }
  function validAddress() {
    if (!D.edit.use || settings().base_url) return true;
    D.edit.status = { ok: false, text: T("dk_m_url_need") }; drawModels(); return false;
  }
  function testModel(name) {
    if (D.edit.name !== name) D.edit = { ...noEdit(), name };
    if (!validAddress()) return;
    return modelJob(T("dk_m_testing"), async () => {
      const r = await call("POST", "providers/test", { name, settings: settings() });
      return { ok: r.ok, text: r.ok ? (API_NAMES.has(name) ? T("dk_m_ms", r.latency_ms) : T("dk_m_local")) : [r.message_zh, r.fix_hint_zh].filter(Boolean).join(" ") };
    });
  }
  function saveModel() {
    if (!validAddress()) return;
    if (!settings().model) { D.edit.status = { ok: false, text: T("dk_m_need") }; drawModels(); return; }
    modelJob(T("dk_m_saving"), async (edit) => {
      D.models = await call("POST", "providers/save", { name: edit.name, settings: settings(), roles: Object.fromEntries([...edit.use].map((r) => [r, edit.name])) });
      edit.values.api_key = "";
      return { ok: true, text: T("dk_m_saved") };
    });
  }
  function setRole(role, name) {
    D.edit = noEdit();
    modelJob(T("dk_m_saving"), async () => {
      D.models = await call("POST", "providers/save", { name, settings: {}, roles: { [role]: name } });
      return { ok: true, text: T("dk_m_saved") };
    });
  }

  // ---------- 事件 ----------
  const fixOf = (a) => D.fixes.get(a.dataset.id);
  const clicks = {
    new: () => openNew(), close: hide, yes: () => answer(true), no: () => answer(false),
    pick: () => shell.postMessage("pick"),
    target: (a) => { selectTarget(a.dataset.id); drawForm(); },
    goal: (a) => { D.form.goal = a.dataset.id; drawForm(); },
    start, models: openModels, reload: () => { D.modelsError = ""; D.models = null; drawForm(); loadModels(); },
    shell: (a) => { hide(); shell.postMessage(a.dataset.mode); },
    recheck: () => openNew(S.view?.target),
    dismiss: () => { D.problem = null; ctx.redraw(); },
    stoprun: (a) => stop(D.jobs.get(a.dataset.id)),
    fix: (a) => { ctx.closeDrawer(); prepare(S.current, a.dataset.id); },
    run: (a) => runFix(fixOf(a)), apply: (a) => applyFix(fixOf(a)), undo: (a) => undoFix(fixOf(a)), drop: (a) => dropFix(fixOf(a)),
    stopfix: (a) => stop(fixOf(a)),
    retry: async (a) => { const f = fixOf(a); await dropFix(f); if (f.status === "discarded") prepare(f.run, f.cid); },
    medit: (a) => editModel(a.dataset.id), mtest: (a) => testModel(a.dataset.id), msave: saveModel,
    preset: (a) => { changeAddress(a.dataset.id); drawModels(); $('[data-desk="m-model"]', dlg())?.focus(); },
  };
  document.addEventListener("click", (e) => {
    const a = e.target.closest("[data-act^='d-']");
    if (a && !a.disabled) clicks[a.dataset.act.slice(2)]?.(a);
  });
  function changeAddress(url) {
    if (url === D.edit.values.base_url) return;
    D.edit.values.base_url = url;
    D.edit.values.api_key = "";
    D.edit.status = null;
    const key = $('[data-desk="m-api_key"]', dlg());
    if (key) {
      const saved = provider(D.edit.name);
      key.value = "";
      key.placeholder = url === saved?.base_url && saved.key_hint ? T("dk_m_key_keep", saved.key_hint) : T("dk_m_key_ph");
    }
    $(".m-status", dlg())?.remove();
  }
  document.addEventListener("input", (e) => {
    const k = e.target.dataset?.desk;
    if (k === "cmd") D.form.cmd = e.target.value;
    else if (k === "use") D.edit.use[e.target.checked ? "add" : "delete"](e.target.value);
    else if (k === "m-base_url") changeAddress(e.target.value);
    else if (k?.startsWith("m-")) {
      D.edit.values[k.slice(2)] = e.target.value;
      D.edit.status = null;
      $(".m-status", dlg())?.remove();
    }
  });
  document.addEventListener("change", (e) => { if (e.target.dataset?.desk === "role") setRole(e.target.dataset.id, e.target.value); });
  document.addEventListener("keydown", (e) => {
    if (e.target.getAttribute?.("role") !== "radio" || !["ArrowLeft", "ArrowRight"].includes(e.key)) return;
    const list = $$("[role=radio]", e.target.parentElement);
    const next = list[(list.indexOf(e.target) + (e.key === "ArrowRight" ? 1 : list.length - 1)) % list.length];
    e.preventDefault(); next.focus(); next.click();
  });
  // 关闭事件会晚一拍到达。若此时已经打开了下一个对话框，就不要清掉它的状态。
  dlg().addEventListener("close", () => {
    if (dlg().open) return;
    const back = D.dialog === "models" && D.returnToNew;
    D.dialog = ""; D.onAnswer?.(false);
    D.edit = noEdit(); dlg().replaceChildren();
    if (back) openNew();
  });

  shell.addEventListener("message", ({ data }) => {
    if (data.event === "picked") { if (data.path) selectTarget(data.path); drawForm(); return; }
    if (data.event === "started") { D.shellBusy = true; ctx.follow(data.id, data.mode === "preview" ? "overview" : "actions"); }
    else if (data.event === "done" || data.event === "error") { D.shellBusy = false; ctx.settle(data.event === "error"); }
    relabel(); drawForm();
  });

  function relabel() {
    const b = $("#desktopNew");
    b.textContent = T(D.shellBusy ? "dk_busy" : "dk_new");
    b.disabled = D.shellBusy;
    $("#desktopModels").textContent = T("dk_models");
  }
  document.documentElement.classList.add("desktop");
  loadModels();

  return {
    relabel, fixHtml, resultHtml, ticktock,
    prefs: (lang, theme) => shell.postMessage(`prefs:${lang}:${theme}`),
    ready: () => shell.postMessage("ready"),
    // 首页已经画好且内容没变时返回 null，避免定时刷新打断正在输入的内容。
    home: () => ($("[data-desk-home]") && D.homeSig === JSON.stringify([ctx.lang(), recent()]) ? null : homeHtml()),
    fix: (run, pid) => D.fixes.get(fixKey(run, pid)),
    stageLabel: (fix) => sub("dk_stage", fix.status === "cancelling" ? "running" : fix.status),
    stopRun(v) {
      const j = D.jobs.get(v.id);
      return j && live(j) ? btn("stoprun", T(j.status === "running" ? "dk_stop" : "dk_stopping"), { id: v.id, cls: "btn-xs", disabled: j.status !== "running" }) : "";
    },
    fixOf: fixFor,
    bodyHtml: (fix) => parts(fix).body,
    // 底栏始终只放当前这条建议的下一步。只有本次窗口里完成的检查才能直接试改。
    dock(item, v) {
      const fix = fixFor(v.id, item.id);
      if (fix) { const x = parts(fix); return { say: sayHtml(x.tone, x.title, x.note), acts: x.acts }; }
      const now = D.preparing;
      if (now?.run === v.id && now.cid === item.id) return { say: sayHtml("accent", T("dk_fix_wait"), esc(T("dk_fix_tip"))), acts: btn("fix", T("dk_fix"), { id: item.id, cls: "primary big", disabled: true, busy: true }) };
      if (v.tamper_warning || !v.target) return { say: "", acts: "" };
      if (D.jobs.get(v.id)?.status === "done" && ctx.canRun(v)) return { say: `<span>${esc(T("dk_fix_tip"))}</span>`, acts: btn("fix", T("dk_fix"), { id: item.id, cls: "primary big", disabled: !!now }) };
      if (v.simulated || live(D.jobs.get(v.id) || {})) return { say: "", acts: "" };
      return { say: sayHtml("muted", T("dk_old_title"), esc(T("dk_old_body"))), acts: btn("recheck", T("dk_recheck"), { cls: "big" }) };
    },
    // 说明当前记录能不能在窗口里操作，并给出下一步按钮。
    notices(v, notice) {
      const out = [];
      const note = (title, body, label) => out.push(notice("info", "i", title, body, "", { compact: true, action: btn("recheck", label, { cls: "btn-xs" }) }));
      if (D.problem?.run === v.id) out.push(notice("bad", "!", T("dk_problem"), D.problem.message, "", { compact: true, action: btn("dismiss", T("dk_dismiss"), { cls: "btn-xs quiet" }) }));
      if (v.kind === "patrol" || v.simulated || v.status !== "done" || !v.target || v.tamper_warning) return out;
      if (v.dry) note(T("dk_dry_title"), T("dk_dry_body"), T("dk_dry_go"));
      return out;
    },
    recheck: (v) => (v.target && !v.simulated && v.kind !== "patrol" ? `<div class="fix-acts">${btn("recheck", T("dk_recheck"), { cls: "primary" })}</div>` : ""),
  };
};
