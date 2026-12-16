"use strict";
/* 优化侦察面板：纯本地只读前端，全部外部文本先转义再渲染，严格统一外链白名单。 */
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const enc = encodeURIComponent;
  const MAX_MD_CHARS = 300000;

  const I18N = {
    zh: {
      app_name: "优化侦察面板", app_sub: "optiscout · 做法升级的 Dependabot", search: "搜索项目或运行记录",
      all_projects: "全部项目", no_runs: "还没有侦察记录", no_runs_tip: "把项目文件夹拖到 拖拽文件夹侦察.cmd（或 optiscout-drop.cmd）上，或在终端运行：",
      run_not_found: "找不到指定的运行记录", run_not_found_tip: "请确认当前面板对应的记录目录是否正确，或从左侧列表手动选择其他记录。",
      pick_run: "请选择一条运行记录", conn_ok: "实时同步中", conn_lost: "连接中断，重试中…", server_gone: "面板服务已退出，请重新打开窗口",
      tab_actions: "行动清单", tab_progress: "实时进度", tab_competitors: "竞品对比", tab_patrol: "巡逻变化", tab_plans: "方案审批", tab_report: "完整报告", tab_overview: "项目概况",
      st_running: "侦察中", st_done: "已完成", st_partial: "未查完", st_failed: "中断/失败", st_idle: "待运行",
      step_scan: "扫描项目", step_scout: "检索参考", step_report: "生成报告", step_patrol: "巡逻比对",
      kind_run: "侦察", kind_patrol: "巡逻",
      sim_title: "演示数据提示", sim_body: "本次运行使用了模拟后端或离线测试数据，仅作流程展示，不能作为真实调研结论。",
      tamper_title: "只读保护报警：目标目录发生变动", tamper_body: "侦察期间检测到目标项目文件改动，本次结果已作废，已保留现场且未自动回滚。",
      partial_title: "本次未查完（已保留断点进度）", partial_tip: "达到预算上限或手动中断，绝不是“无变化”。复制下面命令可从断点继续：",
      failed_title: "运行中断或失败", failed_tip: "已保留已完成阶段的记录，可直接复制命令续跑：",
      pending_plans_title: "有待审批的改进方案", pending_plans_tip: "本面板严格只读，请在终端核对并执行白名单批准命令。",
      hero_kicker: "一句话结论", kpi_total: "候选总数", kpi_replace: "可直接换库", kpi_adapt: "值得借鉴", kpi_unverified: "未核实/待确认",
      top3_title: "最值得做的 3 件事", top3_sub: "按影响、风险与投入排序，每条答齐三问",
      no_top3: "本次暂无已核实且建议立即推进的优化项。",
      badge_replace: "别自己写了，用现成库", badge_gpl: "GPL/AGPL 只借思路，禁止照抄", badge_archived: "仓库已归档",
      batch2_tag: "第二批开放", batch2_tip: "该命令将在第二批后端完成后启用",
      q_prob: "现在哪里不好", q_gain: "换了能好多少", q_cost: "代价是什么",
      adopt_title: "别自己写了，用现成库", rest_title: "其余已核实建议", unverified_title: "未核实 / 待人工确认", rejected_title: "已评估暂不处理",
      copy: "复制命令", copied: "已复制到剪贴板", detail: "查看证据与详情", view_plan_md: "查看完整任务书",
      unverified_link: "链接未核实",
      progress_title: "实时侦察事件流", progress_empty: "尚无 events.jsonl 事件记录（旧版本运行或尚未开始）。",
      comp_title: "同类项目对比", comp_empty: "本次未取得已核实的同类项目结果。", gap_title: "从竞品发现的功能差距",
      patrol_title: "巡逻变化跟踪", patrol_empty_title: "巡逻模式（第二批开放）",
      patrol_empty_body: "巡逻模式会持续跟踪已收录库的新版本、归档、许可证变更及源码改动，无实质变化时零模型调用。",
      patrol_init: "本次为首次建立基线，按规矩不推送提醒，后续巡逻将只报告实质变化。",
      patrol_init_empty: "首次基线已建立，后续运行 patrol 将对比实质变化。",
      patrol_incomplete: "巡逻预算耗尽未查完，当前列表为部分结果，绝不视为“无变化”。",
      patrol_incomplete_empty: "本次巡逻因预算或中断未能检查完毕，不能判定为“无变化”，请续跑完成剩余检查。",
      patrol_done_empty: "本次巡逻已完成，未发现需要提醒的新变化。",
      patrol_act: "建议立即处理（act）", patrol_watch: "持续关注（watch）", patrol_dismissed: "已驳回 / 忽略",
      plan_title: "方案与白名单审批", plan_empty_title: "当前运行还没有生成改进方案（第二批开放）",
      plan_empty_body: "第二批开放 `optiscout plan` 后，生成的自包含任务书与白名单审批状态会自动展示在这里。",
      plan_stale: "原批准已失效（计划改动或基线漂移），必须重新审查并批准。",
      plan_status: { draft: "待审批", approved: "已批准", rejected: "已驳回", stale: "已失效" },
      approve_cmd: "批准命令", reject_cmd: "驳回命令",
      rail_profile: "项目画像", rail_lang: "语言分布", rail_risks: "许可证与维护警示", rail_files: "原始记录文件",
      f_files: "文本文件", f_lines: "代码行数", f_license: "项目许可", f_git: "Git 基线", f_dirty: "工作区",
      dirty_yes: "有未提交改动", dirty_no: "干净", dirty_unk: "未知",
      no_risks: "未发现 GPL/AGPL 或归档高风险项",
      lvl: { high: "高", med: "中", low: "低" },
      verdict: { replace_with_library: "改用现成库", adapt_implementation: "借鉴实现", write_ourselves: "自行实现", no_action: "暂不处理" },
      d_overview: "建议详情", d_refs: "参考元数据", d_raw: "原始 JSON", d_file: "文件内容",
      loading: "加载中…", load_fail: "加载失败", truncated: "文件较长，仅展示部分内容。", close: "关闭",
      theme_dark: "深色", theme_light: "浅色",
      f_loc: "代码位置", f_evidence: "本地证据", f_verify: "验证方法", f_reason: "评审理由", f_issues: "核实问题",
      secret_masked: (t) => `疑似密钥（${t}），仅保留位置，不展示原文`,
    },
    en: {
      app_name: "OptiScout Panel", app_sub: "optiscout · Dependabot for better implementations", search: "Search projects or runs",
      all_projects: "All projects", no_runs: "No scout runs yet", no_runs_tip: "Drag a project folder onto optiscout-drop.cmd or run:",
      run_not_found: "Requested run not found", run_not_found_tip: "Verify the panel record directory or choose a run from the sidebar.",
      pick_run: "Select a run", conn_ok: "Live", conn_lost: "Disconnected, retrying…", server_gone: "Panel server stopped; reopen window",
      tab_actions: "Actions", tab_progress: "Progress", tab_competitors: "Competitors", tab_patrol: "Patrol", tab_plans: "Plans", tab_report: "Report", tab_overview: "Overview",
      st_running: "Running", st_done: "Done", st_partial: "Partial", st_failed: "Failed", st_idle: "Idle",
      step_scan: "Scan", step_scout: "Scout", step_report: "Report", step_patrol: "Patrol",
      kind_run: "Scout", kind_patrol: "Patrol",
      sim_title: "Simulated Data", sim_body: "This run used mock backends or offline fixtures and is for preview only.",
      tamper_title: "Read-only Guard Alert: Target Modified", tamper_body: "Files changed during read-only inspection. Result invalidated; workspace left untouched.",
      partial_title: "Incomplete Run (Checkpoint Saved)", partial_tip: "Stopped due to budget or interrupt; never treated as 'no changes'. Resume with:",
      failed_title: "Run Interrupted or Failed", failed_tip: "Completed stages are preserved. Resume with:",
      pending_plans_title: "Plans Awaiting Approval", pending_plans_tip: "This panel is strictly read-only. Copy whitelist commands to approve in terminal.",
      hero_kicker: "Executive Summary", kpi_total: "Candidates", kpi_replace: "Use Library", kpi_adapt: "Adapt Idea", kpi_unverified: "Unverified",
      top3_title: "Top 3 Worth Doing", top3_sub: "Ranked by impact, risk, and effort",
      no_top3: "No verified actionable recommendations yet.",
      badge_replace: "Don't Reinvent: Use Library", badge_gpl: "GPL/AGPL: Ideas Only, No Copy", badge_archived: "Archived Repo",
      batch2_tag: "Batch 2", batch2_tip: "Enabled when Batch 2 backend lands",
      q_prob: "What's wrong now", q_gain: "Expected gain", q_cost: "Trade-off & cost",
      adopt_title: "Ready-to-Use Libraries", rest_title: "Other Verified Suggestions", unverified_title: "Unverified / Needs Check", rejected_title: "No Action",
      copy: "Copy", copied: "Copied to clipboard", detail: "Evidence & Details", view_plan_md: "View Plan Brief",
      unverified_link: "Unverified URL",
      progress_title: "Live Event Stream", progress_empty: "No events.jsonl entries recorded.",
      comp_title: "Competitor Comparison", comp_empty: "No verified competitors found.", gap_title: "Feature Gaps from Competitors",
      patrol_title: "Patrol Changes", patrol_empty_title: "Patrol Mode (Coming in Batch 2)",
      patrol_empty_body: "Patrol tracks new library releases, archival, license changes, and local edits with zero model calls when unchanged.",
      patrol_init: "Initial baseline run: notifications suppressed by design.",
      patrol_init_empty: "Initial baseline recorded; subsequent patrol runs will compare against it.",
      patrol_incomplete: "Patrol stopped on budget limit; results are partial, not 'no changes'.",
      patrol_incomplete_empty: "Patrol did not finish; cannot conclude 'no changes'. Resume to complete.",
      patrol_done_empty: "Patrol finished with no actionable changes.",
      patrol_act: "Actionable (act)", patrol_watch: "Watchlist (watch)", patrol_dismissed: "Dismissed / Ignored",
      plan_title: "Plans & Whitelist Approval", plan_empty_title: "No Plans Generated Yet (Coming in Batch 2)",
      plan_empty_body: "Once Batch 2 enables `optiscout plan`, generated briefs and approval states appear here.",
      plan_stale: "Approval invalidated (plan edited or baseline drifted); re-approval required.",
      plan_status: { draft: "Pending", approved: "Approved", rejected: "Rejected", stale: "Stale" },
      approve_cmd: "Approve", reject_cmd: "Reject",
      rail_profile: "Project Profile", rail_lang: "Languages", rail_risks: "License & Upkeep Alerts", rail_files: "Raw Files",
      f_files: "Text files", f_lines: "Lines", f_license: "License", f_git: "Git HEAD", f_dirty: "Worktree",
      dirty_yes: "Dirty", dirty_no: "Clean", dirty_unk: "Unknown",
      no_risks: "No GPL/AGPL or archived risks detected",
      lvl: { high: "High", med: "Med", low: "Low" },
      verdict: { replace_with_library: "Use Library", adapt_implementation: "Adapt Idea", write_ourselves: "Build In-house", no_action: "No Action" },
      d_overview: "Overview", d_refs: "References", d_raw: "Raw JSON", d_file: "File",
      loading: "Loading…", load_fail: "Failed to load", truncated: "File truncated.", close: "Close",
      theme_dark: "Dark", theme_light: "Light",
      f_loc: "Locations", f_evidence: "Evidence", f_verify: "Verification", f_reason: "Rationale", f_issues: "Issues",
      secret_masked: (t) => `Suspected secret (${t}); location only`,
    },
  };

  let lang = localStorage.getItem("os.lang") || ((navigator.language || "").toLowerCase().startsWith("zh") ? "zh" : "en");
  let theme = localStorage.getItem("os.theme") || "dark";
  const T = (k, ...a) => { const v = I18N[lang][k] ?? I18N.zh[k] ?? k; return typeof v === "function" ? v(...a) : v; };
  const TM = (k, sub) => (I18N[lang][k] || {})[sub] ?? (I18N.zh[k] || {})[sub] ?? sub;

  function parseHash() {
    return Object.fromEntries(location.hash.slice(1).split("&").filter((x) => x.includes("=")).map((kv) => {
      const i = kv.indexOf("=");
      try { return [kv.slice(0, i), decodeURIComponent(kv.slice(i + 1))]; } catch { return [kv.slice(0, i), ""]; }
    }));
  }
  const H = parseHash();
  const S = {
    runs: [], projects: [], current: H.run || "", requestedRun: H.run || "", missingRequested: "",
    projFilter: "", filter: "",
    view: null, stamp: "", sig: "", tab: H.tab || "actions",
    drawer: null, drawerSeq: 0, conn: true, fails: 0, polling: false, reqId: 0, loadError: "",
  };

  const ICON = {
    sun: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>',
    moon: '<svg viewBox="0 0 24 24"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>',
    check: '<svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
  };
  const LANG_COLORS = ["#38bdf8", "#34d399", "#818cf8", "#fbbf24", "#f472b6", "#fb923c", "#94a3b8"];

  // 统一严格三条件外链校验：status === "verified" && link_safe === true && 合法 http(s):// URL
  function safeHref(url, verified, linkSafe) {
    if (!verified || linkSafe !== true || typeof url !== "string") return null;
    const u = url.trim();
    if (!/^https?:\/\/[^\s<>"'`]+$/i.test(u)) return null;
    return esc(u);
  }

  function refLinkHtml(ref) {
    const name = esc((ref && ref.name) || "未命名");
    const href = safeHref(ref && ref.url, ref && ref.status === "verified", ref && ref.link_safe);
    if (href) return `<a href="${href}" target="_blank" rel="noopener noreferrer">${name}</a>`;
    return `<span class="unverified-link">${name} <small>(${esc(T("unverified_link"))})</small></span>`;
  }

  function verifiedUrlSet(v) {
    const urls = new Set();
    const addRef = (r) => {
      if (r && r.status === "verified" && r.link_safe === true && typeof r.url === "string") {
        const u = r.url.trim();
        if (/^https?:\/\/[^\s<>"'`]+$/i.test(u)) urls.add(u);
      }
    };
    const rep = (v && v.report) || {};
    for (const item of (rep.items || [])) for (const r of (item.refs || [])) addRef(r);
    for (const c of (rep.competitors || [])) addRef(c);
    for (const ch of ((v && v.patrol && v.patrol.changes) || [])) addRef(ch.ref);
    for (const p of ((v && v.plans) || [])) for (const r of (p.refs || [])) addRef(r);
    return urls;
  }

  function toast(msg) {
    const el = $("#toast");
    el.textContent = msg;
    el.hidden = false;
    clearTimeout(toast.t);
    toast.t = setTimeout(() => { el.hidden = true; }, 1700);
  }

  async function api(url, ms = 20000) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), ms);
    try {
      const r = await fetch(url, { cache: "no-store", signal: ctl.signal });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) { const e = new Error(d.error || String(r.status)); e.http = r.status; throw e; }
      return d;
    } finally { clearTimeout(timer); }
  }

  const mdhm = (s) => (s || "").replace("T", " ").slice(5, 16);
  const hms = (s) => (s || "").replace("T", " ").slice(11, 19);

  // ---------- 安全 Markdown 渲染（先全量 esc、限长、外链仅放行已核实白名单） ----------
  function inline(s, allowUrls) {
    const codes = [];
    let t = esc(s).replace(/`([^`]+)`/g, (_, c) => { codes.push(c); return `\u0000${codes.length - 1}\u0000`; });
    t = t.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\[([^\]]+)\]\((?:&lt;)?([^)\s<>]+?)(?:&gt;)?\)/g, (_, txt, rawUrl) => {
        const u = rawUrl.replace(/&amp;/g, "&");
        if (allowUrls && allowUrls.has(u) && /^https?:\/\/[^\s<>"'`]+$/i.test(u)) {
          return `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${txt}</a>`;
        }
        return `<span class="unverified-link">${txt}</span>`;
      });
    return t.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${codes[i]}</code>`);
  }

  function md(src, allowUrls) {
    const raw = String(src ?? "");
    if (raw.length > MAX_MD_CHARS) {
      return `<p class="note">${esc(T("truncated"))}</p><pre class="doc-pre">${esc(raw.slice(0, MAX_MD_CHARS))}</pre>`;
    }
    const lines = raw.replace(/\r\n?/g, "\n").split("\n");
    const out = []; let para = []; let i = 0; let openDetails = 0;
    const flush = () => { if (para.length) { out.push(`<p>${para.map((x) => inline(x, allowUrls)).join("<br>")}</p>`); para = []; } };
    while (i < lines.length) {
      const l = lines[i];
      const trimmed = l.trim();
      if (trimmed === "<details>") { flush(); openDetails++; out.push("<details>"); i++; continue; }
      if (trimmed === "</details>" && openDetails > 0) { flush(); openDetails--; out.push("</details>"); i++; continue; }
      const sumM = trimmed.match(/^<summary>(.+)<\/summary>$/);
      if (sumM && openDetails > 0) { flush(); out.push(`<summary>${esc(sumM[1])}</summary>`); i++; continue; }
      const fence = l.match(/^\s*(`{3,}|~{3,})\s*([\w+.-]*)/);
      if (fence) {
        flush(); const mark = fence[1]; const buf = []; i++;
        while (i < lines.length && !(lines[i].trim().startsWith(mark[0].repeat(mark.length)) && /^\s*[`~]+\s*$/.test(lines[i]))) { buf.push(lines[i]); i++; }
        i++; out.push(`<pre><code>${esc(buf.join("\n"))}</code></pre>`); continue;
      }
      if (!trimmed) { flush(); i++; continue; }
      const h = l.match(/^(#{1,6})\s+(.*)$/);
      if (h) { flush(); out.push(`<h${h[1].length}>${inline(h[2], allowUrls)}</h${h[1].length}>`); i++; continue; }
      if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(l)) { flush(); out.push("<hr>"); i++; continue; }
      if (/^\s*>/.test(l)) {
        flush(); const buf = [];
        while (i < lines.length && /^\s*>/.test(lines[i])) { buf.push(lines[i].replace(/^\s*>\s?/, "")); i++; }
        out.push(`<blockquote>${md(buf.join("\n"), allowUrls)}</blockquote>`); continue;
      }
      if (/^\s*\|.*\|\s*$/.test(l) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
        flush();
        const row = (x) => x.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
        const head = row(l); i += 2; const rows = [];
        while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) { rows.push(row(lines[i])); i++; }
        out.push(`<table><thead><tr>${head.map((c) => `<th>${inline(c, allowUrls)}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${inline(c, allowUrls)}</td>`).join("")}</tr>`).join("")}</tbody></table>`);
        continue;
      }
      if (/^\s*([-*+]|\d+[.)])\s+/.test(l)) {
        flush(); const ordered = /^\s*\d/.test(l); const items = [];
        while (i < lines.length && /^\s*([-*+]|\d+[.)])\s+/.test(lines[i])) {
          items.push(lines[i].replace(/^\s*([-*+]|\d+[.)])\s+/, "")); i++;
        }
        const tag = ordered ? "ol" : "ul";
        out.push(`<${tag}>${items.map((x) => `<li>${inline(x, allowUrls)}</li>`).join("")}</${tag}>`); continue;
      }
      para.push(l); i++;
    }
    flush();
    while (openDetails-- > 0) out.push("</details>");
    return out.join("");
  }

  // ---------- 侧栏 ----------
  function renderSidebar() {
    const pf = $("#projFilter");
    if (S.projects.length > 1) {
      pf.innerHTML = `<button class="pf-btn ${!S.projFilter ? "on" : ""}" data-act="proj" data-key="">${esc(T("all_projects"))}</button>` +
        S.projects.map((p) => `<button class="pf-btn ${S.projFilter === p.project_key ? "on" : ""}" data-act="proj" data-key="${esc(p.project_key)}" title="${esc(p.name)}">${esc(p.name)}</button>`).join("");
    } else pf.innerHTML = "";

    const q = S.filter.trim().toLowerCase();
    const list = S.runs.filter((r) => {
      if (S.projFilter && r.project_key !== S.projFilter) return false;
      if (!q) return true;
      return `${r.project_name} ${r.id} ${r.target}`.toLowerCase().includes(q);
    });
    const box = $("#runs");
    box.innerHTML = list.length ? list.map((r) => {
      const kCls = r.kind === "patrol" ? "patrol" : "";
      const kLbl = r.kind === "patrol" ? T("kind_patrol") : T("kind_run");
      const meta = [mdhm(r.created), T(`st_${r.status}`), r.has_report && r.replace_count ? `${r.replace_count} 可换库` : r.has_report && r.total_count ? `${r.verified_count}/${r.total_count}` : ""].filter(Boolean).join(" · ");
      return `<button class="run-item ${r.id === S.current ? "active" : ""}" data-act="select" data-id="${esc(r.id)}">
        <i class="dot st-${esc(r.status)}"></i>
        <span class="run-main">
          <span class="run-title"><span>${esc(r.project_name)}</span><em class="kind-tag ${kCls}">${esc(kLbl)}</em></span>
          <span class="run-meta">${esc(meta)}</span>
        </span>
      </button>`;
    }).join("") : `<p class="muted" style="padding:14px 10px;font-size:12.5px">${esc(q ? "—" : T("no_runs"))}</p>`;

    $("#runSel").innerHTML = (S.current ? "" : `<option value="">${esc(T("pick_run"))}</option>`) +
      S.runs.map((r) => `<option value="${esc(r.id)}" ${r.id === S.current ? "selected" : ""}>${esc(r.project_name)} · ${esc(mdhm(r.created))} · ${esc(T(`st_${r.status}`))}</option>`).join("");
  }

  // ---------- 头部、步进器、横幅 ----------
  function renderHead(v) {
    const stCls = v.status === "done" ? "ok" : v.status === "running" ? "info" : v.status === "partial" ? "warn" : v.status === "failed" ? "bad" : "";
    const chips = [
      `<span class="chip ${stCls} strong"><i class="dot st-${esc(v.status)}"></i>${esc(T(`st_${v.status}`))}</span>`,
      `<span class="chip ${v.kind === "patrol" ? "indigo" : ""}">${esc(v.kind === "patrol" ? T("kind_patrol") : T("kind_run"))}</span>`,
    ];
    if (v.simulated) chips.push(`<span class="chip info">${esc(T("sim_title"))}</span>`);
    if (v.dry) chips.push('<span class="chip warn">预演模式</span>');
    if (v.tamper_warning) chips.push('<span class="chip bad strong">只读变动报警</span>');
    $("#head").innerHTML = `<div><h1>${esc(v.project_name)}</h1><div class="chips">${chips.join("")}</div></div>
      <div class="head-right">
        <div class="head-time mono">${esc(v.id)}</div>
        <div class="head-time">${esc(mdhm(v.created))}${v.finished ? ` → ${esc(hms(v.finished))}` : ""}</div>
      </div>`;
    document.title = `${v.project_name} · ${T("app_name")}`;
  }

  function renderStepper(v) {
    const seq = v.kind === "patrol" ? ["patrol"] : ["scan", "scout", "report"];
    const stages = v.stages || {};
    const prog = v.progress || {};
    let doneCount = 0;
    const items = seq.map((k, idx) => {
      // 缺失阶段严格按 todo 显示，绝不误标为 done
      const st = (stages[k] && stages[k].status) || "todo";
      if (st === "done") doneCount++;
      const cls = st === "done" ? "done" : st === "running" ? "active" : st === "partial" ? "partial" : st === "failed" ? "failed" : "todo";
      const dot = cls === "done" ? ICON.check : cls === "failed" ? "✕" : cls === "partial" ? "!" : String(idx + 1);
      return `<li class="step ${cls}"><span class="step-dot">${dot}</span><span>${esc(T(`step_${k}`))}</span></li>`;
    }).join("");
    let pct = Math.round((doneCount / Math.max(1, seq.length)) * 100);
    if (v.status === "running") {
      const si = Math.max(0, Number(prog.stage_index || 0) - 1);
      const stot = Math.max(1, Number(prog.stage_total || seq.length));
      const sub = prog.total > 0 ? Math.min(1, Number(prog.current || 0) / Number(prog.total)) : 0;
      pct = Math.max(pct, Math.min(98, Math.round(((si + sub) / stot) * 100)));
    }
    const label = prog.label || T(`st_${v.status}`);
    $("#stepper").innerHTML = `<div class="stepper-wrap"><ol class="steps">${items}</ol>
      <div class="prog-bar"><div class="prog-track"><div class="prog-fill" style="width:${pct}%"></div></div><span class="mono">${pct}%</span><span>${esc(label)}</span></div></div>`;
  }

  function cmdRow(cmd, label, opt = {}) {
    const disabled = !!opt.disabled;
    const tag = opt.tag ? `<span class="chip">${esc(opt.tag)}</span>` : "";
    const btnCls = opt.primary && !disabled ? "btn primary" : "btn";
    const btn = disabled
      ? `<button class="${btnCls}" disabled title="${esc(opt.tip || T("batch2_tip"))}">${esc(label || T("copy"))}</button>`
      : `<button class="${btnCls}" data-act="copy" data-copy="${esc(cmd)}">${esc(label || T("copy"))}</button>`;
    return `<div class="cmd-row"><code>${esc(cmd)}</code>${tag}${btn}${opt.extra || ""}</div>`;
  }

  function renderResumeControl(v) {
    // N7：集中门禁——存在变动警报或正在运行时绝不展示续跑按钮；未开放的巡逻续跑保持禁用
    if (!v || !v.resume_cmd || v.tamper_warning || v.status === "running") return "";
    if (v.kind === "patrol" && !(v.batch2_ready && v.batch2_ready.patrol)) {
      return cmdRow(v.resume_cmd, `${T("copy")}（${T("batch2_tag")}）`, { disabled: true });
    }
    return cmdRow(v.resume_cmd);
  }

  function renderBanner(v) {
    const out = [];
    if (v.tamper_warning) {
      const files = ((v.tamper_detail || {}).changed || []).slice(0, 6).join("、");
      out.push(`<div class="banner bad"><div class="banner-icon">!</div><div class="banner-body"><b>${esc(T("tamper_title"))}</b><p>${esc(T("tamper_body"))}${files ? `（涉及：${esc(files)}）` : ""}</p></div></div>`);
    }
    if (v.status === "partial") {
      out.push(`<div class="banner warn"><div class="banner-icon">!</div><div class="banner-body"><b>${esc(T("partial_title"))}</b><p>${esc((v.error && v.error.message) || T("partial_tip"))}</p>${renderResumeControl(v)}</div></div>`);
    } else if (v.status === "failed") {
      out.push(`<div class="banner bad"><div class="banner-icon">✕</div><div class="banner-body"><b>${esc(T("failed_title"))}</b><p>${esc((v.error && v.error.message) || T("failed_tip"))}</p>${renderResumeControl(v)}</div></div>`);
    }
    if (v.simulated) {
      out.push(`<div class="banner info"><div class="banner-icon">i</div><div class="banner-body"><b>${esc(T("sim_title"))}</b><p>${esc(T("sim_body"))}</p></div></div>`);
    }
    const pendingPlans = (v.plans || []).filter((p) => p.status === "draft" || p.status === "stale");
    if (pendingPlans.length) {
      out.push(`<div class="banner warn"><div class="banner-icon">P</div><div class="banner-body"><b>${esc(T("pending_plans_title"))}（${pendingPlans.length}）</b><p>${esc(T("pending_plans_tip"))}</p></div></div>`);
    }
    $("#banner").innerHTML = out.join("");
  }

  function renderTabs(v) {
    const r = v.report || {};
    const topN = (r.top3 || []).length;
    const evN = (v.events || []).length;
    const compN = (r.competitors || []).length;
    const patrolN = ((v.patrol || {}).changes || []).length;
    const planN = (v.plans || []).length;
    const tabs = [
      { id: "actions", label: T("tab_actions"), n: topN || (r.items || []).length },
      { id: "progress", label: T("tab_progress"), n: evN },
      { id: "competitors", label: T("tab_competitors"), n: compN },
      { id: "patrol", label: T("tab_patrol"), n: patrolN },
      { id: "plans", label: T("tab_plans"), n: planN },
      { id: "report", label: T("tab_report"), n: 0 },
      { id: "overview", label: T("tab_overview"), n: 0, cls: "overview" },
    ];
    $("#tabs").innerHTML = tabs.map((t) =>
      `<button class="tab ${t.cls || ""} ${S.tab === t.id ? "on" : ""}" data-act="tab" data-tab="${t.id}">${esc(t.label)}${t.n ? `<span class="n">${t.n}</span>` : ""}</button>`
    ).join("");
  }

  // ---------- 卡片渲染 ----------
  function renderRefPill(ref) {
    const cls = ref.license_level === "danger" ? "danger" : (ref.license_level === "warn" || ref.archived) ? "warn" : "";
    const meta = [];
    if (ref.stars != null) meta.push(`★ ${ref.stars}`);
    if (ref.version) meta.push(`v${ref.version}`);
    if (ref.license) meta.push(ref.license);
    if (ref.last_update) meta.push(String(ref.last_update).slice(0, 10));
    return `<span class="ref-pill ${cls}">${refLinkHtml(ref)}${meta.length ? `<span class="rmeta">${esc(meta.join(" · "))}</span>` : ""}${ref.archived ? `<span class="chip bad" style="height:18px;font-size:10.5px;padding:0 6px">${esc(T("badge_archived"))}</span>` : ""}</span>`;
  }

  function renderActionCard(item, rankIdx, v) {
    const vCls = item.verdict === "replace_with_library" ? "v-replace" : item.verdict === "adapt_implementation" ? "v-adapt" : "v-write";
    const imp = (item.impact || {}).level || "";
    const badge = item.verdict === "replace_with_library"
      ? `<span class="badge-lib">${esc(T("badge_replace"))}</span>`
      : `<span class="chip info">${esc(TM("verdict", item.verdict) || item.verdict_label)}</span>`;
    const gpl = item.has_gpl_warning ? `<span class="badge-gpl">${esc(T("badge_gpl"))}</span>` : "";
    const archived = (item.refs || []).some((r) => r.archived) ? `<span class="chip warn">${esc(T("badge_archived"))}</span>` : "";
    const refs = (item.refs || []).length ? `<div class="refs-strip">${item.refs.map(renderRefPill).join("")}</div>` : "";
    const planReady = !!(v && v.batch2_ready && v.batch2_ready.plan);
    const detailBtn = `<button class="btn" data-act="item" data-id="${esc(item.id)}">${esc(T("detail"))}</button>`;
    return `<article class="acard ${vCls} ${item.has_gpl_warning ? "has-gpl" : ""}">
      <div class="acard-head">
        <span class="rank-no">${String(rankIdx).padStart(2, "0")}</span>
        <div class="acard-title-wrap">
          <h3 class="acard-title">${esc(item.title)}</h3>
          <div class="acard-sub mono">${esc(item.id)} · ${esc(item.category_label || item.category || "")} · 影响 ${esc(TM("lvl", imp) || "未知")} / 投入 ${esc(TM("lvl", item.effort) || "未知")} / 风险 ${esc(TM("lvl", item.risk) || "未知")}</div>
        </div>
        <div class="chips">${badge}${gpl}${archived}</div>
      </div>
      <div class="tri-grid">
        <div class="tri-box q-prob"><div class="k">${esc(T("q_prob"))}</div><div class="v">${esc(item.problem || "待确认")}</div></div>
        <div class="tri-box q-gain"><div class="k">${esc(T("q_gain"))}</div><div class="v">${esc(item.expected_gain || "待确认")}</div></div>
        <div class="tri-box q-cost"><div class="k">${esc(T("q_cost"))}</div><div class="v">${esc(item.cost || "待确认")}</div></div>
      </div>
      ${refs}
      ${cmdRow(item.next_cmd || "", planReady ? T("copy") : `${T("copy")}（${T("batch2_tag")}）`, { primary: planReady, disabled: !planReady, extra: detailBtn })}
    </article>`;
  }

  function renderActionsTab(v) {
    const r = v.report;
    if (!r) {
      return `<div class="slot-empty"><h3>${esc(T(`st_${v.status}`))}</h3><p>${esc(v.status === "running" ? "正在收集画像与参考方案，完成后会自动展示结论与 Top 3 行动卡片。" : "当前尚未生成有效报告（可能仅执行了 scan 或重跑了上游阶段），请继续运行 scout / report 后刷新查看。")}</p>${renderResumeControl(v)}</div>`;
    }
    const c = r.counts || {};
    const top3 = r.top3 || [];
    const topIds = new Set(top3.map((x) => x.id));
    const adopt = r.adopt_libraries || [];
    const rest = (r.items || []).filter((x) => x.status === "verified" && x.verdict !== "no_action" && !topIds.has(x.id));
    const unverified = r.unverified || [];
    const rejected = r.rejected || [];
    const hero = `<section class="hero">
      <div class="hero-kicker">${esc(T("hero_kicker"))}</div>
      <p class="hero-text">${esc(r.summary || "")}</p>
      <div class="kpis">
        <div class="kpi"><b>${esc(c.total ?? (r.items || []).length)}</b><span>${esc(T("kpi_total"))}</span></div>
        <div class="kpi ok"><b>${esc(c.replace_with_library ?? 0)}</b><span>${esc(T("kpi_replace"))}</span></div>
        <div class="kpi info"><b>${esc(c.adapt_implementation ?? 0)}</b><span>${esc(T("kpi_adapt"))}</span></div>
        <div class="kpi warn"><b>${esc(c.unverified ?? 0)}</b><span>${esc(T("kpi_unverified"))}</span></div>
      </div>
    </section>`;

    const topHtml = `<div class="sec-title"><h2>${esc(T("top3_title"))}</h2><small>${esc(T("top3_sub"))}</small></div>` +
      (top3.length ? `<div class="action-list">${top3.map((x, idx) => renderActionCard(x, idx + 1, v)).join("")}</div>` : `<p class="muted">${esc(T("no_top3"))}</p>`);

    const adoptHtml = adopt.length ? `<div class="sec-title"><h2>${esc(T("adopt_title"))}</h2></div><div class="adopt-strip">${adopt.map((a) =>
      `<div class="adopt-row"><span class="badge-lib">${esc(a.id)}</span><b>${esc(a.title)}</b><span>→</span>${refLinkHtml(a)}${a.license ? `<span class="chip">${esc(a.license)}</span>` : ""}</div>`
    ).join("")}</div>` : "";

    const foldBlock = (title, rows, clickable) => {
      if (!rows.length) return "";
      return `<details class="fold"><summary><span>${esc(title)}</span><span class="chip">${rows.length}</span></summary><div class="fold-list">${rows.map((x) => {
        const cid = x.id || "";
        const ttl = x.title || x.name || "";
        const sub = (x.issues && x.issues.length ? x.issues.join("、") : x.reason) || "";
        if (clickable && cid) {
          return `<button class="compact-row" data-act="item" data-id="${esc(cid)}"><span class="cid">${esc(cid)}</span><span class="ctitle">${esc(ttl)}</span><span class="muted" style="font-size:12px">${esc(sub.slice(0, 48))}</span></button>`;
        }
        return `<div class="compact-row"><span class="cid">${esc(cid || "·")}</span><span class="ctitle">${esc(ttl)}</span><span class="muted" style="font-size:12px">${esc(sub)}</span></div>`;
      }).join("")}</div></details>`;
    };

    return hero + topHtml + adoptHtml +
      foldBlock(T("rest_title"), rest, true) +
      foldBlock(T("unverified_title"), unverified, true) +
      foldBlock(T("rejected_title"), rejected, true);
  }

  function renderProgressTab(v) {
    const events = v.events || [];
    if (!events.length) return `<div class="slot-empty"><h3>${esc(T("progress_title"))}</h3><p>${esc(T("progress_empty"))}</p></div>`;
    const rows = [...events].reverse().map((e) => {
      const cls = e.event === "tamper_detected" || e.event === "run_failed" || e.event === "stage_failed" || e.event === "model_failed"
        ? "bad" : e.event === "budget_exceeded" || e.event === "run_partial" ? "warn" : "";
      const extra = e.data && Object.keys(e.data).length ? ` · ${Object.entries(e.data).map(([k, val]) => `${k}=${val}`).join(" ")}` : "";
      return `<div class="ev-row ${cls}"><span class="ev-time">${esc(hms(e.ts))}</span><span class="ev-stage">${esc(e.stage || e.event)}</span><span class="ev-msg">${esc(e.message || e.event)}<span class="muted">${esc(extra)}</span></span></div>`;
    }).join("");
    return `<div class="sec-title"><h2>${esc(T("progress_title"))}</h2><small>${events.length} 条记录</small></div><div class="ev-list">${rows}</div>`;
  }

  function renderCompetitorsTab(v) {
    const r = v.report || {};
    const comps = r.competitors || [];
    const gaps = (r.items || []).filter((x) => x.category === "feature_gap");
    const compHtml = comps.length ? `<div class="grid-cards">${comps.map((c) => `<article class="slot-card">
      <header><h3>${refLinkHtml(c)}</h3>
        <div class="chips">${c.stars != null ? `<span class="chip">★ ${esc(c.stars)}</span>` : ""}${c.license ? `<span class="chip ${/gpl/i.test(String(c.license)) && !/lgpl/i.test(String(c.license)) ? "bad" : ""}">${esc(c.license)}</span>` : ""}${c.archived ? `<span class="chip warn">${esc(T("badge_archived"))}</span>` : ""}</div>
      </header>
      <p>${esc(c.description || "无简介")}</p>
      <p><b>差异：</b>${esc(c.difference || "待确认")}</p>
      <div class="muted mono" style="font-size:11.5px">${c.last_update ? `更新 ${esc(String(c.last_update).slice(0, 10))}` : ""}${c.pinned_sha ? ` · SHA ${esc(String(c.pinned_sha).slice(0, 10))}` : ""}</div>
    </article>`).join("")}</div>` : `<div class="slot-empty"><h3>${esc(T("comp_title"))}</h3><p>${esc(T("comp_empty"))}</p></div>`;
    const gapHtml = gaps.length ? `<div class="sec-title"><h2>${esc(T("gap_title"))}</h2></div><div class="action-list">${gaps.map((g, i) => renderActionCard(g, i + 1, v)).join("")}</div>` : "";
    return `<div class="sec-title"><h2>${esc(T("comp_title"))}</h2></div>` + compHtml + gapHtml;
  }

  function renderPatrolTab(v) {
    const p = v.patrol || {};
    const patrolReady = !!(v && v.batch2_ready && v.batch2_ready.patrol);
    const planReady = !!(v && v.batch2_ready && v.batch2_ready.plan);
    if (!p.available) {
      return `<div class="slot-empty"><h3>${esc(T("patrol_empty_title"))}</h3><p>${esc(T("patrol_empty_body"))}</p>${cmdRow(v.patrol_cmd, patrolReady ? T("copy") : `${T("copy")}（${T("batch2_tag")}）`, { disabled: !patrolReady })}</div>`;
    }
    const banners = [];
    if (p.is_initial_baseline) banners.push(`<div class="banner info"><div class="banner-icon">i</div><div class="banner-body"><b>首次基线</b><p>${esc(T("patrol_init"))}</p></div></div>`);
    if (p.incomplete) banners.push(`<div class="banner warn"><div class="banner-icon">!</div><div class="banner-body"><b>未查完</b><p>${esc(T("patrol_incomplete"))}</p>${cmdRow(v.patrol_cmd, patrolReady ? T("copy") : T("batch2_tag"), { disabled: !patrolReady })}</div></div>`);
    const renderGroup = (title, rows, tone) => {
      if (!rows.length) return "";
      return `<div class="sec-title"><h2>${esc(title)}</h2><small>${rows.length} 条</small></div><div class="action-list">${rows.map((c) => `<article class="slot-card">
        <header><h3>${esc(c.title)}</h3><div class="chips"><span class="chip ${tone}">${esc(c.change_type || c.decision)}</span>${c.candidate_id ? `<span class="chip mono">${esc(c.candidate_id)}</span>` : ""}</div></header>
        ${c.summary ? `<p>${esc(c.summary)}</p>` : ""}
        ${(c.problem || c.expected_gain || c.cost) ? `<div class="tri-grid">
          <div class="tri-box q-prob"><div class="k">${esc(T("q_prob"))}</div><div class="v">${esc(c.problem || "—")}</div></div>
          <div class="tri-box q-gain"><div class="k">${esc(T("q_gain"))}</div><div class="v">${esc(c.expected_gain || "—")}</div></div>
          <div class="tri-box q-cost"><div class="k">${esc(T("q_cost"))}</div><div class="v">${esc(c.cost || "—")}</div></div>
        </div>` : ""}
        ${c.ref ? `<div class="refs-strip">${renderRefPill(c.ref)}</div>` : ""}
        ${c.next_cmd ? cmdRow(c.next_cmd, planReady ? "定方案" : T("batch2_tag"), { disabled: !planReady }) : ""}
        ${c.dismiss_cmd && !c.dismissed ? cmdRow(c.dismiss_cmd, patrolReady ? "驳回变化" : T("batch2_tag"), { disabled: !patrolReady }) : ""}
      </article>`).join("")}</div>`;
    };
    const changes = p.changes || [];
    const acts = changes.filter((c) => !c.dismissed && c.decision === "act");
    const watches = changes.filter((c) => !c.dismissed && c.decision === "watch");
    const dismissed = changes.filter((c) => c.dismissed || c.decision === "ignore");
    const meta = `<div class="chips" style="margin-bottom:10px">${p.baseline_run ? `<span class="chip">基线 ${esc(p.baseline_run)}</span>` : ""}${p.last_tracked ? `<span class="chip">上次跟踪 ${esc(mdhm(p.last_tracked))}</span>` : ""}${p.last_wide_search ? `<span class="chip">上次广搜 ${esc(mdhm(p.last_wide_search))}</span>` : ""}</div>`;
    let body;
    if (changes.length) {
      body = renderGroup(T("patrol_act"), acts, "ok") + renderGroup(T("patrol_watch"), watches, "info") + renderGroup(T("patrol_dismissed"), dismissed, "");
    } else if (p.incomplete) {
      body = `<p class="muted" style="margin-top:12px">${esc(T("patrol_incomplete_empty"))}</p>`;
    } else if (p.is_initial_baseline) {
      body = `<p class="muted" style="margin-top:12px">${esc(T("patrol_init_empty"))}</p>`;
    } else {
      body = `<p class="muted" style="margin-top:12px">${esc(p.summary || T("patrol_done_empty"))}</p>`;
    }
    return banners.join("") + meta + body;
  }

  function renderPlansTab(v) {
    const plans = v.plans || [];
    const approveReady = !!(v && v.batch2_ready && v.batch2_ready.approve);
    if (!plans.length) {
      return `<div class="slot-empty"><h3>${esc(T("plan_empty_title"))}</h3><p>${esc(T("plan_empty_body"))}</p></div>`;
    }
    return `<div class="sec-title"><h2>${esc(T("plan_title"))}</h2><small>${plans.length} 份方案</small></div><div class="action-list">${plans.map((p) => {
      const stCls = p.status === "approved" ? "ok" : p.status === "stale" || p.status === "rejected" ? "bad" : "warn";
      return `<article class="slot-card">
        <header>
          <div><h3>${esc(p.id)} · ${esc(p.title)}</h3><div class="muted mono" style="font-size:11.5px">基线 ${esc(p.baseline_head || "无")}${p.content_digest ? ` · 指纹 ${esc(p.content_digest.slice(0, 12))}` : ""}</div></div>
          <div class="chips"><span class="chip ${stCls} strong">${esc(TM("plan_status", p.status))}</span>${p.md_file ? `<button class="btn" data-act="file" data-path="${esc(p.md_file)}" data-title="${esc(p.id)}">${esc(T("view_plan_md"))}</button>` : ""}</div>
        </header>
        ${p.status === "stale" ? `<div class="banner bad" style="margin-top:4px"><div class="banner-icon">!</div><div class="banner-body"><b>${esc(T("plan_stale"))}</b>${p.stale_reason ? `<p>${esc(p.stale_reason)}</p>` : ""}</div></div>` : ""}
        ${p.goal ? `<p><b>目标：</b>${esc(p.goal)}</p>` : ""}
        ${p.license_conclusion ? `<p><b>许可证结论：</b>${esc(p.license_conclusion)}</p>` : ""}
        ${p.files.length ? `<div class="chips">${p.files.map((f) => `<span class="chip mono">${esc(f)}</span>`).join("")}</div>` : ""}
        ${p.refs.length ? `<div class="refs-strip">${p.refs.map(renderRefPill).join("")}</div>` : ""}
        ${p.verify_commands.length ? `<p><b>验证门槛：</b><code>${esc(p.verify_commands.join(" ; "))}</code></p>` : ""}
        ${p.stop_conditions.length ? `<p><b>STOP 条件：</b>${esc(p.stop_conditions.join("；"))}</p>` : ""}
        ${cmdRow(p.approve_cmd, approveReady ? T("approve_cmd") : `${T("approve_cmd")}（${T("batch2_tag")}）`, { disabled: !approveReady })}
        ${cmdRow(p.reject_cmd, approveReady ? T("reject_cmd") : `${T("reject_cmd")}（${T("batch2_tag")}）`, { disabled: !approveReady })}
      </article>`;
    }).join("")}</div>`;
  }

  function renderReportTab(v) {
    const text = (v.report || {}).markdown || "";
    if (!text) return `<div class="slot-empty"><h3>${esc(T("tab_report"))}</h3><p>当前尚未生成有效报告。</p></div>`;
    return `<div class="doc"><div class="md">${md(text, verifiedUrlSet(v))}</div></div>`;
  }

  // ---------- 右栏：项目画像与风险 ----------
  function renderRail(v) {
    const p = v.profile || {};
    const git = p.git || {};
    const dirtyLabel = git.dirty === true ? T("dirty_yes") : git.dirty === false ? T("dirty_no") : T("dirty_unk");
    const langs = Object.entries(p.languages || {}).sort((a, b) => (b[1].lines || 0) - (a[1].lines || 0));
    const totalLines = langs.reduce((s, [, d]) => s + (Number(d.lines) || 0), 0) || 1;
    const langBar = langs.length ? `<div class="lang-bar">${langs.map(([, d], i) => `<i style="width:${Math.max(2, Math.round(((d.lines || 0) / totalLines) * 100))}%;background:${LANG_COLORS[i % LANG_COLORS.length]}"></i>`).join("")}</div>
      <div class="legend">${langs.slice(0, 6).map(([k, d], i) => `<span><i style="background:${LANG_COLORS[i % LANG_COLORS.length]}"></i>${esc(k)} ${esc(d.lines || 0)}</span>`).join("")}</div>` : '<span class="muted">—</span>';

    const risks = [];
    for (const item of ((v.report || {}).items || [])) {
      for (const ref of (item.refs || [])) {
        if (ref.license_level === "danger") risks.push({ bad: true, text: `${item.id} · ${ref.name}：${ref.license_risk}` });
        else if (ref.archived || ref.maintenance_level === "danger") risks.push({ bad: false, text: `${item.id} · ${ref.name}：${ref.maintenance_risk}` });
      }
    }
    const riskHtml = risks.length ? risks.slice(0, 8).map((rk) => `<div class="risk-item ${rk.bad ? "" : "warn"}">${esc(rk.text)}</div>`).join("") : `<p class="muted" style="font-size:12px">${esc(T("no_risks"))}</p>`;

    const fileEntries = [
      ["report_md", "report.md"], ["patrol_md", "patrol.md"], ["events_jsonl", "events.jsonl"],
      ["log_txt", "log.txt"], ["queries_json", "queries.json"], ["state_json", "state.json"],
    ].filter(([k]) => (v.files || {})[k]);
    const filesHtml = fileEntries.map(([k, lbl]) => `<button class="file-btn" data-act="file" data-path="${esc(v.files[k])}" data-title="${esc(lbl)}"><span class="mono">${esc(lbl)}</span><span class="muted">→</span></button>`).join("");

    return `
      <div class="panel">
        <h4>${esc(T("rail_profile"))}</h4>
        <div class="stat-card">
          <div class="stat-kv"><span>${esc(T("f_files"))}</span><b class="mono">${esc(p.files ?? "—")}</b></div>
          <div class="stat-kv"><span>${esc(T("f_lines"))}</span><b class="mono">${esc(p.lines ?? "—")}</b></div>
          <div class="stat-kv"><span>${esc(T("f_license"))}</span><b>${esc(p.license || "未知")}</b></div>
          <div class="stat-kv"><span>${esc(T("f_git"))}</span><b class="mono">${esc(git.head ? String(git.head).slice(0, 10) : "无")}</b></div>
          <div class="stat-kv"><span>${esc(T("f_dirty"))}</span><b>${esc(dirtyLabel)}</b></div>
        </div>
        ${v.target ? `<div class="path" style="margin-top:8px" title="${esc(v.target)}">${esc(v.target)}</div>` : ""}
      </div>
      <div class="panel"><h4>${esc(T("rail_lang"))}</h4>${langBar}</div>
      <div class="panel"><h4>${esc(T("rail_risks"))}<span class="n">${risks.length}</span></h4>${riskHtml}</div>
      ${filesHtml ? `<div class="panel"><h4>${esc(T("rail_files"))}</h4>${filesHtml}</div>` : ""}
    `;
  }

  function renderView() {
    const v = S.view;
    if (!v) return renderEmpty();
    const box = $("#view");
    if (S.tab === "actions") box.innerHTML = renderActionsTab(v);
    else if (S.tab === "progress") box.innerHTML = renderProgressTab(v);
    else if (S.tab === "competitors") box.innerHTML = renderCompetitorsTab(v);
    else if (S.tab === "patrol") box.innerHTML = renderPatrolTab(v);
    else if (S.tab === "plans") box.innerHTML = renderPlansTab(v);
    else if (S.tab === "report") box.innerHTML = renderReportTab(v);
    else if (S.tab === "overview") box.innerHTML = renderRail(v);
  }

  function renderEmpty() {
    $("#head").innerHTML = "";
    $("#stepper").innerHTML = "";
    $("#banner").innerHTML = "";
    $("#tabs").innerHTML = "";
    $("#rail").innerHTML = "";
    let heading = T("no_runs");
    let msg = T("no_runs_tip");
    let extra = cmdRow('optiscout "你的项目目录"', T("copy"));
    if (S.missingRequested) {
      heading = T("run_not_found");
      msg = `${T("run_not_found")}：${S.missingRequested}。${T("run_not_found_tip")}`;
      extra = "";
    } else if (S.loadError) {
      heading = T("load_fail");
      msg = `加载失败：${S.loadError}`;
      extra = "";
    }
    $("#view").innerHTML = `<div class="empty"><div class="empty-box">
      <img src="/static/icon.svg" alt="" width="48" height="48">
      <h2>${esc(heading)}</h2>
      <p>${esc(msg)}</p>
      ${extra}
    </div></div>`;
  }

  function renderAll() {
    if (!S.view) { closeDrawer(); renderEmpty(); return; }
    // N7：报告失效或原候选已不存在时，自动关闭旧详情抽屉防展示过时内容
    if (S.drawer && S.drawer.kind === "item") {
      const items = (S.view.report && S.view.report.items) || [];
      if (!S.view.report || !items.some((x) => x.id === S.drawer.itemId)) closeDrawer();
    }
    renderHead(S.view);
    renderStepper(S.view);
    renderBanner(S.view);
    renderTabs(S.view);
    $("#rail").innerHTML = renderRail(S.view);
    renderView();
  }

  // ---------- 抽屉 ----------
  function openDrawer(spec, active, meta = {}) {
    S.drawer = { spec, active: active || spec.tabs[0].id, ...meta };
    $("#scrim").hidden = false;
    $("#drawer").classList.add("open");
    $("#drawer").setAttribute("aria-hidden", "false");
    renderDrawer();
  }
  function closeDrawer() {
    if (!S.drawer) return;
    S.drawer = null; S.drawerSeq++;
    $("#scrim").hidden = true;
    $("#drawer").classList.remove("open");
    $("#drawer").setAttribute("aria-hidden", "true");
  }
  async function renderDrawer() {
    const d = S.drawer; if (!d) return;
    const { spec } = d;
    $("#drawerHead").innerHTML = `<div class="t"><b>${esc(spec.title)}</b><small>${esc(spec.sub || "")}</small></div><button class="icon-btn" data-act="close" title="${esc(T("close"))}">✕</button>`;
    $("#drawerTabs").innerHTML = spec.tabs.length > 1 ? spec.tabs.map((t) => `<button class="btn ${t.id === d.active ? "on" : ""}" data-act="dtab" data-id="${esc(t.id)}">${esc(t.label)}</button>`).join("") : "";
    const tab = spec.tabs.find((t) => t.id === d.active) || spec.tabs[0];
    const body = $("#drawerBody");
    if (tab.html !== undefined) { body.innerHTML = tab.html; return; }
    if (tab.json !== undefined) { body.innerHTML = `<pre class="doc-pre">${esc(JSON.stringify(tab.json, null, 2))}</pre>`; return; }
    if (tab.path) {
      const seq = ++S.drawerSeq;
      body.innerHTML = `<p class="muted">${esc(T("loading"))}</p>`;
      try {
        const f = await api(`/api/file?id=${enc(S.current)}&path=${enc(tab.path)}&tail=300000`);
        if (seq !== S.drawerSeq) return;
        const note = f.truncated ? `<p class="note">${esc(T("truncated"))}</p>` : "";
        body.innerHTML = note + (tab.path.endsWith(".md") ? `<div class="md">${md(f.text, verifiedUrlSet(S.view))}</div>` : `<pre class="doc-pre">${esc(f.text)}</pre>`);
      } catch (e) {
        if (seq !== S.drawerSeq) return;
        body.innerHTML = `<p class="muted">${esc(T("load_fail"))}：${esc(e.message)}</p>`;
      }
    }
  }

  function openItemDrawer(cid) {
    const item = (((S.view || {}).report || {}).items || []).find((x) => x.id === cid);
    if (!item) return;
    const planReady = !!(S.view && S.view.batch2_ready && S.view.batch2_ready.plan);
    const evHtml = item.evidence_redacted_type
      ? `<div class="risk-item">${esc(T("secret_masked", item.evidence_redacted_type))}</div>`
      : `<pre class="doc-pre">${esc(item.evidence || "无")}</pre>`;
    const overview = `<div class="kv">
      <div class="kv-item"><div class="k">${esc(T("q_prob"))}</div><div class="v">${esc(item.problem || "待确认")}</div></div>
      <div class="kv-item"><div class="k">${esc(T("q_gain"))}</div><div class="v">${esc(item.expected_gain || "待确认")}</div></div>
      <div class="kv-item"><div class="k">${esc(T("q_cost"))}</div><div class="v">${esc(item.cost || "待确认")}</div></div>
      <div class="kv-item"><div class="k">${esc(T("f_reason"))}</div><div class="v">${esc(item.reason || "")}</div></div>
      <div class="kv-item"><div class="k">${esc(T("f_loc"))}</div><div class="v mono">${esc((item.locations || []).join("、") || "待确认")}</div></div>
      <div class="kv-item"><div class="k">${esc(T("f_evidence"))}</div><div class="v">${evHtml}</div></div>
      <div class="kv-item"><div class="k">${esc(T("f_verify"))}</div><div class="v">${esc(item.verify || "manual")}</div></div>
      ${(item.issues || []).length ? `<div class="kv-item"><div class="k">${esc(T("f_issues"))}</div><div class="v">${esc(item.issues.join("、"))}</div></div>` : ""}
      ${item.next_cmd ? `<div class="kv-item"><div class="k">${esc(T("copy"))}</div><div class="v">${cmdRow(item.next_cmd, planReady ? T("copy") : T("batch2_tag"), { disabled: !planReady })}</div></div>` : ""}
    </div>`;
    const refsHtml = (item.refs || []).length ? `<div class="action-list">${item.refs.map((r) => `<article class="slot-card">
      <header><h3>${refLinkHtml(r)}</h3><span class="chip">${esc(r.kind || "")}</span></header>
      <p>${esc(r.why_relevant || "")}</p>
      <p><b>许可证：</b>${esc(r.license || "未知")} · ${esc(r.license_risk || "")}</p>
      <p><b>维护：</b>${esc(r.maintenance_risk || "")}</p>
      <div class="muted mono" style="font-size:11.5px">★ ${esc(r.stars ?? "未知")} · 更新 ${esc(r.last_update || "未知")} · 版本 ${esc(r.version || "未知")} · SHA ${esc(r.pinned_sha || "未固定")}</div>
    </article>`).join("")}</div>` : '<p class="muted">无外部参考</p>';
    openDrawer({
      title: `${item.id} · ${item.title}`,
      sub: `${item.category_label || ""} · ${item.verdict_label || ""}`,
      tabs: [
        { id: "overview", label: T("d_overview"), html: overview },
        { id: "refs", label: `${T("d_refs")} (${(item.refs || []).length})`, html: refsHtml },
        { id: "raw", label: T("d_raw"), json: item },
      ],
    }, "overview", { kind: "item", itemId: cid });
  }

  // ---------- 状态与轮询 ----------
  function setConn(ok, relabel) {
    if (!relabel) S.fails = ok ? 0 : S.fails + 1;
    S.conn = ok;
    const el = $("#conn");
    el.classList.toggle("lost", !ok);
    el.querySelector("span").textContent = ok ? T("conn_ok") : S.fails >= 3 ? T("server_gone") : T("conn_lost");
  }
  function setHash() {
    const id = S.current || S.missingRequested;
    let h = id ? `#run=${enc(id)}` : "#";
    if (S.current && S.tab !== "actions") h += `&tab=${enc(S.tab)}`;
    history.replaceState(null, "", h);
  }
  function selectRun(id, tab) {
    S.requestedRun = "";
    S.missingRequested = "";
    if (S.current !== id) {
      closeDrawer();
      Object.assign(S, { current: id, view: null, stamp: "", sig: "", tab: tab || "actions", loadError: "" });
    }
    setHash();
    renderSidebar();
    pollRun("switch");
  }

  let runsBusy = false;
  async function pollRuns() {
    if (runsBusy) return;
    runsBusy = true;
    try {
      const d = await api("/api/runs");
      S.runs = d.runs || [];
      S.projects = d.projects || [];
      setConn(true);
      if (S.requestedRun) {
        if (S.runs.some((r) => r.id === S.requestedRun)) {
          const hit = S.requestedRun;
          S.requestedRun = "";
          S.missingRequested = "";
          selectRun(hit, S.tab);
          return;
        }
        // 指定了 #run= 但当前记录目录中不存在：明确提示，绝不静默切换到其他项目
        S.missingRequested = S.requestedRun;
        S.current = ""; S.view = null; S.stamp = ""; S.sig = "";
        renderSidebar(); renderEmpty();
        return;
      }
      if (!S.current || !S.runs.some((r) => r.id === S.current)) {
        const pick = S.runs.find((r) => r.status === "running") || S.runs[0];
        if (pick) { selectRun(pick.id); return; }
        S.current = ""; S.view = null; S.stamp = ""; S.sig = ""; setHash(); renderEmpty();
      }
      renderSidebar();
    } catch (e) { if (!e.http) setConn(false); } finally { runsBusy = false; }
  }

  async function pollRun(mode) {
    if (!S.current || (S.polling && mode !== "switch")) return;
    const my = ++S.reqId; const id = S.current;
    const stale = () => my !== S.reqId || id !== S.current;
    S.polling = true;
    try {
      const d = await api(`/api/run?id=${enc(id)}&stamp=${mode ? "" : enc(S.stamp)}`);
      setConn(true);
      if (stale() || d.unchanged) return;
      const sig = JSON.stringify(d);
      if (sig === S.sig) { S.stamp = d.stamp; return; }
      S.view = d; S.stamp = d.stamp; S.sig = sig; S.loadError = "";
      renderAll();
    } catch (e) {
      if (stale()) return;
      if (e.http) { S.loadError = e.message; if (!S.view) renderEmpty(); } else setConn(false);
    } finally { if (my === S.reqId) S.polling = false; }
  }

  function applyTheme() {
    document.documentElement.dataset.theme = theme;
    $$("[data-theme-btn]").forEach((el) => {
      el.innerHTML = theme === "dark" ? ICON.sun : ICON.moon;
      el.title = theme === "dark" ? T("theme_light") : T("theme_dark");
    });
  }
  function applyI18n() {
    document.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
    $$("[data-i18n]").forEach((el) => { el.textContent = T(el.dataset.i18n); });
    $$("[data-i18n-ph]").forEach((el) => { el.placeholder = T(el.dataset.i18nPh); });
    $$("[data-lang-btn]").forEach((el) => { el.textContent = lang === "zh" ? "EN" : "中"; });
    setConn(S.conn, true);
  }

  document.addEventListener("click", (e) => {
    const a = e.target.closest("[data-act]"); if (!a || a.disabled) return;
    const act = a.dataset.act;
    if (act === "select") selectRun(a.dataset.id);
    else if (act === "proj") { S.projFilter = a.dataset.key || ""; renderSidebar(); }
    else if (act === "tab") { if (!S.view) return; S.tab = a.dataset.tab; setHash(); renderTabs(S.view); renderView(); }
    else if (act === "item") openItemDrawer(a.dataset.id);
    else if (act === "file") openDrawer({ title: a.dataset.title || a.dataset.path, sub: a.dataset.path, tabs: [{ id: "file", label: T("d_file"), path: a.dataset.path }] }, "file");
    else if (act === "dtab") { if (S.drawer) { S.drawer.active = a.dataset.id; renderDrawer(); } }
    else if (act === "close") closeDrawer();
    else if (act === "copy") {
      const txt = a.dataset.copy || "";
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(txt).then(() => toast(T("copied")), () => toast(txt));
      } else toast(txt);
    } else if (act === "theme") {
      theme = theme === "dark" ? "light" : "dark";
      localStorage.setItem("os.theme", theme);
      applyTheme();
    } else if (act === "lang") {
      lang = lang === "zh" ? "en" : "zh";
      localStorage.setItem("os.lang", lang);
      applyI18n(); applyTheme(); renderSidebar(); renderAll();
    }
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && S.drawer) closeDrawer(); });
  $("#q").addEventListener("input", (e) => { S.filter = e.target.value; renderSidebar(); });
  $("#runSel").addEventListener("change", (e) => { if (e.target.value) selectRun(e.target.value); });
  window.addEventListener("hashchange", () => {
    const h = parseHash();
    if (h.run && h.run !== S.current) {
      S.requestedRun = h.run;
      S.tab = h.tab || "actions";
      pollRuns();
      return;
    }
    const tab = h.tab || "actions";
    if (tab !== S.tab && S.view) { S.tab = tab; renderTabs(S.view); renderView(); }
  });

  applyTheme(); applyI18n(); renderEmpty();
  pollRuns();
  if (S.current && !S.requestedRun) pollRun("switch");
  setInterval(pollRuns, 5000);
  setInterval(() => pollRun(false), 2000);
  setInterval(() => pollRun("refresh"), 30000);
})();
