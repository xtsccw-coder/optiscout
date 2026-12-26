"use strict";
/* optiscout 面板：本地只读前端。外部文本一律先转义再渲染，外链只放行已核实白名单。
   桌面窗口里的操作在 desktop.js，只有拿到会话令牌时才启用。 */
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const enc = encodeURIComponent;
  const MAX_MD_CHARS = 300000;
  const setHTML = (sel, html) => { const el = $(sel); if (el) el.innerHTML = html; return el; };
  const attrEsc = (s) => String(s ?? "").replace(/["\\]/g, "\\$&");

  const I18N = {
    zh: {
      runs_short: "记录", field_label: "代码热场", prev_item: "上一条", next_item: "下一条",
      app_name: "optiscout", search: "搜索项目或记录", all_projects: "全部项目", runs_label: "运行记录",
      no_runs: "还没有运行记录", no_runs_tip: "把项目文件夹拖到 optiscout-drop.cmd 上，或在终端运行：", no_runs_cmd: 'optiscout "项目目录"',
      no_match: "没有匹配的记录",
      run_not_found: "找不到这条运行记录",
      run_not_found_tip: (id) => `记录目录里没有 ${id}。请确认面板启动时指定的目录，或点左上角「记录」选择其他记录。`,
      load_fail_title: "无法加载这条记录", load_fail: "加载失败",
      pick_run: "选择运行记录", conn_ok: "已连接", conn_lost: "连接中断，正在重试", server_gone: "面板服务已停止，请重新打开",
      tab_actions: "建议", tab_plans: "方案", tab_patrol: "巡逻", tab_competitors: "同类项目", tab_progress: "运行日志", tab_report: "完整报告", tab_overview: "概况",
      tab_pending: (n) => `${n} 份待处理`,
      st_running: "运行中", st_done: "已完成", st_partial: "未完成", st_failed: "失败", st_cancelled: "已停止", st_idle: "未开始",
      step_scan: "扫描项目", step_scout: "检索参考", step_report: "生成报告", step_patrol: "巡逻比对",
      kind_run: "检查", kind_patrol: "巡逻",
      flag_sim: "演示数据", flag_dry: "预演", flag_tamper: "目标目录被改动",
      sim_title: "演示数据", sim_body: "此处使用模拟数据，仅供体验。",
      tamper_title: "检查期间目标目录被改动", tamper_body: "只读检查过程中项目文件发生了变化，本次结果已作废。现场已保留，没有自动回滚。",
      tamper_files: (f) => `涉及文件：${f}`,
      partial_title: "运行未完成", partial_tip: "达到预算上限或被中断，部分检查还没有做，结果待核实。可以从断点继续：",
      failed_title: "运行失败", failed_tip: "已完成阶段的记录都已保留，可以从断点继续：",
      cancelled_title: "检查已停止", cancelled_tip: "这次检查没有做完，不能当作最终结果。",
      pending_plans: (n) => `${n} 份方案待审批`, pending_plans_tip: "在终端执行批准命令后，方案才会获批。",
      broken_plans: (n) => `${n} 份方案已失效`, broken_plans_tip: "这些方案目前不能批准，原因写在各自的方案里。代码有变化时需要重新定方案。",
      accept_count: (n) => `${n} 份改进待验收`, go_accept: "去验收", view_plans: "查看方案",
      stat_total: "条候选", stat_replace: "条可用现成库", stat_adapt: "条可借鉴", stat_unverified: "条待核实",
      top_title: "优先建议", no_top: "这次没有已核实、值得马上处理的建议。",
      rest_title: "其余建议", unverified_title: "待核实", rejected_title: "暂不处理",
      unverified_sub: "证据不足，需要人工确认", rejected_sub: "已评估，暂缓处理",
      q_prob: "问题", q_gain: "预期收益", q_cost: "代价", q_alt: "替代方案", tbd: "待确认",
      impact: "影响", effort: "投入", risk: "风险", lvl_unknown: "未知",
      lvl: { high: "高", med: "中", low: "低" },
      verdict: { replace_with_library: "可用现成库替代", adapt_implementation: "借鉴实现", write_ourselves: "自行实现", no_action: "暂不处理" },
      gpl_warn: "参考项目使用 GPL/AGPL 许可，只能借鉴思路，不能复制代码。",
      archived_warn: "参考仓库已归档，之后可能没有维护。", archived: "已归档",
      more_locs: (n) => `等 ${n} 处`,
      copy: "复制命令", copy_text: "复制", copied_btn: "已复制", copied: "已复制到剪贴板",
      copy_fail: "无法写入剪贴板，已选中文本，请按 Ctrl+C 复制。",
      copy_plan: "复制方案命令", copy_resume: "复制续跑命令", copy_patrol: "复制巡逻命令", copy_dismiss: "复制驳回命令",
      resume_hint: "复制后在终端运行。",
      detail: "查看依据", unverified_link: "链接未核实",
      stars: (n) => `★ ${n}`, updated: (d) => `更新于 ${d}`,
      running_actions: "正在收集项目信息和参考方案，完成后会显示建议。",
      no_report: "还没有报告。复制下方命令并在终端运行，继续检查。",
      report_empty: "还没有生成报告。",
      progress_title: "运行日志", progress_count: (n) => `${n} 条事件`,
      progress_empty: "还没有运行日志。",
      comp_title: "同类项目", comp_empty: "这次没有找到已核实的同类项目。", gap_title: "功能差距", comp_diff: "差异", no_desc: "没有简介",
      patrol_none_title: "还没有巡逻记录",
      patrol_none_body: "巡逻会跟踪已收录参考的新版本、归档、许可证变化，以及项目自身的改动。没有实质变化时不调用模型。",
      patrol_waiting: (n) => `${n} 条建议尚未提醒，下次巡逻会优先处理。`,
      patrol_running_title: "巡逻进行中", patrol_running_body: "正在比对项目快照和已跟踪的参考，完成后会自动刷新。",
      patrol_dry_title: "预演巡逻", patrol_dry_body: "这次只是预演，没有更新对照基线，也没有发出提醒。",
      patrol_corrupt_title: "巡逻记录损坏", patrol_corrupt_body: "patrol.json 缺失或格式异常，无法读取这次巡逻的结果。请检查运行目录，或重新巡逻。",
      patrol_init_title: "已记录当前版本", patrol_init: "下次巡逻会列出变化。",
      patrol_incomplete_title: "巡逻未查完", patrol_incomplete: "只完成了部分检查，对照基线没有更新，结果待核实。",
      patrol_incomplete_empty: "巡逻没有查完，结果待核实。用续跑命令完成剩余检查。",
      patrol_found: (n) => `发现 ${n} 项变化`, patrol_quiet_title: "没有需要处理的变化",
      patrol_done_empty: "巡逻已完成，没有发现需要提醒的变化。",
      patrol_not_patrol: "这条记录是一次完整检查。可以基于它开始巡逻：",
      patrol_act: "需要处理", patrol_watch: "继续关注", patrol_dismissed: "已驳回或忽略",
      patrol_delta_title: "项目变化", patrol_head_changed: "Git HEAD 已更新", patrol_deps_changed: "依赖或配置文件有变化",
      pc_added: "新增", pc_modified: "修改", pc_deleted: "删除", pc_files: "查看文件列表",
      patrol_readme_note: "README 的功能说明有变化，仅供复核，不单独提醒。",
      patrol_actions_note: "这是一次巡逻，变化和后续命令都在“巡逻”页。", patrol_go_tab: "查看巡逻结果",
      patrol_baseline: "对照基线", patrol_tracked: "上次跟踪", patrol_wide: "上次广泛检索", patrol_budget: "模型调用",
      view_patrol_md: "查看巡逻报告", dismissed: "已驳回", dismiss_reason: "驳回理由", cand_ref: (id) => `对应建议 ${id}`,
      change_types: { new_version: "新版本", new_release: "新版本", stdlib_feature: "标准库新特性", archived: "仓库归档", license_changed: "许可证变化", stale_maintenance: "长期未维护", new_reference: "新发现的参考", evidence_changed: "本地证据变化", new_candidate: "新增候选", dependency_changed: "依赖变化" },
      dependency_delta: (d) => {
        const p = [];
        if (d.updated) p.push(`变更 ${d.updated}`);
        if (d.added) p.push(`新增 ${d.added}`);
        if (d.removed) p.push(`移除 ${d.removed}`);
        if (d.uncompared_locks) p.push(`${d.uncompared_locks} 个锁文件无法核对`);
        if (d.uncompared_manifests) p.push(`${d.uncompared_manifests} 个清单无法核对`);
        return p.length ? `依赖记录：${p.join("，")}` : "文件有改动，但没有识别出具体的版本变化";
      },
      dependency_more: (n) => `另有 ${n} 项未列出，请对照原始清单。`,
      dependency_lock: "锁定版本", dependency_go_sum: "Go 校验记录",
      dep_file: "文件", dep_before: "之前", dep_after: "之后",
      go_sum_added: "新增校验记录", go_sum_removed: "移除校验记录", go_sum_note: "Go 校验记录可能包含旧版本，请结合 go.mod 确认实际依赖。",
      plan_title: "方案", plan_readonly_note: "面板只读。复制命令到终端执行后，这里的状态会自动更新。",
      plan_empty_title: "还没有方案", plan_empty_body: "在“建议”或“巡逻”页复制方案命令，在终端运行后，方案会出现在这里。",
      plan_stale: "任务书已修改，请重新审查后再批准。", plan_stale_unapprovable: "方案已失效，目前不能批准。请修复问题或重新定方案。",
      plan_rejected_note: "方案已驳回",
      plan_flow: { pending: "待审批", approved: "已批准", improving: "改进中", accept: "待验收", adopted: "已采纳" },
      plan_stage: { pending: "待审批", approved: "已批准，待改进", running: "改进中", partial: "已暂停，可继续", done: "待验收", adopted: "已采纳", adopted_dirty: "已采纳，待清理", rejected: "已驳回", stale: "已失效", failed: "改进失败", discarded: "已放弃" },
      next_approve_title: "批准前请核对改动范围", next_approve: "批准后，下面列出的检查命令可以在独立工作树中运行。",
      approve_manual: "此方案需要人工验收。请先核对验收要求，再到终端执行批准命令。",
      approve_cmd: "复制批准命令", reapprove_cmd: "复制重新批准命令", reject_cmd: "复制驳回命令", reject_label: "不打算做这份方案？",
      next_improve_title: "可以开始改进", plan_improve_btn: "复制改进命令", plan_improve_hint: "改进在独立工作树中进行，当前分支不受影响。",
      plan_improve_no_git: "目标目录还没有 Git 提交。先 git init 并提交一次，再重新定方案。",
      plan_improve_blocked: "暂时不能开始改进，请先处理上面的提示。",
      next_blocked_title: "不能继续", next_running_title: "正在改进",
      plan_improving_hint: "正在独立工作树中修改代码并运行检查，完成后会自动刷新。",
      next_partial_title: "已暂停，可以继续", plan_resume_btn: "复制续跑命令",
      next_done_title: "改进完成，等待验收", plan_adopt_btn: "复制合并命令", plan_adopt_hint: "只做快进合并，不会推送。合并前当前工作区需要是干净的。",
      discard_label: "放弃这次改动并清理工作树", plan_discard_btn: "复制放弃命令",
      clean_label: "清理临时工作树，已合并的代码不受影响", plan_clean_btn: "复制清理命令",
      plan_merged_to: (b) => (b ? `已合并到 ${b}` : "已合并"),
      plan_cleaned_note: (b) => (b ? `临时工作树和分支已清理，代码保留在 ${b}。` : "临时工作树和分支已清理，已合并的代码不受影响。"),
      plan_uncleaned_note: "临时工作树还在，确认无误后可以清理。",
      plan_discarded_note: "已放弃这次改动并清理工作树，审查证据仍可查看。",
      next_failed_title: "改进失败", plan_failed_label: "改进失败", failed_log: "查看失败日志",
      plan_goal_label: "目标", plan_scope_title: "改动范围", plan_scope_whole_dir: "整个目录", plan_allow_delete: "允许删除", plan_files_label: "计划文件",
      plan_checks_title: (n) => `检查命令（${n} 条）`, plan_checks_none: "没有自动检查，只能人工验收",
      plan_check_kind: { metric: "指标", guard: "防护", verify: "验证", compare: "对照" },
      plan_metric_max: "越大越好", plan_metric_min: "越小越好",
      plan_metric_delta: (d) => (Number(d) > 0 ? `改善门槛 ≥ ${d}` : "改善门槛 > 0"),
      plan_timeit_delta: "至少快 5%，且超过计时波动",
      plan_view_cmd: "查看命令", plan_view_inputs: "查看输入",
      plan_expand_all_cmds: "展开全部命令", plan_collapse_all_cmds: "收起全部命令",
      plan_more_details: "方案内容：范围、检查和说明",
      plan_license_label: "许可证", plan_stop_label: "停止条件", plan_manual: "人工验收", plan_prohibitions: "禁止事项", plan_refs: "参考",
      plan_source_patrol: (id) => `来自巡逻 ${id}`, plan_source_cand: (id) => `来自建议 ${id}`,
      plan_baseline: "基线", plan_no_baseline: "无 Git 基线", plan_digest: "指纹", view_plan_md: "查看任务书",
      plan_compare_caution: "批准后会在独立工作树中额外调用被测函数。请确认它不会写文件、访问网络或依赖全局状态。",
      compare_seed: "用于生成对照的原始输入", compare_digest: "对照输入指纹 ",
      imp_title: "改进结果", imp_changes: "改动文件", imp_lines: (n) => `共 ${n} 行改动`,
      imp_file_kind: { A: "新增", M: "修改", D: "删除" },
      imp_rounds_title: "各轮结果", imp_col_round: "轮次", imp_col_attempt: "尝试", imp_col_metric: "指标", imp_col_decision: "结果", imp_col_reason: "原因",
      imp_round_base: "基线", imp_round_n: (n) => `第 ${n} 轮`,
      imp_kept: "保留", imp_reverted: "回退", imp_pivot_tag: "换思路", imp_pivot_next: "下一轮换思路", imp_fork_tag: "换思路（旧版）",
      imp_early_stop: "提前结束：",
      imp_verify_title: "自动验证", imp_verify_pass: "通过", imp_verify_fail: "失败", imp_verify_manual: "没有自动验证，需要人工验收", imp_verify_pending: "待验证",
      imp_review_title: "交叉审查", imp_review_verdict: { pass: "通过", rework: "需返工", reject: "否决", pending: "待审查" },
      imp_review_none: "没有提出问题", imp_review_skipped: "未送审",
      imp_sev: { high: "高", medium: "中", low: "低" },
      imp_manual_title: "人工验收", imp_open_evidence: "查看证据", imp_evidence_title: "改进证据",
      imp_tech_details: "技术细节", imp_raw_data: "原始数据",
      imp_worktree: "工作树", imp_worktree_cleaned: "已清理", imp_branch: "改进分支", imp_adopted_branch: "合入分支", imp_commit: "最终提交", imp_calls: "模型调用",
      imp_calls_stat: (c, s) => `${c} 次，耗时 ${s} 秒`,
      imp_tamper_title: "检测到范围外的改动",
      imp_timing_checked: "已核对计时样例，仍需人工验收", imp_reverted_nothing: "改动未保留，无需验收",
      resume_budget: "本轮调用预算已用完，续跑命令已调高上限。",
      ov_project: "项目", ov_scale: "规模与输入", ov_lang: "语言", ov_risks: "许可证与维护风险", ov_files: "原始记录",
      f_path: "目录", f_files: "文本文件", f_lines: "代码行数", f_excerpts: "含正文摘录", f_paths_only: "仅列路径", f_calls: "模型调用", f_chars: "输入字符",
      f_license: "许可证", f_git: "Git HEAD", f_dirty: "工作区",
      dirty_yes: "有未提交改动", dirty_no: "干净", dirty_unk: "未知", git_none: "无", unknown: "未知", unpinned: "未固定",
      no_risks: "没有发现使用 GPL/AGPL 许可或已归档的参考。", risk_gpl: "GPL/AGPL 许可", risk_maint: "已归档或长期未维护", ref_default: "参考",
      d_overview: "详情", d_raw: "原始数据", d_file: "文件",
      d_reason: "判断依据", d_loc: "代码位置", d_evidence: "本地证据", d_judge: "问题、收益和代价", d_verify: "验证方法", d_issues: "核实中发现的问题", d_refs: "参考来源", d_plan: "生成方案", d_no_refs: "没有外部参考。",
      ref_kind: { library: "第三方库", stdlib: "标准库", repo: "仓库", article: "文章", docs: "文档" },
      ref_license: "许可证", ref_maint: "维护", ref_version: "版本", ref_updated: "更新", ref_stars: "星标", ref_sha: "固定提交",
      loading: "正在加载…", truncated: "文件较长，只显示部分内容。", close: "关闭", evidence_none: "无",
      theme_to_light: "切换到浅色主题", theme_to_dark: "切换到深色主题", lang_to_en: "Switch to English", lang_to_zh: "切换到中文",
      toggle_sidebar: "展开运行记录列表",
      secret_masked: (t) => `疑似密钥（${t}），只保留位置，不显示原文。`,
    },
    en: {
      runs_short: "Runs", field_label: "Code heat field", prev_item: "Previous", next_item: "Next",
      app_name: "optiscout", search: "Search projects or runs", all_projects: "All projects", runs_label: "Runs",
      no_runs: "No runs yet", no_runs_tip: "Drop a project folder onto optiscout-drop.cmd, or run this in a terminal:", no_runs_cmd: 'optiscout "path/to/project"',
      no_match: "No matching runs",
      run_not_found: "Run not found",
      run_not_found_tip: (id) => `${id} is not in the records folder. Check the folder the panel was started with, or pick another run from the list.`,
      load_fail_title: "Couldn't load this run", load_fail: "Failed to load",
      pick_run: "Select a run", conn_ok: "Connected", conn_lost: "Connection lost, retrying", server_gone: "Panel server stopped. Reopen the panel.",
      tab_actions: "Suggestions", tab_plans: "Plans", tab_patrol: "Patrol", tab_competitors: "Similar projects", tab_progress: "Log", tab_report: "Full report", tab_overview: "Overview",
      tab_pending: (n) => `${n} need attention`,
      st_running: "Running", st_done: "Completed", st_partial: "Incomplete", st_failed: "Failed", st_cancelled: "Stopped", st_idle: "Not started",
      step_scan: "Scan", step_scout: "Research", step_report: "Report", step_patrol: "Compare",
      kind_run: "Review", kind_patrol: "Patrol",
      flag_sim: "Demo data", flag_dry: "Dry run", flag_tamper: "Target changed",
      sim_title: "Demo data", sim_body: "This run used mock backends or offline fixtures. Don't treat its findings as real research.",
      tamper_title: "The target folder changed during the review", tamper_body: "Project files changed while the read-only review was running, so the results were discarded. Nothing was rolled back.",
      tamper_files: (f) => `Files: ${f}`,
      partial_title: "Run incomplete", partial_tip: "The run hit its budget or was interrupted. Some checks didn't run, so results are unconfirmed. Resume from the checkpoint:",
      failed_title: "Run failed", failed_tip: "Completed stages are kept. Resume from the checkpoint:",
      cancelled_title: "Check stopped", cancelled_tip: "This check didn't finish, so don't treat it as a final result.",
      pending_plans: (n) => `${n} plan${n > 1 ? "s" : ""} awaiting approval`, pending_plans_tip: "A plan is approved only after you run the approve command in a terminal.",
      broken_plans: (n) => `${n} plan${n > 1 ? "s" : ""} no longer valid`, broken_plans_tip: "These plans can't be approved. Each plan explains why. If the code changed, create a new plan.",
      accept_count: (n) => `${n} improvement${n > 1 ? "s" : ""} ready for review`, go_accept: "Review", view_plans: "View plans",
      stat_total: "candidates", stat_replace: "can use a library", stat_adapt: "worth adapting", stat_unverified: "unconfirmed",
      top_title: "Top suggestions", no_top: "No confirmed suggestions worth acting on right now.",
      rest_title: "Other suggestions", unverified_title: "Unconfirmed", rejected_title: "Not now",
      unverified_sub: "Not enough evidence yet; needs a manual check", rejected_sub: "Reviewed; not worth doing now",
      q_prob: "Problem", q_gain: "Expected gain", q_cost: "Cost", q_alt: "Alternative", tbd: "To be confirmed",
      impact: "Impact", effort: "Effort", risk: "Risk", lvl_unknown: "unknown",
      lvl: { high: "high", med: "medium", low: "low" },
      category: { performance: "Performance", correctness: "Correctness", reinvented_wheel: "Reuse",
        architecture: "Architecture", security: "Security", tests: "Tests", dx: "Developer experience",
        docs: "Documentation", feature_gap: "Feature gap" },
      verdict: { replace_with_library: "Use an existing library", adapt_implementation: "Adapt an implementation", write_ourselves: "Implement in-house", no_action: "No action" },
      gpl_warn: "The reference is GPL/AGPL licensed. Borrow the idea only; don't copy code.",
      archived_warn: "The reference repository is archived and may no longer be maintained.", archived: "archived",
      more_locs: (n) => `+${n} more`,
      copy: "Copy command", copy_text: "Copy", copied_btn: "Copied", copied: "Copied to clipboard",
      copy_fail: "Couldn't access the clipboard. The text is selected; press Ctrl+C.",
      copy_plan: "Copy plan command", copy_resume: "Copy resume command", copy_patrol: "Copy patrol command", copy_dismiss: "Copy dismiss command",
      resume_hint: "Run it in a terminal.",
      detail: "Evidence", unverified_link: "unverified link",
      stars: (n) => `★ ${n}`, updated: (d) => `updated ${d}`,
      running_actions: "Collecting project details and references. Suggestions will appear when the run finishes.",
      no_report: "This run hasn't produced a report yet. It may have stopped after scanning, or an earlier stage was re-run. This page updates when the run continues.",
      report_empty: "No report yet.",
      progress_title: "Log", progress_count: (n) => `${n} event${n === 1 ? "" : "s"}`,
      progress_empty: "No events were recorded. Older runs and runs that haven't started have no events.jsonl.",
      comp_title: "Similar projects", comp_empty: "No confirmed similar projects were found.", gap_title: "Feature gaps", comp_diff: "Difference", no_desc: "No description",
      patrol_none_title: "No patrol yet",
      patrol_none_body: "Patrol watches tracked references for new releases, archiving and license changes, and checks the project for changes. It makes no model calls when nothing material changed.",
      patrol_waiting: (n) => `${n} suggestion${n > 1 ? "s" : ""} not yet reported. The next patrol will handle ${n > 1 ? "them" : "it"} first.`,
      patrol_running_title: "Patrol running", patrol_running_body: "Comparing the project snapshot with tracked references. Results appear when it finishes.",
      patrol_dry_title: "Dry-run patrol", patrol_dry_body: "This was a dry run. The baseline wasn't updated and no alerts were sent.",
      patrol_corrupt_title: "Patrol record is damaged", patrol_corrupt_body: "patrol.json is missing or malformed, so this patrol's results can't be read. Check the run folder or patrol again.",
      patrol_init_title: "Current versions recorded", patrol_init: "The next patrol will show what changed.",
      patrol_incomplete_title: "Patrol incomplete", patrol_incomplete: "Only some checks finished. The baseline wasn't updated and results are unconfirmed.",
      patrol_incomplete_empty: "The patrol didn't finish, so results are unconfirmed. Use the resume command to finish the remaining checks.",
      patrol_found: (n) => `${n} change${n > 1 ? "s" : ""} found`, patrol_quiet_title: "Nothing needs attention",
      patrol_done_empty: "The patrol finished and found nothing worth reporting.",
      patrol_not_patrol: "This run is a full review. You can start a patrol from it:",
      patrol_act: "Needs action", patrol_watch: "Keep watching", patrol_dismissed: "Dismissed or ignored",
      patrol_delta_title: "Project changes", patrol_head_changed: "Git HEAD moved", patrol_deps_changed: "Dependency or config files changed",
      pc_added: "Added", pc_modified: "Modified", pc_deleted: "Deleted", pc_files: "Show files",
      patrol_readme_note: "The README feature list changed. Shown for review only; no separate alert.",
      patrol_actions_note: "This is a patrol run. Changes and follow-up commands are on the Patrol tab.", patrol_go_tab: "Open Patrol",
      patrol_baseline: "Baseline", patrol_tracked: "Last tracked", patrol_wide: "Last broad search", patrol_budget: "Model calls",
      view_patrol_md: "View patrol report", dismissed: "Dismissed", dismiss_reason: "Reason", cand_ref: (id) => `Related to ${id}`,
      change_types: { new_version: "New version", new_release: "New release", stdlib_feature: "Standard library feature", archived: "Archived", license_changed: "License changed", stale_maintenance: "Unmaintained", new_reference: "New reference", evidence_changed: "Local evidence changed", new_candidate: "New candidate", dependency_changed: "Dependencies changed" },
      dependency_delta: (d) => {
        const p = [];
        if (d.updated) p.push(`${d.updated} updated`);
        if (d.added) p.push(`${d.added} added`);
        if (d.removed) p.push(`${d.removed} removed`);
        if (d.uncompared_locks) p.push(`${d.uncompared_locks} lockfile${d.uncompared_locks > 1 ? "s" : ""} not compared`);
        if (d.uncompared_manifests) p.push(`${d.uncompared_manifests} manifest${d.uncompared_manifests > 1 ? "s" : ""} not compared`);
        return p.length ? `Dependency records: ${p.join(", ")}` : "Files changed, but no specific version change was identified";
      },
      dependency_more: (n) => `${n} more not shown. See the original manifests.`,
      dependency_lock: "Locked version", dependency_go_sum: "Go checksum entry",
      dep_file: "File", dep_before: "Before", dep_after: "After",
      go_sum_added: "Checksum entry added", go_sum_removed: "Checksum entry removed", go_sum_note: "Go checksums can include older versions. Check go.mod for the declared dependencies.",
      plan_title: "Plans", plan_readonly_note: "This panel is read-only. Run the copied commands in a terminal and the status here updates on its own.",
      plan_empty_title: "No plans yet", plan_empty_body: "Copy a plan command from Suggestions or Patrol and run it in a terminal. The plan will show up here.",
      plan_stale: "The plan file changed. Review it again before approving.", plan_stale_unapprovable: "This plan is no longer valid and can't be approved. Fix the problem or create a new plan.",
      plan_rejected_note: "Plan rejected",
      plan_flow: { pending: "Pending", approved: "Approved", improving: "Improving", accept: "Review", adopted: "Adopted" },
      plan_stage: { pending: "Awaiting approval", approved: "Approved", running: "Improving", partial: "Paused", done: "Ready for review", adopted: "Adopted", adopted_dirty: "Adopted, cleanup pending", rejected: "Rejected", stale: "No longer valid", failed: "Failed", discarded: "Discarded" },
      next_approve_title: "Check the scope before approving", next_approve: "Approval allows the checks below to run in an isolated worktree.",
      approve_manual: "This plan requires manual verification. Review the acceptance criteria before running the approval command in a terminal.",
      approve_cmd: "Copy approve command", reapprove_cmd: "Copy re-approve command", reject_cmd: "Copy reject command", reject_label: "Not going ahead with this plan?",
      next_improve_title: "Ready to improve", plan_improve_btn: "Copy improve command", plan_improve_hint: "Changes are made in an isolated worktree. Your current branch isn't touched.",
      plan_improve_no_git: "The target folder has no Git commit yet. Run git init, commit once, then create the plan again.",
      plan_improve_blocked: "Improvement can't start yet. Resolve the notice above first.",
      next_blocked_title: "Can't continue", next_running_title: "Improving",
      plan_improving_hint: "Editing code and running checks in an isolated worktree. This page updates when it's done.",
      next_partial_title: "Paused, can resume", plan_resume_btn: "Copy resume command",
      next_done_title: "Done, ready for review", plan_adopt_btn: "Copy merge command", plan_adopt_hint: "Fast-forward merge only, nothing is pushed. Your working tree must be clean first.",
      discard_label: "Discard these changes and remove the worktree", plan_discard_btn: "Copy discard command",
      clean_label: "Remove the temporary worktree. Merged code is kept.", plan_clean_btn: "Copy cleanup command",
      plan_merged_to: (b) => (b ? `Merged into ${b}` : "Merged"),
      plan_cleaned_note: (b) => (b ? `The temporary worktree and branch were removed. The code stays on ${b}.` : "The temporary worktree and branch were removed. Merged code is kept."),
      plan_uncleaned_note: "The temporary worktree is still there. Remove it once you're satisfied.",
      plan_discarded_note: "These changes were discarded and the worktree removed. Review evidence is still available.",
      next_failed_title: "Improvement failed", plan_failed_label: "Improvement failed", failed_log: "View failure log",
      plan_goal_label: "Goal", plan_scope_title: "Scope", plan_scope_whole_dir: "entire folder", plan_allow_delete: "May delete", plan_files_label: "Planned files",
      plan_checks_title: (n) => `Checks (${n})`, plan_checks_none: "No automatic checks; manual review only",
      plan_check_kind: { metric: "Metric", guard: "Guard", verify: "Verify", compare: "Compare" },
      plan_metric_max: "Higher is better", plan_metric_min: "Lower is better",
      plan_metric_delta: (d) => (Number(d) > 0 ? `Min gain ≥ ${d}` : "Min gain > 0"),
      plan_timeit_delta: "≥5% faster and above timing noise",
      plan_view_cmd: "Command", plan_view_inputs: "Inputs",
      plan_expand_all_cmds: "Show all commands", plan_collapse_all_cmds: "Hide all commands",
      plan_more_details: "Plan details: scope, checks and notes",
      plan_license_label: "License", plan_stop_label: "Stop conditions", plan_manual: "Manual review", plan_prohibitions: "Not allowed", plan_refs: "References",
      plan_source_patrol: (id) => `From patrol ${id}`, plan_source_cand: (id) => `From ${id}`,
      plan_baseline: "Base", plan_no_baseline: "No Git base", plan_digest: "Digest", view_plan_md: "View plan file",
      plan_compare_caution: "Approval allows extra calls to the function under test in the worktree. Make sure it doesn't write files, use the network or depend on shared state.",
      compare_seed: "Seed inputs", compare_digest: "Input digest ",
      imp_title: "Result", imp_changes: "Changed files", imp_lines: (n) => `${n} lines changed`,
      imp_file_kind: { A: "added", M: "modified", D: "deleted" },
      imp_rounds_title: "Rounds", imp_col_round: "Round", imp_col_attempt: "Attempt", imp_col_metric: "Metric", imp_col_decision: "Outcome", imp_col_reason: "Reason",
      imp_round_base: "Baseline", imp_round_n: (n) => `#${n}`,
      imp_kept: "Kept", imp_reverted: "Reverted", imp_pivot_tag: "New approach", imp_pivot_next: "New approach next round", imp_fork_tag: "New approach (legacy)",
      imp_early_stop: "Stopped early: ",
      imp_verify_title: "Verification", imp_verify_pass: "Passed", imp_verify_fail: "Failed", imp_verify_manual: "No automatic verification; review manually", imp_verify_pending: "Pending",
      imp_review_title: "Cross-review", imp_review_verdict: { pass: "Passed", rework: "Needs rework", reject: "Rejected", pending: "Pending" },
      imp_review_none: "No issues raised", imp_review_skipped: "Skipped",
      imp_sev: { high: "High", medium: "Med", low: "Low" },
      imp_manual_title: "Manual review", imp_open_evidence: "View evidence", imp_evidence_title: "Evidence",
      imp_tech_details: "Technical details", imp_raw_data: "Raw data",
      imp_worktree: "Worktree", imp_worktree_cleaned: "Removed", imp_branch: "Branch", imp_adopted_branch: "Merged into", imp_commit: "Final commit", imp_calls: "Model calls",
      imp_calls_stat: (c, s) => `${c} calls in ${s}s`,
      imp_tamper_title: "Changes outside the allowed scope",
      imp_timing_checked: "Timing cases checked; manual review still required", imp_reverted_nothing: "Changes weren't kept; nothing to review",
      resume_budget: "This round used up its budget. The resume command raises the limit.",
      ov_project: "Project", ov_scale: "Size and input", ov_lang: "Languages", ov_risks: "License and maintenance risks", ov_files: "Raw files",
      f_path: "Folder", f_files: "Text files", f_lines: "Lines", f_excerpts: "With excerpts", f_paths_only: "Paths only", f_calls: "Model calls", f_chars: "Input characters",
      f_license: "License", f_git: "Git HEAD", f_dirty: "Working tree",
      dirty_yes: "Uncommitted changes", dirty_no: "Clean", dirty_unk: "Unknown", git_none: "None", unknown: "unknown", unpinned: "not pinned",
      no_risks: "No GPL/AGPL-licensed or archived references found.", risk_gpl: "GPL/AGPL license", risk_maint: "Archived or unmaintained", ref_default: "Reference",
      d_overview: "Details", d_raw: "Raw data", d_file: "File",
      d_reason: "Why", d_loc: "Locations", d_evidence: "Local evidence", d_judge: "Problem, gain and cost", d_verify: "How to verify", d_issues: "Issues found during review", d_refs: "Sources", d_plan: "Create a plan", d_no_refs: "No external references.",
      ref_kind: { library: "library", stdlib: "standard library", repo: "repository", article: "article", docs: "docs" },
      ref_license: "License", ref_maint: "Maintenance", ref_version: "Version", ref_updated: "Updated", ref_stars: "Stars", ref_sha: "Pinned commit",
      loading: "Loading…", truncated: "This file is long; only part of it is shown.", close: "Close", evidence_none: "None",
      theme_to_light: "Switch to light theme", theme_to_dark: "Switch to dark theme", lang_to_en: "Switch to English", lang_to_zh: "切换到中文",
      toggle_sidebar: "Open runs list",
      secret_masked: (t) => `Possible secret (${t}). Only the location is kept.`,
    },
  };

  const savedLang = localStorage.getItem("os.lang");
  let lang = ["zh", "en"].includes(savedLang) ? savedLang : ((navigator.language || "").toLowerCase().startsWith("zh") ? "zh" : "en");
  let theme = localStorage.getItem("os.theme") === "light" ? "light" : "dark";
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
    runs: [], projects: [], runsStamp: "", current: H.run || "", requestedRun: H.run || "", missingRequested: "",
    projFilter: "", filter: "",
    view: null, stamp: "", sig: "", tab: H.tab || "actions", explicitTab: !!H.tab,
    drawer: null, drawerSeq: 0, drawerReturn: null, conn: true, fails: 0, polling: false, reqId: 0, loadError: "",
    open: {},
  };

  const ICON = {
    sun: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>',
    moon: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>',
    check: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
    left: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7"/></svg>',
    right: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5l7 7-7 7"/></svg>',
    close: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>',
  };
  // 会话令牌只留在这个闭包里。没有令牌就是只读面板。
  const session = window.optiscoutDesktop && window.chrome?.webview && typeof window.optiscoutSession === "string" ? window.optiscoutSession : "";
  delete window.optiscoutSession;
  let desk = null, pendingRun = null;
  const reduced = () => !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  const heat = window.optiscoutHeat ? window.optiscoutHeat($("#field"), { reduced }) : null;

  const LANG_VARS = ["--lang-1", "--lang-2", "--lang-3", "--lang-4", "--lang-5", "--lang-6"];

  // 统一严格三条件外链校验：status === "verified" && link_safe === true && 合法 http(s):// URL
  function safeHref(url, verified, linkSafe) {
    if (!verified || linkSafe !== true || typeof url !== "string") return null;
    const u = url.trim();
    if (!/^https?:\/\/[^\s<>"'`]+$/i.test(u)) return null;
    return esc(u);
  }

  function refLinkHtml(ref) {
    const name = esc((ref && ref.name) || T("ref_default"));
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
    if (!el) return;
    el.textContent = msg;
    el.hidden = false;
    clearTimeout(toast.t);
    toast.t = setTimeout(() => { el.hidden = true; }, 2000);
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
  const sameDay = (a, b) => (a || "").slice(0, 10) === (b || "").slice(0, 10);

  // ---------- 安全 Markdown 渲染（先全量 esc、限长、保护反斜杠转义、外链仅放行已核实白名单） ----------
  function inline(s, allowUrls) {
    const codes = [];
    const lits = [];
    // 在 esc() 之后按从左到右单遍处理行内代码与 CommonMark 反斜杠转义（含已转义为 &lt;/&gt; 的 \< \>）
    let t = esc(s).replace(/[\u0000\u0001]/g, "")
      .replace(/`([^`]+)`|\\(&lt;|&gt;|[\\|\[\]*_~#`])/g, (_, code, lit) => {
        if (code !== undefined) {
          codes.push(code);
          return `\u0000${codes.length - 1}\u0000`;
        }
        lits.push(lit);
        return `\u0001${lits.length - 1}\u0001`;
      });
    t = t.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\[([^\]]+)\]\((?:&lt;)?([^)\s<>]+?)(?:&gt;)?\)/g, (_, txt, rawUrl) => {
        const u = rawUrl.replace(/&amp;/g, "&");
        if (allowUrls && allowUrls.has(u) && /^https?:\/\/[^\s<>"'`]+$/i.test(u)) {
          return `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${txt}</a>`;
        }
        return `<span class="unverified-link">${txt}</span>`;
      });
    return t
      .replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${codes[i]}</code>`)
      .replace(/\u0001(\d+)\u0001/g, (_, i) => lits[i]);
  }

  function splitTableRow(line) {
    let s = line.trim();
    if (s.startsWith("|")) s = s.slice(1);
    if (s.endsWith("|")) {
      let bs = 0;
      for (let j = s.length - 2; j >= 0 && s[j] === "\\"; j--) bs++;
      if (bs % 2 === 0) s = s.slice(0, -1);
    }
    const cells = [];
    let cur = "";
    for (let j = 0; j < s.length; j++) {
      const ch = s[j];
      if (ch === "\\" && j + 1 < s.length) {
        cur += ch + s[j + 1];
        j++;
        continue;
      }
      if (ch === "|") {
        cells.push(cur.trim());
        cur = "";
        continue;
      }
      cur += ch;
    }
    cells.push(cur.trim());
    return cells;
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
        const head = splitTableRow(l); i += 2; const rows = [];
        while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) { rows.push(splitTableRow(lines[i])); i++; }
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

  // ---------- 通用片段 ----------
  // 复制按钮只复制命令原文，按钮文字始终以“复制”开头，成功后只反馈“已复制”。
  function cmdRow(cmd, label, opt = {}) {
    const disabled = !!opt.disabled;
    const cls = opt.primary && !disabled ? "btn primary" : opt.quiet ? "btn quiet" : "btn";
    const text = label || T("copy");
    const cap = opt.label ? `<span class="cmd-label">${esc(opt.label)}</span>` : "";
    const btn = disabled
      ? `<button type="button" class="${cls}" disabled${opt.tip ? ` title="${esc(opt.tip)}"` : ""}>${esc(text)}</button>`
      : `<button type="button" class="${cls}" data-act="copy" data-copy="${esc(cmd)}">${esc(text)}</button>`;
    return `<div class="cmd${opt.wrap ? " wrap" : ""}">${cap}<code tabindex="0" title="${esc(cmd)}">${esc(cmd)}</code>${btn}${opt.extra || ""}</div>`;
  }

  function notice(tone, mark, title, body, extra = "", opt = {}) {
    const bodyHtml = body ? `<p>${esc(body)}</p>` : "";
    const act = opt.action ? `<div class="notice-act">${opt.action}</div>` : "";
    if (opt.compact) {
      return `<div class="notice ${tone} compact"><span class="notice-mark" aria-hidden="true">${esc(mark)}</span><div class="notice-body"><b>${esc(title)}</b>${esc(body || "")}</div>${act}</div>`;
    }
    return `<div class="notice ${tone}"><span class="notice-mark" aria-hidden="true">${esc(mark)}</span><div class="notice-body"><b>${esc(title)}</b>${bodyHtml}${extra}</div>${act}</div>`;
  }

  const levelText = (k) => TM("lvl", k) || T("lvl_unknown");

  function canRunActions(v) {
    // 统一操作门禁：必须已完成、未中断且无只读变动警报
    return !!(v && v.status === "done" && !v.tamper_warning && !v.dry &&
      !v.state?.tamper_warning && !v.state?.incomplete && !v.state?.dry);
  }

  function canPlanItem(v, item) {
    return !!(canRunActions(v) && item && item.next_cmd && item.status === "verified" && item.verdict !== "no_action");
  }

  function scrubIncomplete(s) {
    return String(s ?? "").replace(/\u65e0\u53d8\u5316|\u6ca1\u6709\u53d8\u5316|\u6682\u65e0\u53d8\u5316|\bno\s+changes?\b/gi, lang === "en" ? "not finished; results unconfirmed" : "尚未查完，结果待核实");
  }

  function renderResumeControl(v) {
    // 集中门禁：存在只读变动警报、正在运行、或已完成巡逻矛盾态时绝不展示续跑按钮
    if (!v || !v.resume_cmd || v.tamper_warning || v.state?.tamper_warning || v.status === "running") return "";
    if (v.kind === "patrol" && v.state && v.state.status === "done") return "";
    return cmdRow(v.resume_cmd, T("copy_resume"), { primary: true, wrap: true });
  }

  // 数字、提示和排序使用同一套门槛，已完成或无下一步命令的方案不计入待办。
  function planQueue(v) {
    const byPlan = new Map((v.improvements || []).map((row) => [row.plan_id, row]));
    return (v.plans || []).map((p) => {
      const imp = byPlan.get(p.id);
      const fix = desk?.fix(v.id, p.id);
      let rank = 3;
      if (fix) rank = { ready: 0, prepared: 2, failed: 2, cancelled: 2 }[fix.status] ?? 3;
      else if (canRunActions(v) && !imp?.tamper_warning && !imp?.action_blocked) {
        if (imp?.status === "done" && imp.adopt_cmd) rank = 0;
        else if (imp?.status === "partial" && imp.resume_cmd) rank = 1;
        else if (!imp && ((p.status === "approved" && p.improve_cmd) ||
          (["pending", "draft", "stale"].includes(p.status) && p.approve_cmd))) rank = 2;
      }
      return { p, imp, fix, rank };
    });
  }

  // ---------- 侧栏 ----------
  function runMeta(r) {
    const parts = [mdhm(r.created), T(`st_${r.status}`)];
    if (desk && (r.simulated || r.dry)) parts.push(T(r.simulated ? "flag_sim" : "flag_dry"));
    else if (r.plans_count) parts.push(lang === "en" ? `${r.plans_count} plan${r.plans_count > 1 ? "s" : ""}` : `${r.plans_count} 方案`);
    else if (r.has_report && r.total_count) parts.push(lang === "en" ? `${r.verified_count}/${r.total_count}` : `${r.verified_count}/${r.total_count} 核实`);
    return parts.filter(Boolean).join(" · ");
  }

  function renderSidebar() {
    // 列表轮询时不要反复销毁正在使用的筛选框、选中项和键盘焦点。
    const signature = JSON.stringify([lang, S.runsStamp || [S.runs, S.projects], S.current, S.filter, S.projFilter]);
    if (S.sidebarSig === signature) return;
    S.sidebarSig = signature;
    if (!S.projects.some((p) => p.project_key === S.projFilter)) S.projFilter = "";
    const focus = document.activeElement;
    const selected = focus?.dataset?.act === "select" ? focusKey(focus) : null;
    const pf = $("#projFilter");
    if (pf) {
      if (S.projects.length > 1) {
        pf.innerHTML = `<select class="proj-select" id="projSel" aria-label="${esc(T("all_projects"))}"><option value="">${esc(T("all_projects"))}</option>` +
          S.projects.map((p) => `<option value="${esc(p.project_key)}"${S.projFilter === p.project_key ? " selected" : ""}>${esc(p.name)}</option>`).join("") + "</select>";
      } else pf.innerHTML = "";
    }

    const q = S.filter.trim().toLowerCase();
    const list = S.runs.filter((r) => {
      if (S.projFilter && r.project_key !== S.projFilter) return false;
      if (!q) return true;
      return `${r.project_name} ${r.id} ${r.target}`.toLowerCase().includes(q);
    });
    setHTML("#runs", list.length ? list.map((r) => {
      const kind = r.kind === "patrol" ? `<small>${esc(T("kind_patrol"))}</small>` : "";
      const cur = r.id === S.current;
      return `<button type="button" class="run-item ${cur ? "active" : ""}" data-act="select" data-id="${esc(r.id)}"${cur ? ' aria-current="true"' : ""} title="${esc(r.target || r.id)}">
        <i class="dot st-${esc(r.status)}" aria-hidden="true"></i>
        <span class="run-main">
          <span class="run-title"><span>${esc(r.project_name)}</span>${kind}</span>
          <span class="run-meta">${esc(runMeta(r))}</span>
        </span>
      </button>`;
    }).join("") : `<p class="run-empty">${esc(q ? T("no_match") : T("no_runs"))}</p>`);

    if (selected) findByKey(selected, $("#runs"))?.focus?.({ preventScroll: true });
    if (focus?.id === "projSel") $("#projSel")?.focus?.({ preventScroll: true });
  }

  // ---------- 页头、进度、提示 ----------
  const statusTone = (st) => (st === "done" ? "ok" : st === "running" ? "run" : st === "partial" ? "warn" : st === "failed" ? "bad" : "");

  function renderHead(v) {
    const meta = [];
    meta.push(`<span>${esc(v.kind === "patrol" ? T("kind_patrol") : T("kind_run"))}</span>`);
    if (v.created) {
      const end = v.finished ? (sameDay(v.created, v.finished) ? hms(v.finished) : mdhm(v.finished)) : "";
      meta.push(`<span>${esc(mdhm(v.created))}${end ? ` – ${esc(end)}` : ""}</span>`);
    }
    meta.push(`<span><code title="${esc(v.run_dir || v.id)}">${esc(v.id)}</code></span>`);
    if (v.simulated) meta.push(`<span class="flag-info">${esc(T("flag_sim"))}</span>`);
    if (v.dry) meta.push(`<span class="flag-warn">${esc(T("flag_dry"))}</span>`);
    if (v.tamper_warning) meta.push(`<span class="flag-bad">${esc(T("flag_tamper"))}</span>`);
    setHTML("#head", `<div class="head-line"><h1>${esc(v.project_name)}</h1>
        <span class="status tone-${statusTone(v.status)}"><i class="dot st-${esc(v.status)}" aria-hidden="true"></i>${esc(T(`st_${v.status}`))}</span></div>
      <div class="head-meta">${meta.join("")}</div>`);
    document.title = `${v.project_name} · optiscout`;
  }

  // 完成后收起过程；运行中突出当前进度；未完成或失败时标出停在哪一步。
  function renderStepper(v) {
    if (v.status === "done" || v.status === "idle") { setHTML("#stepper", ""); return; }
    const seq = v.kind === "patrol" ? ["patrol"] : ["scan", "scout", "report"];
    const stages = v.stages || {};
    const prog = v.progress || {};
    let doneCount = 0;
    const items = seq.map((k, idx) => {
      // 缺失阶段严格按 todo 显示，绝不误标为 done
      const st = (stages[k] && stages[k].status) || "todo";
      if (st === "done") doneCount++;
      const cls = st === "done" ? "done" : st === "running" ? "active" : st === "partial" || st === "cancelled" ? "partial" : st === "failed" ? "failed" : "todo";
      const mark = cls === "done" ? ICON.check : cls === "failed" ? "✕" : cls === "partial" ? "!" : String(idx + 1);
      return `<li class="step ${cls}"${cls === "active" ? ' aria-current="step"' : ""}><span class="step-mark" aria-hidden="true">${mark}</span><span>${esc(T(`step_${k}`))}</span></li>`;
    }).join("");
    let bar = "";
    if (v.status === "running") {
      let pct = Math.round((doneCount / Math.max(1, seq.length)) * 100);
      const si = Math.max(0, Number(prog.stage_index || 0) - 1);
      const stot = Math.max(1, Number(prog.stage_total || seq.length));
      const sub = prog.total > 0 ? Math.min(1, Number(prog.current || 0) / Number(prog.total)) : 0;
      pct = Math.max(pct, Math.min(98, Math.round(((si + sub) / stot) * 100)));
      S.pct = pct;
      bar = `<div class="prog-line"><div class="prog-track" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}"><div class="prog-fill" style="width:${pct}%"></div></div><span class="prog-pct">${pct}<small>%</small></span><span>${esc(prog.label || T("st_running"))}</span>${desk?.stopRun(v) || ""}</div>`;
    }
    setHTML("#stepper", `<div class="progress"><ol class="steps">${items}</ol>${bar}</div>`);
  }

  function renderBanner(v) {
    const out = desk ? desk.notices(v, notice) : [];
    const resume = desk ? desk.recheck(v) : renderResumeControl(v);
    if (v.tamper_warning) {
      const files = ((v.tamper_detail || {}).changed || []).slice(0, 6).join(lang === "en" ? ", " : "、");
      out.push(notice("bad", "!", T("tamper_title"), T("tamper_body") + (files ? " " + T("tamper_files", files) : "")));
    }
    if (v.status === "partial") {
      const partMsg = scrubIncomplete((v.error && v.error.message) || T("partial_tip"));
      out.push(notice("warn", "!", T("partial_title"), partMsg, resume));
    } else if (v.status === "failed") {
      out.push(notice("bad", "✕", T("failed_title"), (v.error && v.error.message) || T("failed_tip"), resume));
    } else if (v.status === "cancelled") {
      out.push(notice("warn", "!", T("cancelled_title"), T("cancelled_tip"), resume));
    }
    // 严格区分“可审批方案”与“已失效需修复（不可直接批准）方案”，已有改进记录的方案不重复提醒审批
    const impByPlan = new Map((v.improvements || []).map((row) => [row.plan_id, row]));
    const approvablePlans = (v.plans || []).filter((p) => canRunActions(v) && !impByPlan.has(p.id) && !desk?.fix(v.id, p.id) && (p.status === "pending" || p.status === "draft" || p.status === "stale") && !!p.approve_cmd);
    const brokenPlans = (v.plans || []).filter((p) => !desk?.fix(v.id, p.id) && (impByPlan.get(p.id)?.action_blocked ||
      (!impByPlan.has(p.id) && p.status === "stale" && !p.approve_cmd)));
    const ready = planQueue(v).filter(({ rank, fix }) => rank === 0 && !fix).length;
    const onPlans = S.tab === "plans";
    if (ready) {
      out.push(notice("ok", "✓", T("accept_count", ready), "", "", { compact: true, action: `<button type="button" class="btn btn-xs" data-act="tab" data-tab="plans" data-review="1">${esc(T("go_accept"))}</button>` }));
    }
    if (approvablePlans.length) {
      out.push(notice("warn", "!", T("pending_plans", approvablePlans.length), T("pending_plans_tip"), "", { compact: true, action: onPlans ? "" : `<button type="button" class="btn btn-xs" data-act="tab" data-tab="plans">${esc(T("view_plans"))}</button>` }));
    }
    if (brokenPlans.length) {
      out.push(notice("bad", "!", T("broken_plans", brokenPlans.length), T("broken_plans_tip"), "", { compact: true }));
    }
    if (v.simulated) {
      out.push(notice("info", "i", T("sim_title"), T("sim_body"), "", { compact: true }));
    }
    setHTML("#banner", out.join(""));
  }

  function renderTabs(v) {
    const r = v.report || {};
    const evN = (v.events || []).length;
    const compN = (r.competitors || []).length;
    const patrolN = ((v.patrol || {}).changes || []).length;
    const planAll = (v.plans || []).length;
    const planN = planQueue(v).filter(({ rank }) => rank < 3).length;
    const topN = (r.items || r.top3 || []).filter((x) => x.status === "verified" && x.verdict !== "no_action").length;
    const tabs = [
      { id: "actions", label: T("tab_actions"), n: topN },
      { id: "plans", label: T("tab_plans"), n: planN || planAll, cls: planN ? "has-tasks" : "", title: planN ? T("tab_pending", planN) : "" },
      { id: "patrol", label: T("tab_patrol"), n: patrolN },
      { id: "competitors", label: T("tab_competitors"), n: compN },
      { id: "progress", label: T("tab_progress"), n: evN },
      { id: "report", label: T("tab_report"), n: 0 },
      { id: "overview", label: T("tab_overview"), n: 0 },
    ];
    setHTML("#tabs", tabs.map((t) => {
      const on = S.tab === t.id;
      const nHtml = t.n ? `<span class="tab-n"${t.title ? ` title="${esc(t.title)}" aria-label="${esc(t.title)}"` : ""}>${esc(t.n)}</span>` : "";
      return `<button type="button" role="tab" class="tab ${t.cls || ""} ${on ? "on" : ""}" aria-selected="${on}" data-act="tab" data-tab="${t.id}">${esc(t.label)}${nHtml}</button>`;
    }).join(""));
  }

  // ---------- 建议 ----------
  function categoryName(item) {
    return I18N[lang].category?.[item.category] || item.category_label || item.category;
  }

  function libRef(item) {
    if (item.verdict !== "replace_with_library") return null;
    return (item.refs || []).find((r) => r && ["library", "stdlib", "repo"].includes(r.kind) &&
      r.status === "verified" && r.link_safe === true && r.name) || null;
  }

  function refLine(ref) {
    const parts = [`<span class="ref-name">${refLinkHtml(ref)}</span>`];
    if (ref.kind && TM("ref_kind", ref.kind) !== ref.kind) parts.push(`<span>${esc(TM("ref_kind", ref.kind))}</span>`);
    if (ref.version) parts.push(`<span><code>${esc(ref.version)}</code></span>`);
    if (ref.license) {
      const cls = ref.license_level === "danger" ? "lic-bad" : ref.license_level === "warn" ? "lic-warn" : "";
      parts.push(`<span class="${cls}">${esc(ref.license)}</span>`);
    }
    if (ref.stars != null) parts.push(`<span>${esc(T("stars", ref.stars))}</span>`);
    if (ref.last_update) parts.push(`<span>${esc(T("updated", String(ref.last_update).slice(0, 10)))}</span>`);
    if (ref.archived) parts.push(`<span class="lic-warn">${esc(T("archived"))}</span>`);
    return `<div class="ref">${parts.join("")}</div>`;
  }

  function locHtml(locs) {
    const list = (locs || []).map(String).filter(Boolean);
    if (!list.length) return "";
    const shown = list.slice(0, 2).map((l) => `<code class="loc">${esc(l)}</code>`).join(lang === "en" ? ", " : "、");
    return `<span>${shown}${list.length > 2 ? ` <span class="muted">${esc(T("more_locs", list.length - 2))}</span>` : ""}</span>`;
  }

  function qaHtml(x, fallback, only) {
    const rows = [["q_prob", x.problem], ["q_gain", x.expected_gain], ["q_cost", x.cost]].filter(([k]) => !only || only.includes(k));
    if (!rows.some(([, val]) => val) && fallback === null) return "";
    return `<dl class="qa">${rows.map(([k, val]) => `<dt>${esc(T(k))}</dt><dd>${val ? esc(val) : `<span class="placeholder">${esc(fallback ?? T("tbd"))}</span>`}</dd>`).join("")}</dl>`;
  }

  function warnLines(item) {
    const out = [];
    if (item.has_gpl_warning) out.push(`<p class="warn-line bad">${esc(T("gpl_warn"))}</p>`);
    if ((item.refs || []).some((r) => r && r.archived)) out.push(`<p class="warn-line">${esc(T("archived_warn"))}</p>`);
    return out.join("");
  }

  // 能处理的建议按优先级排成一队，一次只看一条。
  function queueItems(v) {
    const r = v.report || {};
    const top = r.top3 || [];
    const ids = new Set(top.map((x) => x.id));
    return [...top, ...(r.items || []).filter((x) => x.status === "verified" && x.verdict !== "no_action" && !ids.has(x.id))];
  }
  function currentItem(v) {
    const list = queueItems(v);
    return list.find((x) => x.id === S.item) || list[0] || null;
  }

  function levelHtml(k, level) {
    const n = { low: 1, med: 2, high: 3 }[level] || 0;
    return `<span class="lv lv-${n}"><span>${esc(T(k))}</span><i aria-hidden="true"></i><b>${esc(levelText(level))}</b></span>`;
  }

  // 桌面试改就在这条建议里往下走：方案、进度、改动都出现在同一个位置。
  function renderWork(fix, v) {
    const plan = (v.plans || []).find((p) => p.id === fix.pid);
    const doc = plan ? `${renderPlanScope(plan)}${renderPlanChecks(plan)}${renderPlanContext(plan, fix.status === "prepared")}` : "";
    const key = `work-${fix.pid}`;
    return `<section class="fr-work">${desk.bodyHtml(fix)}${desk.resultHtml(fix, plan?.manual_acceptance || [])}${
      !doc ? "" : fix.status === "prepared" ? `<div class="fr-plan"><h3>${esc(plan.title)}</h3>${doc}</div>`
        : `<details class="more" data-key="${esc(key)}"${S.open[key] ? " open" : ""}><summary>${esc(T("plan_more_details"))}</summary><div class="more-body">${doc}</div></details>`}</section>`;
  }

  function renderActionCard(item, v, on) {
    const lib = libRef(item);
    const verdictTxt = TM("verdict", item.verdict) || item.verdict_label || "";
    const category = categoryName(item);
    const libHtml = lib ? `<p class="sg-lib">${esc(T("q_alt"))}：<b>${refLinkHtml(lib)}</b>${lib.why_relevant ? ` — ${esc(lib.why_relevant)}` : ""}</p>` : "";
    const otherRefs = (item.refs || []).filter((r) => r && r !== lib);
    const refs = otherRefs.length ? `<div class="refs">${otherRefs.map(refLine).join("")}</div>` : "";
    const detailBtn = `<button type="button" class="link-btn" data-origin="detail" data-act="item" data-id="${esc(item.id)}">${esc(T("detail"))}</button>`;
    const evidence = item.evidence_redacted_type ? `<p class="masked">${esc(T("secret_masked", item.evidence_redacted_type))}</p>`
      : typeof item.evidence === "string" && item.evidence ? `<pre class="fr-code" tabindex="0"><code>${esc(item.evidence)}</code></pre>` : "";
    const fix = desk?.fixOf(v.id, item.id);
    return `<article class="sg frame${fix ? " working" : ""}" data-key="sg-${esc(item.id)}"${on ? "" : " hidden"}>
      <div class="fr-main">
        <p class="sg-where"><span class="sg-id mono">${esc(item.id)}</span>${category ? `<span>${esc(category)}</span>` : ""}<span class="sg-verdict ${item.verdict === "replace_with_library" ? "lib" : ""}">${esc(verdictTxt)}</span></p>
        <h2 class="sg-title">${esc(item.title)}</h2>
        ${item.problem ? `<p class="fr-problem">${esc(item.problem)}</p>` : ""}
        ${qaHtml({ expected_gain: item.expected_gain, cost: item.cost }, undefined, ["q_gain", "q_cost"])}
        <div class="fr-levels">${levelHtml("impact", (item.impact || {}).level)}${levelHtml("effort", item.effort)}${levelHtml("risk", item.risk)}</div>
        ${libHtml}${warnLines(item)}
      </div>
      ${fix ? renderWork(fix, v) : `<div class="fr-side"><p class="fr-loc">${locHtml(item.locations)}${detailBtn}</p>${evidence}${item.reason ? `<p class="fr-why">${esc(item.reason)}</p>` : ""}${refs}${!desk && canPlanItem(v, item) ? cmdRow(item.next_cmd, T("copy_plan"), { wrap: true }) : ""}</div>`}
    </article>`;
  }

  // 紧凑的一行，点开看详情。
  function rowHtml(x, note) {
    const cid = x.id || "";
    const inner = `<span class="row-id mono">${esc(cid || "·")}</span><span class="row-title">${esc(x.title || x.name || "")}</span><span class="row-side">${esc(TM("verdict", x.verdict) || x.verdict_label || "")}</span>${note ? `<span class="row-sub">${esc(note)}</span>` : ""}`;
    return cid ? `<button type="button" class="row" data-act="item" data-id="${esc(cid)}">${inner}</button>` : `<div class="row">${inner}</div>`;
  }

  function foldBlock(key, title, sub, rows) {
    if (!rows.length) return "";
    const open = S.open[key] ? " open" : "";
    return `<details class="fold" data-key="${esc(key)}"${open}><summary>${esc(title)}<span class="n">${rows.length}</span>${sub ? `<span class="sub">${esc(sub)}</span>` : ""}</summary><div class="fold-body list">${rows.map((x) => rowHtml(x, (x.issues || []).join(lang === "en" ? "; " : "；") || x.reason)).join("")}</div></details>`;
  }

  function renderActionsTab(v) {
    const r = v.report;
    if (!r) {
      if (v.kind === "patrol") {
        return `<div class="empty-state"><h3>${esc(T("kind_patrol"))} · ${esc(T(`st_${v.status}`))}</h3><p>${esc(T("patrol_actions_note"))}</p><button type="button" class="btn" data-act="tab" data-tab="patrol">${esc(T("patrol_go_tab"))}</button></div>`;
      }
      const resume = v.status !== "done" || v.dry && desk ? "" : desk ? desk.recheck(v) : renderResumeControl(v);
      const hint = v.status === "running" ? T("running_actions") : resume ? T("no_report") : T("report_empty");
      return `<div class="empty-state"><h3>${esc(T(`st_${v.status}`))}</h3><p>${esc(hint)}</p>${resume}</div>`;
    }
    const c = r.counts || {};
    const list = queueItems(v);
    const cur = currentItem(v);
    const stat = (n, k, show = true) => (show ? `<span><b>${esc(n)}</b>${esc(T(k))}</span>` : "");
    const tally = `<section class="tally">
      ${r.summary ? `<p class="lead">${esc(r.summary)}</p>` : ""}
      <div class="stats">${stat(c.total ?? (r.items || []).length, "stat_total")}${stat(c.replace_with_library ?? 0, "stat_replace")}${stat(c.adapt_implementation ?? 0, "stat_adapt")}${stat(c.unverified ?? 0, "stat_unverified", (c.unverified ?? 0) > 0)}</div>
      ${foldBlock("unverified", T("unverified_title"), T("unverified_sub"), r.unverified || [])}
      ${foldBlock("rejected", T("rejected_title"), T("rejected_sub"), r.rejected || [])}
    </section>`;
    return (list.length ? list.map((x) => renderActionCard(x, v, x === cur)).join("") : `<p class="fr-none">${esc(T("no_top"))}</p>`) + tally;
  }

  // ---------- 运行日志 ----------
  function renderProgressTab(v) {
    const events = v.events || [];
    if (!events.length) return `<div class="empty-state"><h3>${esc(T("progress_title"))}</h3><p>${esc(T("progress_empty"))}</p></div>`;
    const rows = [...events].reverse().map((e) => {
      const cls = e.event === "tamper_detected" || e.event === "run_failed" || e.event === "stage_failed" || e.event === "model_failed"
        ? "bad" : e.event === "budget_exceeded" || e.event === "run_partial" ? "warn" : "";
      const extra = e.data && Object.keys(e.data).length ? Object.entries(e.data).map(([k, val]) => `${k}=${typeof val === "object" ? JSON.stringify(val) : val}`).join("  ") : "";
      return `<div class="ev-row ${cls}"><span class="ev-time mono">${esc(hms(e.ts))}</span><span class="ev-stage mono">${esc(e.stage || e.event)}</span><span class="ev-msg">${esc(e.message || e.event)}${extra ? `<span class="ev-data mono">${esc(extra)}</span>` : ""}</span></div>`;
    }).join("");
    return `<div class="sec-head"><h2>${esc(T("progress_title"))}</h2><span class="n">${esc(T("progress_count", events.length))}</span></div><div class="list ev-list">${rows}</div>`;
  }

  // ---------- 同类项目 ----------
  function renderCompetitorsTab(v) {
    const r = v.report || {};
    const comps = r.competitors || [];
    const gaps = (r.items || []).filter((x) => x.category === "feature_gap");
    const compHtml = comps.length ? `<div class="list">${comps.map((c) => {
      const lic = c.license ? `<span class="${/gpl/i.test(String(c.license)) && !/lgpl/i.test(String(c.license)) ? "lic-bad flag-bad" : ""}">${esc(c.license)}</span>` : "";
      const head = [`<span class="comp-name">${refLinkHtml(c)}</span>`, lic,
        c.stars != null ? `<span>${esc(T("stars", c.stars))}</span>` : "",
        c.last_update ? `<span>${esc(T("updated", String(c.last_update).slice(0, 10)))}</span>` : "",
        c.archived ? `<span class="flag-warn">${esc(T("archived"))}</span>` : "",
        c.pinned_sha ? `<span><code title="${esc(c.pinned_sha)}">${esc(String(c.pinned_sha).slice(0, 10))}</code></span>` : ""].filter(Boolean).join("");
      return `<article class="comp"><div class="comp-head">${head}</div>
        <p>${esc(c.description || T("no_desc"))}</p>
        <p class="diff"><b>${esc(T("comp_diff"))}</b>${esc(c.difference || T("tbd"))}</p></article>`;
    }).join("")}</div>` : `<div class="empty-state"><p>${esc(T("comp_empty"))}</p></div>`;
    const gapHtml = gaps.length ? `<section class="section"><div class="sec-head"><h2>${esc(T("gap_title"))}</h2><span class="n">${gaps.length}</span></div><div class="list">${gaps.map((g) => rowHtml(g, g.expected_gain || g.problem)).join("")}</div></section>` : "";
    return `<section class="section"><div class="sec-head"><h2>${esc(T("comp_title"))}</h2>${comps.length ? `<span class="n">${comps.length}</span>` : ""}</div>${compHtml}</section>` + gapHtml;
  }

  // ---------- 巡逻 ----------
  function renderDependencies(delta, key) {
    if (!delta || !Array.isArray(delta.items)) return "";
    const rows = delta.items.filter((d) => d && typeof d === "object");
    const title = esc(T("dependency_delta", delta));
    if (!rows.length && !delta.omitted) return `<p class="dep-note">${title}</p>`;
    const hasGoSum = rows.some((d) => d.group === "go_sum");
    const open = S.open[key] !== undefined ? S.open[key] : rows.length <= 5;
    return `<details class="dep-delta" data-key="${esc(key)}"${open ? " open" : ""}>
      <summary>${title}</summary>
      ${rows.length ? `<div class="dep-table" role="table">
        <div class="dep-row head" role="row"><span role="columnheader">${esc(T("dep_file"))}</span><span role="columnheader">${esc(T("dep_before"))}</span><span aria-hidden="true"></span><span role="columnheader">${esc(T("dep_after"))}</span></div>
        ${rows.map((d) => {
          const group = d.group === "lock" ? T("dependency_lock") : d.group === "go_sum" ? T("dependency_go_sum") : d.group;
          if (d.group === "go_sum") {
            // Go 校验记录的增减不代表实际升级：不画箭头，用 +/- 和子说明标明新增或移除记录。
            const added = !!(d.after && !d.before);
            const removed = !!(d.before && !d.after);
            const opTxt = added ? T("go_sum_added") : removed ? T("go_sum_removed") : "";
            const sym = added ? "+" : removed ? "−" : "·";
            const file = `<span class="file" role="cell">${esc(d.file)}<small>${esc(group)}${opTxt ? ` · ${esc(opTxt)}` : ""}</small></span>`;
            return `<div class="dep-row" role="row">${file}<code role="cell">${esc(d.before || "—")}</code><span class="arrow" aria-hidden="true">${sym}</span><code role="cell">${esc(d.after || "—")}</code></div>`;
          }
          const file = `<span class="file" role="cell">${esc(d.file)}${group ? `<small>${esc(group)}</small>` : ""}</span>`;
          return `<div class="dep-row" role="row">${file}<code role="cell">${esc(d.before || "—")}</code><span class="arrow" aria-hidden="true">→</span><code class="after" role="cell">${esc(d.after || "—")}</code></div>`;
        }).join("")}
      </div>` : ""}
      ${hasGoSum ? `<p class="dep-note">${esc(T("go_sum_note"))}</p>` : ""}
      ${delta.omitted ? `<p class="dep-more">${esc(T("dependency_more", delta.omitted))}</p>` : ""}
    </details>`;
  }

  function changeValueHtml(c) {
    if (c.change_type === "dependency_changed") return "";
    if (c.change_type === "new_version" && c.previous_version && c.key_new_value) {
      return `<span class="vchange"><code>${esc(c.previous_version)}</code><span class="arrow" aria-hidden="true">→</span><code class="to">${esc(c.key_new_value)}</code></span>`;
    }
    if (c.change_type === "license_changed" && c.previous_license && c.key_new_value) {
      return `<span class="vchange"><code>${esc(c.previous_license)}</code><span class="arrow" aria-hidden="true">→</span><code class="to danger-txt">${esc(c.key_new_value)}</code></span>`;
    }
    return c.key_new_value ? `<span class="vchange"><code class="to">${esc(c.key_new_value)}</code></span>` : "";
  }

  function renderPatrolTab(v) {
    const p = v.patrol || {};
    const pState = p.patrol_state || (p.available ? (p.incomplete ? "incomplete" : "done") : "none");
    const startCmd = () => ((v.patrol_cmd && !v.tamper_warning && v.status !== "running") ? cmdRow(v.patrol_cmd, T("copy_patrol")) : "");
    if (!p.available || pState === "none") {
      return `<div class="empty-state"><h3>${esc(T("patrol_none_title"))}</h3><p>${esc(T("patrol_none_body"))}</p>${startCmd()}</div>`;
    }
    const changes = p.changes || [];
    const acts = changes.filter((c) => !c.dismissed && c.decision === "act");
    const watches = changes.filter((c) => !c.dismissed && c.decision === "watch");
    const dismissed = changes.filter((c) => c.dismissed || c.decision === "ignore");
    const live = acts.length + watches.length;

    // 严格区分：运行中 / 预演 / 记录损坏 / 未查完 / 首次建立对照 / 有变化 / 没有需要处理的变化
    let state = "";
    if (pState === "running") {
      state = `<div class="patrol-state"><h2><i class="dot st-running" aria-hidden="true"></i>${esc(T("patrol_running_title"))}</h2><p>${esc(T("patrol_running_body"))}</p></div>`;
    } else if (pState === "corrupt") {
      state = notice("bad", "!", T("patrol_corrupt_title"), p.summary || T("patrol_corrupt_body"));
    } else if (pState === "dry") {
      state = notice("info", "i", T("patrol_dry_title"), p.summary || T("patrol_dry_body"));
    } else if (pState === "incomplete") {
      // 运行级提示已覆盖 partial / failed，这里不再重复
      if (v.status !== "partial" && v.status !== "failed") {
        state = notice("warn", "!", T("patrol_incomplete_title"), changes.length ? T("patrol_incomplete") : T("patrol_incomplete_empty"), renderResumeControl(v));
      } else {
        state = `<p class="note patrol-note">${esc(changes.length ? T("patrol_incomplete") : T("patrol_incomplete_empty"))}</p>`;
      }
    } else if (p.is_initial_baseline && !v.dry) {
      state = `<div class="patrol-state"><h2>${esc(T("patrol_init_title"))}</h2><p>${esc(T("patrol_init"))}</p></div>`;
    } else if (p.is_patrol_run || changes.length) {
      state = live
        ? `<div class="patrol-state"><h2>${esc(T("patrol_found", live))}</h2>${p.summary ? `<p>${esc(p.summary)}</p>` : ""}</div>`
        : `<div class="patrol-state"><h2>${esc(T("patrol_quiet_title"))}</h2><p>${esc(p.summary || T("patrol_done_empty"))}</p></div>`;
    }
    const waiting = pState === "done" && p.pending_count > 0 ? `<p class="note patrol-note">${esc(T("patrol_waiting", p.pending_count))}</p>` : "";

    const baseShort = p.baseline_run ? String(p.baseline_run).split(/[\\/]/).filter(Boolean).pop() : "";
    const budget = p.budget || {};
    const metaParts = [];
    if (baseShort) metaParts.push(`<span>${esc(T("patrol_baseline"))} <code title="${esc(p.baseline_run)}">${esc(baseShort)}</code></span>`);
    if (p.last_tracked) metaParts.push(`<span>${esc(T("patrol_tracked"))} <b>${esc(mdhm(p.last_tracked))}</b></span>`);
    if (p.last_wide_search) metaParts.push(`<span>${esc(T("patrol_wide"))} <b>${esc(mdhm(p.last_wide_search))}</b></span>`);
    if (budget.max_calls != null) metaParts.push(`<span>${esc(T("patrol_budget"))} <b>${esc(budget.calls_used ?? budget.calls ?? 0)}/${esc(budget.max_calls)}</b></span>`);
    const mdBtn = p.patrol_md ? `<button type="button" class="btn btn-xs" data-act="file" data-path="${esc(p.patrol_md)}" data-title="patrol.md">${esc(T("view_patrol_md"))}</button>` : "";
    const meta = metaParts.length || mdBtn ? `<div class="kv-line">${metaParts.join("")}${mdBtn}</div>` : "";

    const pc = p.project_changes || {};
    const addedN = pc.added_count ?? (pc.added || []).length;
    const modN = pc.modified_count ?? (pc.modified || []).length;
    const delN = pc.deleted_count ?? (pc.deleted || []).length;
    const counts = [];
    if (pc.head_changed) counts.push(`<span>${esc(T("patrol_head_changed"))}</span>`);
    if (pc.deps_changed) counts.push(`<span class="warn-txt">${esc(T("patrol_deps_changed"))}</span>`);
    if (addedN) counts.push(`<span><span class="k">${esc(T("pc_added"))}</span>${esc(addedN)}</span>`);
    if (modN) counts.push(`<span><span class="k">${esc(T("pc_modified"))}</span>${esc(modN)}</span>`);
    if (delN) counts.push(`<span><span class="k">${esc(T("pc_deleted"))}</span>${esc(delN)}</span>`);
    const fileGroups = [["pc_added", pc.added], ["pc_modified", pc.modified], ["pc_deleted", pc.deleted]].filter(([, l]) => Array.isArray(l) && l.length);
    const filesHtml = fileGroups.length ? `<details class="dep-delta" data-key="pc-files"${S.open["pc-files"] ? " open" : ""}><summary>${esc(T("pc_files"))}</summary><div class="pc-files">${fileGroups.map(([k, l]) => l.map((f) => `<div><span class="k">${esc(T(k))}</span><code>${esc(f)}</code></div>`).join("")).join("")}</div></details>` : "";
    const depHtml = renderDependencies(pc.dependency_delta, "dep-project");
    const pcHtml = counts.length || depHtml ? `<section class="pc"><div class="sec-head"><h2>${esc(T("patrol_delta_title"))}</h2></div>${counts.length ? `<div class="pc-counts">${counts.join("")}</div>` : ""}${filesHtml}${depHtml}</section>` : "";

    const allowCmds = pState === "done" && canRunActions(v) && !v.dry;
    const renderGroup = (title, rows, withHead = true) => {
      if (!rows.length) return "";
      const head = withHead ? `<div class="sec-head"><h2>${esc(title)}</h2><span class="n">${rows.length}</span></div>` : "";
      return `<section class="section">${head}<div class="list">${rows.map((c) => {
        const typeLbl = TM("change_types", c.change_type) || c.change_type || c.decision;
        const tone = (c.change_type === "archived" || c.change_type === "license_changed") ? "tone-bad" : "";
        const value = changeValueHtml(c);
        const sideBits = [c.candidate_id ? `<span class="muted">${esc(T("cand_ref", c.candidate_id))}</span>` : "", c.dismissed ? `<span class="dismissed-tag">${esc(T("dismissed"))}</span>` : ""].filter(Boolean).join(" · ");
        return `<article class="change">
          <div class="change-head">${c.id ? `<span class="sg-id mono">${esc(c.id)}</span>` : ""}<h3>${esc(c.title)}</h3><span class="change-type ${tone}">${esc(typeLbl)}</span></div>
          ${value || sideBits ? `<div class="sg-where">${value ? `<span>${value}</span>` : ""}${sideBits ? `<span>${sideBits}</span>` : ""}</div>` : ""}
          ${c.summary ? `<p class="sum">${esc(c.summary)}</p>` : ""}
          ${c.dismissed && c.dismiss_reason ? `<p class="sum muted">${esc(T("dismiss_reason"))}：${esc(c.dismiss_reason)}</p>` : ""}
          ${(c.problem || c.expected_gain || c.cost) ? qaHtml(c, "—") : ""}
          ${c.change_type === "dependency_changed" ? renderDependencies(c.dependency_delta, "dep-" + c.id) : ""}
          ${c.ref ? `<div class="refs">${refLine(c.ref)}</div>` : ""}
          ${allowCmds && c.next_cmd ? cmdRow(c.next_cmd, T("copy_plan"), { primary: c.decision === "act" }) : ""}
          ${allowCmds && c.dismiss_cmd && !c.dismissed ? cmdRow(c.dismiss_cmd, T("copy_dismiss"), { quiet: true }) : ""}
        </article>`;
      }).join("")}</div></section>`;
    };

    let body = "";
    if (changes.length) {
      const dOpen = S.open["patrol-dismissed"] ? " open" : "";
      body = renderGroup(T("patrol_act"), acts) + renderGroup(T("patrol_watch"), watches) +
        (dismissed.length ? `<details class="fold" data-key="patrol-dismissed"${dOpen}><summary>${esc(T("patrol_dismissed"))}<span class="n">${dismissed.length}</span></summary><div class="fold-body">${renderGroup("", dismissed, false)}</div></details>` : "");
    } else if (!p.is_patrol_run && pState === "done" && !p.is_initial_baseline) {
      body = `<div class="empty-state"><p>${esc(T("patrol_not_patrol"))}</p>${startCmd()}</div>`;
    }
    const readmeNote = (p.readme_signals || []).length ? `<p class="note">${esc(T("patrol_readme_note"))}</p>` : "";
    return state + waiting + meta + pcHtml + body + readmeNote;
  }


  // ---------- 方案 ----------
  function isScopeDir(entry) {
    const norm = String(entry ?? "").trim().replace(/\\/g, "/");
    if (!norm) return false;
    if (norm === "." || norm.endsWith("/")) return true;
    const base = norm.split("/").pop() || "";
    return !base.includes(".");
  }

  function adoptedBranch(imp) {
    if (!imp) return "";
    if (typeof imp.adopted_branch === "string" && imp.adopted_branch.trim()) return imp.adopted_branch.trim();
    const m = String(imp.summary || "").match(/已快进合并到\s+([^，。\s（(]+)/);
    return m ? m[1] : "";
  }

  function mapSeverity(raw) {
    const k = String(raw || "").toLowerCase().trim();
    if (k === "critical" || k === "blocker" || k === "major" || k === "high" || raw === "严重") {
      return { cls: "bad", label: TM("imp_sev", "high") };
    }
    if (k === "medium" || k === "med") return { cls: "warn", label: TM("imp_sev", "medium") };
    return { cls: "info", label: TM("imp_sev", "low") };
  }

  function mapVerification(raw) {
    const s = String(raw || "").trim();
    if (s === "通过") return { cls: "ok", label: T("imp_verify_pass") };
    if (s === "失败") return { cls: "bad", label: T("imp_verify_fail") };
    if (s.startsWith("无自动验证")) return { cls: "warn", label: T("imp_verify_manual") };
    if (!s || s === "待验证") return { cls: "", label: T("imp_verify_pending") };
    return { cls: "", label: s };
  }

  function planStageInfo(p, imp) {
    const keys = ["pending", "approved", "improving", "accept", "adopted"];
    const states = keys.map((k) => ({ key: k, state: "todo", tone: "" }));
    let chipCls = "warn";
    let chipLabel = TM("plan_stage", "pending");
    let terminal = null;

    if (imp) {
      const st = imp.status;
      if (imp.action_blocked) {
        states[0].state = "stopped"; states[0].tone = "bad";
        chipCls = "bad";
        chipLabel = TM("plan_stage", p.status === "rejected" ? "rejected" : "stale");
        terminal = { cls: "bad", label: chipLabel };
      } else if (st === "adopted") {
        for (let i = 0; i < 4; i++) states[i].state = "done";
        states[4].state = "current"; states[4].tone = "ok";
        chipCls = "ok";
        chipLabel = TM("plan_stage", imp.worktree_cleaned ? "adopted" : "adopted_dirty");
      } else if (st === "done") {
        for (let i = 0; i < 3; i++) states[i].state = "done";
        states[3].state = "current";
        chipCls = "info";
        chipLabel = TM("plan_stage", "done");
      } else if (st === "running") {
        states[0].state = "done"; states[1].state = "done"; states[2].state = "current";
        chipCls = "info";
        chipLabel = TM("plan_stage", "running");
      } else if (st === "partial") {
        states[0].state = "done"; states[1].state = "done"; states[2].state = "current"; states[2].tone = "warn";
        chipCls = "warn";
        chipLabel = TM("plan_stage", "partial");
      } else if (st === "failed") {
        states[0].state = "done"; states[1].state = "done"; states[2].state = "stopped"; states[2].tone = "bad";
        chipCls = "bad";
        chipLabel = TM("plan_stage", "failed");
        terminal = { cls: "bad", label: TM("plan_stage", "failed") };
      } else if (st === "discarded") {
        states[0].state = "done"; states[1].state = "done";
        chipCls = "";
        chipLabel = TM("plan_stage", "discarded");
        terminal = { cls: "warn", label: TM("plan_stage", "discarded") };
      } else {
        states[0].state = "done"; states[1].state = "done"; states[2].state = "current";
        chipCls = "info";
        chipLabel = String(st || TM("plan_stage", "running"));
      }
    } else if (p.status === "approved") {
      states[0].state = "done"; states[1].state = "current";
      chipCls = "ok";
      chipLabel = TM("plan_stage", "approved");
    } else if (p.status === "rejected") {
      states[0].state = "stopped"; states[0].tone = "bad";
      chipCls = "bad";
      chipLabel = TM("plan_stage", "rejected");
      terminal = { cls: "bad", label: TM("plan_stage", "rejected") };
    } else if (p.status === "stale") {
      if (p.raw_status === "approved") {
        states[0].state = "done"; states[1].state = "stopped"; states[1].tone = "bad";
      } else {
        states[0].state = "stopped"; states[0].tone = "bad";
      }
      chipCls = "bad";
      chipLabel = TM("plan_stage", "stale");
      terminal = { cls: "bad", label: TM("plan_stage", "stale") };
    } else {
      states[0].state = "current";
      chipCls = "warn";
      chipLabel = TM("plan_stage", "pending");
    }
    return { states, chipCls, chipLabel, terminal };
  }

  function renderPlanFlow(info) {
    const stepsHtml = info.states.map((s, idx) => {
      const cls = `pf-step is-${s.state}${s.tone ? ` tone-${s.tone}` : ""}`;
      const mark = s.state === "done" ? "✓"
        : s.state === "current" ? (s.tone === "ok" ? "✓" : String(idx + 1))
        : s.state === "stopped" ? "✕" : String(idx + 1);
      const curAttr = s.state === "current" ? ' aria-current="step"' : "";
      return `<li class="${cls}"${curAttr}><i class="pf-mark" aria-hidden="true">${mark}</i><span>${esc(TM("plan_flow", s.key))}</span></li>`;
    }).join("");
    const termHtml = info.terminal ? `<li class="pf-term ${info.terminal.cls}">${esc(info.terminal.label)}</li>` : "";
    return `<ol class="plan-flow">${stepsHtml}${termHtml}</ol>`;
  }

  function nextBlock(tone, title, inner) {
    return `<div class="next tone-${tone}">${title ? `<div class="next-title">${esc(title)}</div>` : ""}${inner}</div>`;
  }

  // 危险或收尾操作放在次要位置，不与主操作同等突出。
  function discardRow(imp) {
    if (!imp.discard_cmd) return "";
    const adopted = imp.status === "adopted";
    return `<div class="secondary"><p class="next-hint">${esc(adopted ? T("clean_label") : T("discard_label"))}</p>${cmdRow(imp.discard_cmd, adopted ? T("plan_clean_btn") : T("plan_discard_btn"), { quiet: !adopted, wrap: true })}</div>`;
  }

  function renderPlanNextStep(v, p, imp) {
    // 与待办计数共用运行状态。旧记录里可能还留有上轮可用的命令。
    if (!canRunActions(v) || imp?.tamper_warning) return "";
    if (!imp) {
      if (p.status === "pending" || p.status === "draft" || p.status === "stale") {
        if (p.approve_cmd) {
          const lbl = p.status === "stale" ? T("reapprove_cmd") : T("approve_cmd");
          const hasChecks = p.verify_commands?.length || p.metric?.command || p.comparison?.count;
          return nextBlock("warn", T("next_approve_title"), `<p class="next-text">${esc(T(hasChecks ? "next_approve" : "approve_manual"))}</p>${cmdRow(p.approve_cmd, lbl, { primary: true, wrap: true })}`);
        }
        return "";
      }
      if (p.status === "approved") {
        if (p.improve_cmd) {
          return nextBlock("accent", T("next_improve_title"), `<p class="next-text">${esc(T("plan_improve_hint"))}</p>${cmdRow(p.improve_cmd, T("plan_improve_btn"), { primary: true, wrap: true })}`);
        }
        const why = !p.baseline_head ? T("plan_improve_no_git") : T("plan_improve_blocked");
        return nextBlock("muted", T("next_blocked_title"), `<p class="next-text">${esc(why)}</p>`);
      }
      return "";
    }

    const st = imp.status;
    if (imp.action_blocked) {
      return nextBlock("warn", T("next_blocked_title"), `<p class="next-text">${esc(imp.action_blocked)}</p>${discardRow(imp)}`);
    }
    if (st === "running") {
      return nextBlock("accent", T("next_running_title"), `<p class="next-status"><i class="dot st-running" aria-hidden="true"></i>${esc(T("plan_improving_hint"))}</p>`);
    }
    if (st === "partial") {
      const resumeRow = imp.resume_cmd ? cmdRow(imp.resume_cmd, T("plan_resume_btn"), { primary: true, wrap: true }) : "";
      const dRow = discardRow(imp);
      if (!resumeRow && !dRow) return "";
      return nextBlock("warn", T("next_partial_title"), resumeRow + dRow);
    }
    if (st === "done") {
      const adoptRow = imp.adopt_cmd ? `<p class="next-text">${esc(T("plan_adopt_hint"))}</p>${cmdRow(imp.adopt_cmd, T("plan_adopt_btn"), { primary: true, wrap: true })}` : "";
      return nextBlock("ok", T("next_done_title"), adoptRow + discardRow(imp));
    }
    if (st === "adopted") {
      const branch = adoptedBranch(imp);
      const mergedLine = `<p class="next-text done">${esc(T("plan_merged_to", branch))}</p>`;
      if (!imp.worktree_cleaned && imp.discard_cmd) {
        return nextBlock("ok", "", `${mergedLine}<p class="next-hint">${esc(T("plan_uncleaned_note"))}</p>${discardRow(imp)}`);
      }
      return nextBlock("ok", "", `${mergedLine}<p class="next-hint">${esc(T("plan_cleaned_note", branch))}</p>`);
    }
    if (st === "failed") {
      const reason = imp.summary || T("plan_failed_label");
      return nextBlock("bad", T("next_failed_title"), `<p class="next-text fail">${esc(reason)}</p>${discardRow(imp)}`);
    }
    if (st === "discarded") {
      return nextBlock("muted", "", `<p class="next-hint">${esc(T("plan_discarded_note"))}</p>`);
    }
    return "";
  }

  function renderPlanScope(p) {
    const scopeList = Array.isArray(p.allowed_scope) ? p.allowed_scope : [];
    const delList = Array.isArray(p.allow_delete) ? p.allow_delete : [];
    const filesDiff = Array.isArray(p.files) && p.files.length && JSON.stringify(p.files) !== JSON.stringify(scopeList);
    const rows = [];
    if (scopeList.length) {
      rows.push(`<dt>${esc(T("plan_scope_title"))}</dt><dd><div class="files">${scopeList.map((s) => (isScopeDir(s)
        ? `<span><code>${esc(s)}</code><em class="scope-dir-tag">${esc(T("plan_scope_whole_dir"))}</em></span>`
        : `<code>${esc(s)}</code>`)).join("")}</div></dd>`);
    }
    if (delList.length) {
      rows.push(`<dt class="danger-txt">${esc(T("plan_allow_delete"))}</dt><dd><div class="files danger">${delList.map((f) => `<code>${esc(f)}</code>`).join("")}</div></dd>`);
    }
    if (filesDiff) {
      rows.push(`<dt>${esc(T("plan_files_label"))}</dt><dd><div class="files">${p.files.map((f) => `<code>${esc(f)}</code>`).join("")}</div></dd>`);
    }
    return rows.length ? `<dl class="facts">${rows.join("")}</dl>` : "";
  }

  function renderPlanChecks(p) {
    const notes = (p.command_notes && typeof p.command_notes === "object") ? p.command_notes : {};
    const items = [];
    const metric = (p.metric && typeof p.metric === "object") ? p.metric : {};
    if (metric.command) {
      const dirLbl = metric.direction === "min" ? T("plan_metric_min") : T("plan_metric_max");
      const deltaLbl = metric.sampling === "python_timeit_v1" ? T("plan_timeit_delta") : T("plan_metric_delta", metric.min_delta ?? 0);
      items.push({
        kind: "metric", cmd: String(metric.command),
        note: typeof notes.metric === "string" ? notes.metric.trim() : "",
        meta: `<span class="check-meta">${esc(dirLbl)} · ${esc(deltaLbl)}</span>`,
      });
    }
    if (p.comparison_note && p.comparison) {
      items.push({
        kind: "compare", note: p.comparison_note, meta: "", toggle: T("plan_view_inputs"),
        cmd: T("compare_seed") + "\n" + JSON.stringify(p.comparison.seeds || []) + "\n\n" + T("compare_digest") + String(p.comparison.inputs_sha256 || ""),
      });
    }
    const guards = Array.isArray(metric.guards) ? metric.guards : [];
    const gNotes = Array.isArray(notes.guards) ? notes.guards : [];
    guards.forEach((cmd, idx) => items.push({ kind: "guard", cmd: String(cmd), note: typeof gNotes[idx] === "string" ? gNotes[idx].trim() : "", meta: "" }));
    const verifies = Array.isArray(p.verify_commands) ? p.verify_commands : [];
    const vNotes = Array.isArray(notes.verify_commands) ? notes.verify_commands : [];
    verifies.forEach((cmd, idx) => items.push({ kind: "verify", cmd: String(cmd), note: typeof vNotes[idx] === "string" ? vNotes[idx].trim() : "", meta: "" }));

    const foldedCount = items.filter((it) => !!it.note).length;
    const allOpen = items.every((it, idx) => !it.note || S.open[`chk-${p.id}-${idx}`]);
    const toggleAllBtn = foldedCount >= 2
      ? `<span class="spacer"></span><button type="button" class="btn btn-xs quiet" data-act="toggle-cmds">${esc(T(allOpen ? "plan_collapse_all_cmds" : "plan_expand_all_cmds"))}</button>`
      : "";
    const checkRows = items.map((it, idx) => {
      const kind = `<span class="check-kind">${esc(TM("plan_check_kind", it.kind))}</span>`;
      if (it.note) {
        const key = `chk-${p.id}-${idx}`;
        return `<details class="check-item" data-key="${esc(key)}"${S.open[key] ? " open" : ""}>
          <summary class="check-row">${kind}<span class="check-note">${esc(it.note)}</span>${it.meta}<span class="check-toggle">${esc(it.toggle || T("plan_view_cmd"))}</span></summary>
          <pre class="check-cmd"><code>${esc(it.cmd)}</code></pre>
        </details>`;
      }
      return `<div class="check-item expanded">
        <div class="check-row">${kind}${it.meta}</div>
        <pre class="check-cmd"><code>${esc(it.cmd)}</code></pre>
      </div>`;
    }).join("");

    return `<div class="plan-sub plan-checks">
      <div class="plan-subhead"><span>${esc(items.length ? T("plan_checks_title", items.length) : T("plan_checks_none"))}</span>${toggleAllBtn}</div>
      ${p.measurement_note ? `<p class="note warn-txt">${esc(p.measurement_note)}</p>` : ""}
      ${p.comparison?.count ? `<p class="note">${esc(T("plan_compare_caution"))}</p>` : ""}
      ${checkRows ? `<div class="check-list">${checkRows}</div>` : ""}
    </div>`;
  }

  function renderPlanContext(p, showManual) {
    const manualList = showManual && Array.isArray(p.manual_acceptance) ? p.manual_acceptance : [];
    const rows = [];
    if (p.goal) rows.push(`<dt>${esc(T("plan_goal_label"))}</dt><dd>${esc(p.goal)}</dd>`);
    if (p.problem) rows.push(`<dt>${esc(T("q_prob"))}</dt><dd>${esc(p.problem)}</dd>`);
    if (p.expected_gain) rows.push(`<dt>${esc(T("q_gain"))}</dt><dd>${esc(p.expected_gain)}</dd>`);
    if (p.cost) rows.push(`<dt>${esc(T("q_cost"))}</dt><dd>${esc(p.cost)}</dd>`);
    if (p.license_conclusion) rows.push(`<dt>${esc(T("plan_license_label"))}</dt><dd>${esc(p.license_conclusion)}</dd>`);
    if ((p.refs || []).length) rows.push(`<dt>${esc(T("plan_refs"))}</dt><dd><div class="refs flush">${p.refs.map(refLine).join("")}</div></dd>`);
    if (manualList.length) rows.push(`<dt>${esc(T("plan_manual"))}</dt><dd><ul class="plain-list">${manualList.slice(0, 3).map((m) => `<li>${esc(m)}</li>`).join("")}</ul></dd>`);
    if ((p.prohibitions || []).length) rows.push(`<dt>${esc(T("plan_prohibitions"))}</dt><dd>${esc(p.prohibitions.join(lang === "en" ? "; " : "；"))}</dd>`);
    if ((p.stop_conditions || []).length) rows.push(`<dt>${esc(T("plan_stop_label"))}</dt><dd>${esc(p.stop_conditions.join(lang === "en" ? "; " : "；"))}</dd>`);
    return rows.length ? `<dl class="facts">${rows.join("")}</dl>` : "";
  }

  function comparisonCoverage(info) {
    if (!info?.normal_max_lengths) return "";
    const parts = [];
    for (const [kind, label, unit, desc] of [["list", "列表", "项", "list items"], ["str", "文本", "个字符", "characters"]]) {
      const size = info.normal_max_lengths[kind];
      if (Number.isInteger(size) && size >= 0) {
        parts.push(lang === "zh" ? `正常返回的${label}输入最长 ${size} ${unit}` : `Longest successful input: ${size} ${desc}`);
      } else if (Number.isInteger(info.max_lengths?.[kind])) {
        parts.push(lang === "zh" ? `含${label}的输入均抛出异常` : `All calls with a ${kind === "str" ? "string" : "list"} raised exceptions`);
      }
    }
    return parts.length ? `<span class="sub">${esc(parts.join(" · "))}</span>` : "";
  }

  function renderImprovementSection(p, imp, stageInfo) {
    const evBtn = imp.evidence_file
      ? `<button type="button" class="btn btn-xs" data-act="file" data-path="${esc(imp.evidence_file)}" data-title="${esc(`${p.id} · ${T("imp_evidence_title")}`)}">${esc(T("imp_open_evidence"))}</button>`
      : "";
    const tamperBanner = imp.tamper_warning ? notice("bad", "!", T("imp_tamper_title"), imp.summary || "") : "";

    const scope = (imp.scope && typeof imp.scope === "object") ? imp.scope : {};
    const facts = [];
    const linesTxt = typeof scope.lines === "number" ? `<span class="imp-lines">${esc(T("imp_lines", scope.lines))}</span>` : "";
    if (scope.files && typeof scope.files === "object" && !Array.isArray(scope.files)) {
      const entries = Object.entries(scope.files);
      if (entries.length) {
        const list = entries.map(([fp, kind]) => {
          const kCls = kind === "A" ? "ok" : kind === "D" ? "bad" : "info";
          return `<span><em class="diff-k ${kCls}">${esc(TM("imp_file_kind", kind) || kind)}</em><code>${esc(fp)}</code></span>`;
        }).join("");
        facts.push(`<dt>${esc(T("imp_changes"))}</dt><dd><div class="files">${list}</div>${linesTxt}</dd>`);
      }
    } else if (Array.isArray(scope.files) && scope.files.length) {
      facts.push(`<dt>${esc(T("imp_changes"))}</dt><dd><div class="files">${scope.files.map((fp) => `<code>${esc(fp)}</code>`).join("")}</div>${linesTxt}</dd>`);
    } else if (scope.ok === false && scope.reason) {
      facts.push(`<dt>${esc(T("imp_changes"))}</dt><dd class="danger-txt">${esc(scope.reason)}</dd>`);
    }

    // 各轮结果表（有指标时）
    const rounds = Array.isArray(imp.rounds) ? imp.rounds.filter((r) => r && typeof r === "object") : [];
    const hasMetricRounds = !!(p.metric && p.metric.command) || rounds.some((r) => r.metric != null || r.round === 0 || r.pivot || r.fork);
    let roundsHtml = "";
    if (hasMetricRounds && rounds.length) {
      const bodyRows = rounds.map((r) => {
        const isBase = r.round === 0;
        const rLbl = isBase ? T("imp_round_base") : T("imp_round_n", r.round);
        const attemptVal = (typeof r.attempt === "string" && r.attempt.trim()) ? r.attempt : "—";
        const scale = r.metric < .001 ? [1e6, " ns"] : r.metric < 1 ? [1e3, " µs"] : [1, " ms"];
        const metricVal = r.metric == null ? "—" : r.mad_ms != null
          ? (Number(r.metric) * scale[0]).toPrecision(4) + scale[1] : String(r.metric);
        const comparison = r.comparison;
        const compared = comparison?.status === "baseline" ? (lang === "zh" ? "记录原版" : "Baseline") :
          comparison?.status === "matched" ? (lang === "zh" ? "与原版一致" : "Matched") : "";
        const exceptionNote = comparison?.exceptions > 0
          ? (lang === "zh" ? `，其中 ${comparison.exceptions} 组异常只比类型` : ` (${comparison.exceptions} exceptions, type only)`)
          : "";
        const compareNote = compared ? `<span class="sub">${esc(comparison.count)} ${lang === "zh" ? "组" : "cases"} · ${esc(compared + exceptionNote)}</span>` : "";
        const dec = isBase
          ? `<span class="base">${esc(T("imp_round_base"))}</span>`
          : r.kept ? `<span class="kept">${esc(T("imp_kept"))}</span>` : `<span class="reverted">${esc(T("imp_reverted"))}</span>`;
        // 触发轮只提示“下一轮换思路”，真正换了思路的那一轮在“尝试”前标注。
        const pivotTag = r.pivot
          ? `<span class="sub" title="${esc(typeof r.pivot === "string" ? r.pivot : T("imp_pivot_next"))}">→ ${esc(T("imp_pivot_next"))}</span>`
          : r.fork ? `<span class="sub" title="${esc(typeof r.fork === "string" ? r.fork : T("imp_fork_tag"))}">${esc(T("imp_fork_tag"))}</span>` : "";
        const appliedTag = r.pivot_applied === true ? `<span class="pivot-tag">${esc(T("imp_pivot_tag"))}</span>` : "";
        return `<tr>
          <td class="mono col-round">${esc(rLbl)}</td>
          <td class="col-attempt">${appliedTag}${esc(attemptVal)}</td>
          <td class="mono col-metric">${esc(metricVal)}</td>
          <td class="col-decision">${dec}</td>
          <td class="col-reason">${esc(r.reason || "—")}${pivotTag}${compareNote}${comparisonCoverage(comparison)}</td>
        </tr>`;
      }).join("");
      const earlyStop = imp.early_stop_reason || (rounds.find((r) => r.early_stop) || {}).early_stop || "";
      roundsHtml = `<div class="plan-sub">
        <div class="plan-subhead">${esc(T("imp_rounds_title"))}</div>
        <div class="table-wrap"><table class="rounds-table">
          <thead><tr><th>${esc(T("imp_col_round"))}</th><th>${esc(T("imp_col_attempt"))}</th><th>${esc(T("imp_col_metric"))}</th><th>${esc(T("imp_col_decision"))}</th><th>${esc(T("imp_col_reason"))}</th></tr></thead>
          <tbody>${bodyRows}</tbody>
        </table></div>
        ${earlyStop ? `<p class="early-stop-note">${esc(T("imp_early_stop"))}${esc(earlyStop)}</p>` : ""}
      </div>`;
    }

    // 验证与交叉审查
    const ver = mapVerification(imp.verification);
    const rolledBack = imp.status === "failed" && String(imp.verification).startsWith("已回退");
    if (rolledBack) {
      ver.cls = "warn";
      ver.label = lang === "zh" ? imp.verification : "Reverted, no candidate to accept";
    }
    if (p.metric?.sampling === "python_timeit_v1" && String(imp.verification).startsWith("无自动验证")) {
      if (rounds.some((r) => r.kept && r.round > 0 && r.mad_ms != null)) ver.label = T("imp_timing_checked");
      else if (imp.status === "failed") ver.label = T("imp_reverted_nothing");
    }
    const rev = (imp.review && typeof imp.review === "object") ? imp.review : null;
    const revKey = rev && rev.verdict ? String(rev.verdict) : "pending";
    const revCls = revKey === "pass" ? "ok" : revKey === "rework" ? "warn" : revKey === "reject" ? "bad" : "";
    const revLbl = rolledBack && !rev ? T("imp_review_skipped") : TM("imp_review_verdict", revKey);
    const issues = (rev && Array.isArray(rev.issues)) ? rev.issues : [];
    const issuesHtml = rev
      ? (issues.length
        ? `<ul class="review-issues">${issues.map((it) => {
          const sev = mapSeverity(it && it.severity);
          return `<li><span class="sev ${sev.cls}">${esc(sev.label)}</span><span>${esc((it && it.message) || "")}</span></li>`;
        }).join("")}</ul>`
        : `<p class="note">${esc(T("imp_review_none"))}</p>`)
      : "";
    const logBtn = imp.failed_log
      ? ` <button type="button" class="link-btn" data-act="file" data-path="${esc(imp.failed_log)}" data-title="${esc(T("failed_log"))}">${esc(T("failed_log"))}</button>`
      : "";
    facts.push(`<dt>${esc(T("imp_verify_title"))}</dt><dd><span class="verdict-${ver.cls}">${esc(ver.label)}</span>${logBtn}</dd>`);
    facts.push(`<dt>${esc(T("imp_review_title"))}</dt><dd><span class="verdict-${revCls}">${esc(revLbl)}</span>${issuesHtml}</dd>`);

    const manualItems = (Array.isArray(imp.manual_acceptance) && imp.manual_acceptance.length ? imp.manual_acceptance : (p.manual_acceptance || [])).slice(0, 3);
    if (!imp.action_blocked && !rolledBack && manualItems.length) {
      facts.push(`<dt>${esc(T("imp_manual_title"))}</dt><dd><ul class="plain-list">${manualItems.map((m) => `<li>${esc(m)}</li>`).join("")}</ul></dd>`);
    }

    const summary = imp.status === "partial" && / --max-(calls|input-chars) \d+/.test(imp.resume_cmd || "")
      ? T("resume_budget") : imp.summary;

    // 技术细节（仅未清理时显示工作树路径）
    const techLines = [];
    if (!imp.worktree_cleaned && imp.worktree) techLines.push(`<div class="tech-kv"><span>${esc(T("imp_worktree"))}</span><code>${esc(imp.worktree)}</code></div>`);
    else if (imp.worktree_cleaned) techLines.push(`<div class="tech-kv"><span>${esc(T("imp_worktree"))}</span><span class="muted">${esc(T("imp_worktree_cleaned"))}</span></div>`);
    if (imp.adopted_branch) techLines.push(`<div class="tech-kv"><span>${esc(T("imp_adopted_branch"))}</span><code>${esc(imp.adopted_branch)}</code></div>`);
    else if (!imp.worktree_cleaned && imp.branch) techLines.push(`<div class="tech-kv"><span>${esc(T("imp_branch"))}</span><code>${esc(imp.branch)}</code></div>`);
    if (imp.final_commit) techLines.push(`<div class="tech-kv"><span>${esc(T("imp_commit"))}</span><code title="${esc(imp.final_commit)}">${esc(String(imp.final_commit).slice(0, 12))}</code></div>`);
    if (Array.isArray(imp.calls) && imp.elapsed_seconds != null) techLines.push(`<div class="tech-kv"><span>${esc(T("imp_calls"))}</span><span class="muted">${esc(T("imp_calls_stat", imp.calls.length, imp.elapsed_seconds))}</span></div>`);
    const techKey = `tech-${p.id}`;
    const rawKey = `raw-${p.id}`;
    const techFold = `<details class="more" data-key="${esc(techKey)}"${S.open[techKey] ? " open" : ""}>
      <summary>${esc(T("imp_tech_details"))}</summary>
      <div class="more-body">
        ${techLines.join("")}
        <details class="more" data-key="${esc(rawKey)}"${S.open[rawKey] ? " open" : ""}>
          <summary>${esc(T("imp_raw_data"))}</summary>
          <div class="more-body"><pre class="doc-pre">${esc(JSON.stringify(imp, null, 2))}</pre></div>
        </details>
      </div>
    </details>`;

    return `<section class="imp">
      <div class="imp-head"><h4>${esc(T("imp_title"))}</h4><span class="stage tone-${stageInfo.chipCls}"><i class="dot" aria-hidden="true"></i>${esc(stageInfo.chipLabel)}</span><span class="spacer"></span>${evBtn}</div>
      ${tamperBanner}
      ${summary && !imp.action_blocked && !imp.tamper_warning && !["adopted", "failed"].includes(imp.status) ? `<p class="imp-summary">${esc(summary)}</p>` : ""}
      ${facts.length ? `<dl class="facts">${facts.join("")}</dl>` : ""}
      ${roundsHtml}
      ${techFold}
    </section>`;
  }

  // 桌面试改的状态换成流程条能识别的改进状态。
  function fixAsImprovement(fix) {
    const status = { running: "running", cancelling: "running", ready: "done", applied: "adopted", rolled_back: "discarded", discarded: "discarded", failed: "failed", cancelled: "discarded" }[fix.status];
    return status ? { status, worktree_cleaned: true } : null;
  }

  function renderPlansTab(v) {
    const plans = planQueue(v).sort((a, b) => a.rank - b.rank);
    if (!plans.length) {
      return `<div class="empty-state"><h3>${esc(T("plan_empty_title"))}</h3><p>${esc(T("plan_empty_body"))}</p></div>`;
    }
    return `<div class="list">${plans.map(({ p, imp, fix }) => {
      const stageInfo = planStageInfo(p, fix ? fixAsImprovement(fix) : imp);
      if (fix) stageInfo.chipLabel = desk.stageLabel(fix);
      if (fix && stageInfo.terminal) stageInfo.terminal.label = stageInfo.chipLabel;
      const meta = [];
      if (p.patrol_change_id) meta.push(`<span>${esc(T("plan_source_patrol", p.patrol_change_id))}</span>`);
      else if (p.candidate_id) meta.push(`<span>${esc(T("plan_source_cand", p.candidate_id))}</span>`);
      if (p.decided_at) meta.push(`<span>${esc(mdhm(p.decided_at))}</span>`);
      else if (p.created) meta.push(`<span>${esc(mdhm(p.created))}</span>`);
      meta.push(p.baseline_head ? `<span>${esc(T("plan_baseline"))} <code title="${esc(p.baseline_head)}">${esc(String(p.baseline_head).slice(0, 10))}</code></span>` : `<span>${esc(T("plan_no_baseline"))}</span>`);
      if (p.content_digest) meta.push(`<span>${esc(T("plan_digest"))} <code title="${esc(p.content_digest)}">${esc(p.content_digest.slice(0, 12))}</code></span>`);
      if (p.md_file) meta.push(`<span><button type="button" class="link-btn" data-act="file" data-path="${esc(p.md_file)}" data-title="${esc(p.id)}">${esc(T("view_plan_md"))}</button></span>`);
      const staleHead = p.approve_cmd ? T("plan_stale") : T("plan_stale_unapprovable");
      const staleBanner = !imp && !fix && p.status === "stale" ? notice("bad", "!", staleHead, p.stale_reason || "") : "";
      const rejectedBanner = !imp && p.status === "rejected" ? notice("warn", "✕", T("plan_rejected_note"), p.reject_reason || "") : "";
      const nextStepHtml = fix ? desk.fixHtml(fix) + desk.resultHtml(fix, p.manual_acceptance || []) : renderPlanNextStep(v, p, imp);
      // 窗口里已经列出改动和检查，逐轮记录放进折叠区。
      const recordKey = `record-${p.id}`;
      const impHtml = !imp ? "" : !fix ? renderImprovementSection(p, imp, stageInfo)
        : fix.status === "running" ? "" : `<details class="more" data-key="${esc(recordKey)}"${S.open[recordKey] ? " open" : ""}><summary>${esc(T("imp_title"))}</summary><div class="more-body">${renderImprovementSection(p, imp, stageInfo)}</div></details>`;
      const bodyHtml = `${renderPlanScope(p)}${renderPlanChecks(p)}${renderPlanContext(p, !imp && !fix?.result)}`;
      const moreKey = `plan-more-${p.id}`;
      const planBodyHtml = (fix ? fix.status !== "prepared" : imp || p.status === "rejected")
        ? `<details class="more" data-key="${esc(moreKey)}"${S.open[moreKey] ? " open" : ""}><summary>${esc(T("plan_more_details"))}</summary><div class="more-body">${bodyHtml}</div></details>`
        : bodyHtml;
      const rejectRow = (!imp && !fix && canRunActions(v) && p.reject_cmd && p.status !== "rejected")
        ? `<div class="plan-reject"><p class="next-hint">${esc(T("reject_label"))}</p>${cmdRow(p.reject_cmd, T("reject_cmd"), { quiet: true, wrap: true })}</div>`
        : "";
      return `<article class="plan" data-key="plan-${esc(p.id)}">
        <header class="plan-head">
          <div class="plan-title"><span class="sg-id mono">${esc(p.id)}</span><h3>${esc(p.title)}</h3><span class="stage tone-${stageInfo.chipCls}"><i class="dot" aria-hidden="true"></i>${esc(stageInfo.chipLabel)}</span></div>
          <div class="plan-meta">${meta.join("")}</div>
        </header>
        ${fix ? "" : renderPlanFlow(stageInfo)}
        ${staleBanner}${rejectedBanner}
        ${nextStepHtml}
        ${impHtml}
        ${planBodyHtml}
        ${rejectRow}
      </article>`;
    }).join("")}</div>`;
  }

  // ---------- 完整报告 ----------
  function renderReportTab(v) {
    const text = (v.report || {}).markdown || "";
    if (!text) {
      if (v.patrol && v.patrol.patrol_md) {
        return `<div class="empty-state"><h3>${esc(T("view_patrol_md"))}</h3><p>${esc(T("patrol_actions_note"))}</p><button type="button" class="btn" data-act="file" data-path="${esc(v.patrol.patrol_md)}" data-title="patrol.md">${esc(T("view_patrol_md"))}</button></div>`;
      }
      return `<div class="empty-state"><p>${esc(T("report_empty"))}</p></div>`;
    }
    return `<div class="doc"><div class="md">${md(text, verifiedUrlSet(v))}</div></div>`;
  }

  // ---------- 概况 ----------
  function collectRisks(v) {
    const risks = [];
    const seen = new Set();
    const push = (bad, who, name, text) => {
      const key = `${who}|${name}|${text}`;
      if (!seen.has(key)) { seen.add(key); risks.push({ bad, who, name, text }); }
    };
    const scanRef = (who, ref) => {
      if (!ref) return;
      if (ref.license_level === "danger") push(true, who, ref.name || T("ref_default"), ref.license_risk || T("risk_gpl"));
      else if (ref.archived || ref.maintenance_level === "danger") push(false, who, ref.name || T("ref_default"), ref.maintenance_risk || T("risk_maint"));
    };
    for (const item of ((v.report || {}).items || [])) for (const ref of (item.refs || [])) scanRef(item.id, ref);
    for (const ch of ((v.patrol || {}).changes || [])) scanRef(ch.id || T("kind_patrol"), ch.ref);
    for (const pl of (v.plans || [])) for (const ref of (pl.refs || [])) scanRef(pl.id, ref);
    return risks;
  }

  function renderOverview(v) {
    const p = v.profile || {};
    const git = p.git || {};
    const coverage = p.excerpt_coverage;
    const usage = v.state?.model_usage;
    const dirtyLabel = git.dirty === true ? T("dirty_yes") : git.dirty === false ? T("dirty_no") : T("dirty_unk");
    const langs = Object.entries(p.languages || {}).sort((a, b) => (b[1].lines || 0) - (a[1].lines || 0));
    const totalLines = langs.reduce((s, [, d]) => s + (Number(d.lines) || 0), 0) || 1;
    const color = (i) => `var(${LANG_VARS[Math.min(i, LANG_VARS.length - 1)]})`;
    const langHtml = langs.length ? `<div class="lang-bar" aria-hidden="true">${langs.map(([, d], i) => `<i style="width:${Math.max(1, ((d.lines || 0) / totalLines) * 100).toFixed(1)}%;background:${color(i)}"></i>`).join("")}</div>
      <div class="legend">${langs.slice(0, 8).map(([k, d], i) => `<span><i style="background:${color(i)}" aria-hidden="true"></i>${esc(k)} <small>${esc(d.lines || 0)}</small></span>`).join("")}</div>` : `<p class="note">—</p>`;
    const risks = collectRisks(v);
    const riskHtml = risks.length
      ? `<div class="risk-list">${risks.slice(0, 12).map((rk) => `<div class="risk-item ${rk.bad ? "" : "warn"}"><span><span class="mono muted">${esc(rk.who)}</span> · <b>${esc(rk.name)}</b>：${esc(rk.text)}</span></div>`).join("")}</div>`
      : `<p class="note">${esc(T("no_risks"))}</p>`;
    const fileEntries = [
      ["report_md", "report.md"], ["patrol_md", "patrol.md"], ["patrol_json", "patrol.json"],
      ["patrol_checkpoint_json", "patrol_checkpoint.json"], ["plan_approvals_json", "plan_approvals.json"],
      ["events_jsonl", "events.jsonl"], ["log_txt", "log.txt"], ["queries_json", "queries.json"], ["state_json", "state.json"],
    ].filter(([k]) => (v.files || {})[k]);
    const filesHtml = fileEntries.map(([k, lbl]) => `<button type="button" class="file-btn" data-act="file" data-path="${esc(v.files[k])}" data-title="${esc(lbl)}"><span class="mono">${esc(lbl)}</span><span class="muted">${esc(T("d_file"))}</span></button>`).join("");
    const kv = (k, val, mono) => `<dt>${esc(T(k))}</dt><dd${mono ? ' class="mono"' : ""}>${esc(val)}</dd>`;
    return `<div class="ov-grid">
      <section class="section">
        <div class="sec-head"><h2>${esc(T("ov_project"))}</h2></div>
        ${v.target ? `<div class="path-row"><code>${esc(v.target)}</code><button type="button" class="btn btn-xs" data-act="copy-text" data-copy="${esc(v.target)}">${esc(T("copy_text"))}</button></div>` : ""}
        <dl class="kv-table spaced">
          ${kv("f_license", p.license || T("unknown"))}
          ${kv("f_git", git.head ? String(git.head).slice(0, 10) : T("git_none"), !!git.head)}
          ${kv("f_dirty", dirtyLabel)}
        </dl>
      </section>
      <section class="section">
        <div class="sec-head"><h2>${esc(T("ov_scale"))}</h2></div>
        <dl class="kv-table">
          ${kv("f_files", p.files ?? "—")}
          ${kv("f_lines", p.lines ?? "—")}
          ${coverage ? kv("f_excerpts", `${coverage.files}/${coverage.total}`) : ""}
          ${coverage?.indexed_only ? kv("f_paths_only", coverage.indexed_only) : ""}
          ${usage ? kv("f_calls", usage.calls) + kv("f_chars", usage.input_chars) : ""}
        </dl>
      </section>
      <section class="section"><div class="sec-head"><h2>${esc(T("ov_lang"))}</h2></div>${langHtml}</section>
      <section class="section"><div class="sec-head"><h2>${esc(T("ov_risks"))}</h2>${risks.length ? `<span class="n">${risks.length}</span>` : ""}</div>${riskHtml}</section>
      ${filesHtml ? `<section class="section"><div class="sec-head"><h2>${esc(T("ov_files"))}</h2></div><div class="file-list">${filesHtml}</div></section>` : ""}
    </div>`;
  }

  // ---------- 视图与状态保留 ----------
  // 重绘前记下滚动位置、展开状态和焦点，重绘后恢复，避免自动刷新或切换语言打断阅读。
  function focusKey(el) {
    if (!el || !el.dataset) return null;
    const d = el.dataset;
    if (d.act) return { act: d.act, origin: d.origin || "", id: d.id || "", tab: d.tab || "", path: d.path || "", copy: d.copy || "" };
    return null;
  }
  function findByKey(key, root) {
    if (!key || !root || !root.querySelector) return null;
    let sel = `[data-act="${attrEsc(key.act)}"]`;
    if (key.origin) sel += `[data-origin="${attrEsc(key.origin)}"]`;
    if (key.id) sel += `[data-id="${attrEsc(key.id)}"]`;
    if (key.tab) sel += `[data-tab="${attrEsc(key.tab)}"]`;
    if (key.path) sel += `[data-path="${attrEsc(key.path)}"]`;
    if (key.copy) sel += `[data-copy="${attrEsc(key.copy)}"]`;
    try { return root.querySelector(sel); } catch { return null; }
  }
  function captureUi() {
    const sc = $("#scroller");
    const view = $("#view");
    for (const el of (view && view.querySelectorAll ? [...view.querySelectorAll("details[data-key]")] : [])) S.open[el.dataset.key] = el.open;
    const active = document.activeElement;
    const inPage = active && sc && sc.contains && sc.contains(active);
    return { top: sc ? sc.scrollTop : 0, focus: inPage ? focusKey(active) : null };
  }
  function restoreUi(snap) {
    const sc = $("#scroller");
    if (sc && typeof snap.top === "number") sc.scrollTop = snap.top;
    if (snap.focus) {
      const el = findByKey(snap.focus, sc);
      if (el && el.focus) el.focus({ preventScroll: true });
    }
  }

  // ---------- 热场与底栏 ----------
  function renderField(v) {
    const item = v && S.tab === "actions" ? currentItem(v) : null;
    const fix = item && desk?.fixOf(v.id, item.id);
    const mode = !v ? "home" : S.tab !== "actions" ? "archive" : v.status === "running" && !v.report ? "scan" : fix ? "work" : item ? "focus" : "archive";
    const app = $("#app");
    if (app) app.dataset.mode = mode;
    const list = v ? queueItems(v) : [];
    const spots = list.map((x) => {
      const f = desk?.fixOf(v.id, x.id);
      return { id: x.id, loc: (x.locations || [])[0], level: (x.impact || {}).level, active: x === item, cool: f?.status === "applied", busy: f?.status === "running" || f?.status === "cancelling", label: f ? desk.stageLabel(f) : "", title: x.title };
    });
    const outline = v?.profile?.outline || null;
    const progress = mode === "scan" ? S.pct : null;
    const sig = JSON.stringify([v?.id, spots, progress, mode, theme, lang]);
    if (sig === S.fieldSig && outline === S.fieldOutline) return;
    S.fieldOutline = outline;
    S.fieldSig = sig;
    const back = document.activeElement?.dataset?.act === "focus" ? focusKey(document.activeElement) : null;
    setHTML("#marks", spots.map((s, i) => `<button type="button" class="mark lv-${esc(s.level || "none")}${s.active ? " on" : ""}${s.cool ? " cool" : ""}" data-spot="${esc(s.id)}" data-act="focus" data-id="${esc(s.id)}"${s.active ? ' aria-current="true"' : ""} title="${esc(s.title)}${s.loc ? `\n${esc(s.loc)}` : ""}"><b>${i + 1}</b><span>${esc(s.label || s.title)}</span></button>`).join(""));
    if (back) findByKey(back, $("#marks"))?.focus?.({ preventScroll: true });
    heat?.set({ outline, spots, theme, progress, idle: mode === "home" });
  }

  function renderDock(v) {
    const el = $("#dock");
    if (!el) return;
    const list = v && S.tab === "actions" ? queueItems(v) : [];
    const item = list.length ? currentItem(v) : null;
    const act = item && desk ? desk.dock(item, v) : { say: "", acts: "" };
    const i = list.indexOf(item);
    const step = (to, label, icon) => `<button type="button" class="icon-btn" data-act="focus" data-origin="${label}" data-id="${esc(list[to]?.id || "")}"${list[to] ? "" : " disabled"} title="${esc(T(label))}" aria-label="${esc(T(label))}">${icon}</button>`;
    const html = !item ? "" : `<div class="dock-nav">${step(i - 1, "prev_item", ICON.left)}<span><b>${i + 1}</b> / ${list.length}</span>${step(i + 1, "next_item", ICON.right)}</div>
      <div class="dock-say">${act.say}</div><div class="dock-acts">${act.acts}</div>`;
    if (html === S.dockSig) return;
    S.dockSig = html;
    const back = el.contains?.(document.activeElement) ? focusKey(document.activeElement) : null;
    el.innerHTML = html;
    el.hidden = !html;
    desk?.ticktock();
    if (back) (findByKey(back, el) || $(".primary", el))?.focus?.({ preventScroll: true });
  }

  function focusItem(id) {
    const v = S.view;
    if (!v || !queueItems(v).some((x) => x.id === id)) return;
    const ids = queueItems(v).map((x) => x.id);
    const same = S.tab === "actions" && currentItem(v).id === id;
    const forward = ids.indexOf(id) >= ids.indexOf(currentItem(v).id);
    const go = () => {
      S.item = id;
      if (S.tab !== "actions") { S.tab = "actions"; S.explicitTab = true; setHash(); }
      renderAll();
      const sc = $("#scroller"); if (sc) sc.scrollTop = 0;
    };
    if (same) return;
    if (!document.startViewTransition || reduced()) { go(); return; }
    document.documentElement.dataset.dir = forward ? "next" : "prev";
    document.startViewTransition(go);
  }

  function renderViewBody(v) {
    if (S.tab === "actions") return renderActionsTab(v);
    if (S.tab === "progress") return renderProgressTab(v);
    if (S.tab === "competitors") return renderCompetitorsTab(v);
    if (S.tab === "patrol") return renderPatrolTab(v);
    if (S.tab === "plans") return renderPlansTab(v);
    if (S.tab === "report") return renderReportTab(v);
    if (S.tab === "overview") return renderOverview(v);
    return renderActionsTab(v);
  }

  function renderView() {
    const v = S.view;
    if (!v) return renderEmpty();
    const view = setHTML("#view", renderViewBody(v));
    if (S.tab === "report" && view) {
      $$(".md details", view).forEach((el, i) => {
        el.dataset.key = "report-" + i;
        el.open = !!S.open[el.dataset.key];
      });
    }
  }

  function renderEmpty() {
    for (const id of ["#head", "#stepper", "#banner", "#tabs"]) setHTML(id, "");
    renderField(null); renderDock(null);
    let heading = T("no_runs");
    let msg = T("no_runs_tip");
    let extra = cmdRow(T("no_runs_cmd"), T("copy"));
    document.title = "optiscout";
    if (desk && !S.current && !S.missingRequested && !S.loadError) {
      const home = desk.home();
      if (home) setHTML("#view", home);
      return;
    }
    if (S.current && !S.loadError) {
      heading = T("loading");
      msg = extra = "";
    } else if (S.missingRequested) {
      heading = T("run_not_found");
      msg = T("run_not_found_tip", S.missingRequested);
      extra = "";
    } else if (S.loadError) {
      heading = T("load_fail_title");
      msg = `${T("load_fail")}：${S.loadError}`;
      extra = "";
    }
    setHTML("#view", `<div class="empty"><div class="empty-box">
      <img src="/static/icon.svg" alt="" width="32" height="32">
      <h2>${esc(heading)}</h2>
      <p>${esc(msg)}</p>
      ${extra}
    </div></div>`);
  }

  function renderAll() {
    if (!S.view) { closeDrawer(); renderEmpty(); return; }
    // 报告失效或原候选已不存在时关闭旧抽屉；若仍在且运行状态/警报变化则立刻重绘抽屉，清除失效的操作
    if (S.drawer && S.drawer.kind === "item") {
      const items = (S.view.report && S.view.report.items) || [];
      if (!S.view.report || !items.some((x) => x.id === S.drawer.itemId)) closeDrawer();
      else openItemDrawer(S.drawer.itemId, S.drawer.active, true);
    }
    const snap = captureUi();
    renderHead(S.view);
    renderStepper(S.view);
    renderBanner(S.view);
    renderTabs(S.view);
    renderView();
    renderField(S.view); renderDock(S.view);
    restoreUi(snap);
  }

  function switchTab(tab, opt = {}) {
    if (!S.view) return;
    captureUi();
    S.tab = tab; S.explicitTab = true; setHash();
    renderTabs(S.view); renderBanner(S.view); renderView(); renderField(S.view); renderDock(S.view);
    const sc = $("#scroller");
    const tabs = $("#tabs");
    if (sc && opt.keepTop !== true) sc.scrollTop = 0;
    if (opt.review) $("#view .plan")?.scrollIntoView?.({ block: "start" });
    const btn = findByKey({ act: "tab", tab }, tabs);
    if (opt.focus && btn && btn.focus) btn.focus({ preventScroll: true });
    if (btn && tabs && tabs.scrollWidth > tabs.clientWidth) {
      if (btn.offsetLeft < tabs.scrollLeft) tabs.scrollLeft = btn.offsetLeft;
      else if (btn.offsetLeft + btn.offsetWidth > tabs.scrollLeft + tabs.clientWidth) {
        tabs.scrollLeft = btn.offsetLeft + btn.offsetWidth - tabs.clientWidth;
      }
    }
  }

  // ---------- 抽屉 ----------
  function openDrawer(spec, active, meta = {}) {
    const wasOpen = !!S.drawer;
    if (!wasOpen && !meta.refresh) {
      S.drawerReturn = meta.returnKey || focusKey(document.activeElement);
    }
    S.drawer = { spec, active: active || spec.tabs[0].id, ...meta };
    const scrim = $("#scrim"); if (scrim) scrim.hidden = false;
    const dr = $("#drawer");
    if (dr) { dr.classList.add("open"); dr.setAttribute("aria-hidden", "false"); }
    renderDrawer(!meta.refresh);
  }
  function closeDrawer() {
    if (!S.drawer) return;
    S.drawer = null; S.drawerSeq++;
    const scrim = $("#scrim"); if (scrim) scrim.hidden = true;
    const dr = $("#drawer");
    if (dr) dr.classList.remove("open");
    // 关闭后把焦点还给打开它的元素（列表可能已重绘，按数据属性重新定位）
    const back = S.drawerReturn;
    S.drawerReturn = null;
    if (back) {
      const el = findByKey(back, document);
      if (el && el.focus) el.focus({ preventScroll: true });
    }
    if (dr) dr.setAttribute("aria-hidden", "true");
    setHTML("#drawerBody", "");
  }
  async function renderDrawer(moveFocus) {
    const d = S.drawer; if (!d) return;
    const { spec } = d;
    const bodyEl = $("#drawerBody");
    const keepTop = bodyEl && !moveFocus ? bodyEl.scrollTop : 0;
    const focus = !moveFocus && focusKey(document.activeElement);
    setHTML("#drawerHead", `<div class="t"><h2 id="drawerTitle">${spec.idHtml || ""}${esc(spec.title)}</h2>${spec.sub ? `<small>${esc(spec.sub)}</small>` : ""}</div><button type="button" class="icon-btn" data-act="close" aria-label="${esc(T("close"))}" title="${esc(T("close"))}">${ICON.close}</button>`);
    setHTML("#drawerTabs", spec.tabs.length > 1 ? spec.tabs.map((t) => `<button type="button" role="tab" class="tab ${t.id === d.active ? "on" : ""}" aria-selected="${t.id === d.active}" data-act="dtab" data-id="${esc(t.id)}">${esc(t.label)}</button>`).join("") : "");
    if (moveFocus) $("#drawerHead [data-act=\"close\"]")?.focus?.();
    else if (focus?.act === "dtab" || focus?.act === "close") {
      findByKey(focus, $("#drawer"))?.focus?.({ preventScroll: true });
    }
    const tab = spec.tabs.find((t) => t.id === d.active) || spec.tabs[0];
    if (!bodyEl) return;
    if (tab.html !== undefined) {
      bodyEl.innerHTML = tab.html;
      bodyEl.scrollTop = keepTop;
      if (focus?.copy) {
        const back = findByKey(focus, bodyEl) || $("#drawerHead [data-act='close']");
        back?.focus?.({ preventScroll: true });
      }
      return;
    }
    if (tab.json !== undefined) {
      bodyEl.innerHTML = `<pre class="doc-pre">${esc(JSON.stringify(tab.json, null, 2))}</pre>`;
      bodyEl.scrollTop = keepTop;
      return;
    }
    if (tab.path) {
      const seq = ++S.drawerSeq;
      bodyEl.innerHTML = `<p class="note">${esc(T("loading"))}</p>`;
      try {
        const f = await api(`/api/file?id=${enc(S.current)}&path=${enc(tab.path)}&tail=300000`);
        if (seq !== S.drawerSeq) return;
        const note = f.truncated ? `<p class="note sec-note">${esc(T("truncated"))}</p>` : "";
        bodyEl.innerHTML = note + (tab.path.endsWith(".md") ? `<div class="md">${md(f.text, verifiedUrlSet(S.view))}</div>` : `<pre class="doc-pre">${esc(f.text)}</pre>`);
      } catch (e) {
        if (seq !== S.drawerSeq) return;
        bodyEl.innerHTML = `<p class="note">${esc(T("load_fail"))}：${esc(e.message)}</p>`;
      }
    }
  }

  function refCard(r) {
    const facts = [];
    const fact = (k, val, raw) => { if (val) facts.push(`<dt>${esc(T(k))}</dt><dd>${raw ? val : esc(val)}</dd>`); };
    const licCls = r.license_level === "danger" ? "danger-txt" : r.license_level === "warn" ? "warn-txt" : "";
    fact("ref_license", `<span class="${licCls}">${esc(r.license || T("unknown"))}</span>${r.license_risk ? ` — ${esc(r.license_risk)}` : ""}`, true);
    fact("ref_maint", `${r.archived ? `<span class="warn-txt">${esc(T("archived"))}</span> · ` : ""}${esc(r.maintenance_risk || T("unknown"))}`, true);
    if (r.version || r.kind !== "stdlib") fact("ref_version", r.version ? `<code>${esc(r.version)}</code>` : esc(T("unknown")), true);
    if (r.last_update || r.kind !== "stdlib") fact("ref_updated", r.last_update ? String(r.last_update).slice(0, 10) : T("unknown"));
    if (r.stars != null) fact("ref_stars", String(r.stars));
    if (r.pinned_sha) fact("ref_sha", `<code>${esc(r.pinned_sha)}</code>`, true);
    return `<div class="ref-card"><h4>${refLinkHtml(r)}${r.kind ? `<small>${esc(TM("ref_kind", r.kind))}</small>` : ""}</h4>
      ${r.why_relevant ? `<p>${esc(r.why_relevant)}</p>` : ""}
      <dl class="facts">${facts.join("")}</dl></div>`;
  }

  function openItemDrawer(cid, activeTab = "overview", refresh = false, returnKey = null) {
    const item = (((S.view || {}).report || {}).items || []).find((x) => x.id === cid);
    if (!item) return;
    const canPlan = canPlanItem(S.view, item);
    const evidence = typeof item.evidence === "string" ? item.evidence
      : item.evidence == null ? "" : JSON.stringify(item.evidence, null, 2);
    const evHtml = item.evidence_redacted_type
      ? `<p class="masked">${esc(T("secret_masked", item.evidence_redacted_type))}</p>`
      : evidence
        ? `<div class="evidence"><pre tabindex="0"><code>${esc(evidence)}</code></pre><button type="button" class="btn btn-xs" data-act="copy-text" data-copy="${esc(evidence)}">${esc(T("copy_text"))}</button></div>`
        : `<p class="note">${esc(T("evidence_none"))}</p>`;
    const locs = (item.locations || []).map(String).filter(Boolean);
    const sec = (k, inner) => `<section class="d-sec"><h3>${esc(T(k))}</h3>${inner}</section>`;
    const lib = libRef(item);
    const overview = [
      item.reason ? sec("d_reason", `<p>${esc(item.reason)}</p>`) : "",
      sec("d_loc", locs.length ? `<div class="loc-list">${locs.map((l) => `<code>${esc(l)}</code>`).join("")}</div>` : `<p class="note">${esc(T("tbd"))}</p>`),
      sec("d_evidence", evHtml),
      sec("d_judge", qaHtml(item) + (lib ? `<p class="sg-lib">${esc(T("q_alt"))}：<b>${refLinkHtml(lib)}</b></p>` : "") + warnLines(item) +
        `<p class="note spaced">${esc(T("impact"))} ${esc(levelText((item.impact || {}).level))}${item.impact?.reason ? `（${esc(item.impact.reason)}）` : ""} · ${esc(T("effort"))} ${esc(levelText(item.effort))} · ${esc(T("risk"))} ${esc(levelText(item.risk))}</p>`),
      sec("d_verify", `<p>${esc(item.verify || T("tbd"))}</p>`),
      (item.issues || []).length ? sec("d_issues", `<ul class="plain-list">${item.issues.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`) : "",
      sec("d_refs", (item.refs || []).length ? item.refs.map(refCard).join("") : `<p class="note">${esc(T("d_no_refs"))}</p>`),
      !desk && canPlan ? sec("d_plan", cmdRow(item.next_cmd, T("copy_plan"), { primary: true, wrap: true }) + `<p class="cmd-hint">${esc(T("resume_hint"))}</p>`) : "",
    ].join("");
    openDrawer({
      title: item.title,
      idHtml: `<span class="sg-id mono">${esc(item.id)}</span>`,
      sub: [categoryName(item), TM("verdict", item.verdict) || item.verdict_label].filter(Boolean).join(" · "),
      tabs: [
        { id: "overview", label: T("d_overview"), html: overview },
        { id: "raw", label: T("d_raw"), json: item },
      ],
    }, activeTab === "refs" ? "overview" : activeTab, { kind: "item", itemId: cid, refresh, returnKey });
  }

  // ---------- 状态与轮询 ----------
  function setConn(ok, relabel) {
    if (!relabel) S.fails = ok ? 0 : S.fails + 1;
    S.conn = ok;
    const el = $("#conn");
    if (!el) return;
    el.classList.toggle("lost", !ok);
    const span = el.querySelector("span");
    if (span) span.textContent = ok ? T("conn_ok") : S.fails >= 3 ? T("server_gone") : T("conn_lost");
  }
  function setHash() {
    const id = S.current || S.missingRequested;
    let h = id ? `#run=${enc(id)}` : "#";
    if (S.current && S.tab !== "actions") h += `&tab=${enc(S.tab)}`;
    history.replaceState(null, "", h);
  }
  function setSidebarOpen(open) {
    const sb = $("#sidebar");
    const sc = $("#sideScrim");
    if (sb) sb.classList.toggle("open", open);
    if (sc) sc.hidden = !open;
    $$("[data-side-btn]").forEach((el) => el.setAttribute("aria-expanded", String(!!open)));
    if (open) $("#q")?.focus?.();
  }
  function selectRun(id, tab) {
    setSidebarOpen(false);
    S.requestedRun = "";
    S.missingRequested = "";
    if (S.current !== id) {
      closeDrawer();
      Object.assign(S, { current: id, view: null, stamp: "", sig: "", tab: tab || "actions", explicitTab: !!tab, loadError: "", open: {}, item: "", pct: 0 });
      renderEmpty();
      const sc = $("#scroller"); if (sc) sc.scrollTop = 0;
    }
    setHash();
    renderSidebar();
    pollRun("switch");
  }

  let runsBusy = false, runsAgain = false;
  async function pollRuns() {
    if (runsBusy) { runsAgain = true; return; }
    runsBusy = true;
    try {
      const d = await api(S.runsStamp ? "/api/runs?stamp=" + enc(S.runsStamp) : "/api/runs");
      if (!d.unchanged) {
        S.runs = d.runs || [];
        S.projects = d.projects || [];
        S.runsStamp = d.stamp || "";
      }
      setConn(true);
      // 外部跳转和桌面任务可能指向列表里已有的记录，即使列表未变也要处理。
      if (d.unchanged && !pendingRun && (!S.requestedRun || S.requestedRun === S.missingRequested)) return;
      if (pendingRun && S.runs.some(r => r.id === pendingRun.id)) {
        const { id, tab } = pendingRun;
        pendingRun = null;
        S.filter = S.projFilter = $("#q").value = "";
        selectRun(id, tab);
        return;
      }
      // 正在看的记录被移走或暂时读不到时，保留原选择，不自动展示另一个项目的操作。
      if (S.current && !S.requestedRun && !S.runs.some(r => r.id === S.current)) {
        S.requestedRun = S.current;
      }
      if (S.requestedRun) {
        if (S.runs.some((r) => r.id === S.requestedRun)) {
          const hit = S.requestedRun;
          S.requestedRun = "";
          S.missingRequested = "";
          selectRun(hit, S.explicitTab ? S.tab : "");
          return;
        }
        // 指定了 #run= 但当前记录目录中不存在：明确提示，绝不静默切换到其他项目
        closeDrawer();
        S.missingRequested = S.requestedRun;
        S.current = ""; S.view = null; S.stamp = ""; S.sig = "";
        renderSidebar(); renderEmpty();
        return;
      }
      if (!S.current) {
        const pick = S.runs.find((r) => r.status === "running") || S.runs[0];
        if (pick) { selectRun(pick.id); return; }
        closeDrawer();
        S.current = ""; S.view = null; S.stamp = ""; S.sig = ""; setHash(); renderEmpty();
      }
      renderSidebar();
    } catch (e) { if (!e.http) setConn(false); } finally {
      runsBusy = false;
      if (runsAgain) { runsAgain = false; pollRuns(); }
    }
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
      const isFirstView = !S.view;
      S.view = d; S.stamp = d.stamp; S.sig = sig; S.loadError = "";
      if (desk && isFirstView && !S.explicitTab && d.dry && d.kind !== "patrol") {
        S.tab = "overview";
        setHash();
      }
      if (isFirstView && !S.explicitTab && d.kind === "patrol" && !d.report) {
        S.tab = "patrol";
        setHash();
      }
      renderAll();
    } catch (e) {
      if (stale()) return;
      // 已无法确认当前结果，立即撤下旧操作。清空签名，恢复时强制读取完整记录。
      Object.assign(S, { view: null, stamp: "", sig: "", loadError: e.message || T("load_fail") });
      if (!e.http) setConn(false);
      renderAll();
    } finally { if (my === S.reqId) S.polling = false; }
  }

  function applyTheme() {
    document.documentElement.dataset.theme = theme;
    $$("[data-theme-btn]").forEach((el) => {
      el.innerHTML = theme === "dark" ? ICON.sun : ICON.moon;
      const label = theme === "dark" ? T("theme_to_light") : T("theme_to_dark");
      el.title = label;
      el.setAttribute("aria-label", label);
    });
  }
  function applyI18n() {
    desk?.relabel();
    document.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
    $$("[data-i18n]").forEach((el) => { el.textContent = T(el.dataset.i18n); });
    $$("[data-i18n-ph]").forEach((el) => { el.placeholder = T(el.dataset.i18nPh); });
    $$("[data-i18n-aria]").forEach((el) => { el.setAttribute("aria-label", T(el.dataset.i18nAria)); });
    $$("[data-lang-btn]").forEach((el) => {
      el.textContent = lang === "zh" ? "EN" : "中";
      const label = lang === "zh" ? T("lang_to_en") : T("lang_to_zh");
      el.title = label;
      el.setAttribute("aria-label", label);
    });
    $$("[data-side-btn]").forEach((el) => {
      const label = T("toggle_sidebar");
      el.title = label;
      el.setAttribute("aria-label", label);
    });
    setConn(S.conn, true);
  }

  function copyToClipboard(btn, txt) {
    const done = () => {
      const label = btn.dataset.originalLabel || btn.textContent;
      btn.dataset.originalLabel = label;
      btn.textContent = T("copied_btn");
      btn.classList?.add?.("is-copied");
      clearTimeout(btn.copyTimer);
      btn.copyTimer = setTimeout(() => { btn.textContent = label; btn.classList?.remove?.("is-copied"); }, 1500);
      toast(T("copied"));
    };
    const fail = () => {
      // 无法写剪贴板时选中原文，方便手动复制；绝不提示成其他操作
      const code = btn.parentElement?.querySelector?.("code, pre");
      const sel = typeof window.getSelection === "function" ? window.getSelection() : null;
      if (code && sel && document.createRange) {
        const range = document.createRange();
        range.selectNodeContents(code);
        sel.removeAllRanges(); sel.addRange(range);
      }
      toast(T("copy_fail"));
    };
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(txt).then(done, fail);
    else fail();
  }

  document.addEventListener("click", (e) => {
    const a = e.target.closest("[data-act]"); if (!a || a.disabled) return;
    const act = a.dataset.act;
    if (act === "select") selectRun(a.dataset.id);
    else if (act === "focus") focusItem(a.dataset.id);
    else if (act === "tab") {
      if (!S.view) return;
      switchTab(a.dataset.tab, { review: !!a.dataset.review, focus: true });
    }
    else if (act === "item") openItemDrawer(a.dataset.id, "overview", false, focusKey(a));
    else if (act === "file") openDrawer({ title: a.dataset.title || a.dataset.path, sub: a.dataset.path, tabs: [{ id: "file", label: T("d_file"), path: a.dataset.path }] }, "file", { returnKey: focusKey(a) });
    else if (act === "dtab") { if (S.drawer) { S.drawer.active = a.dataset.id; renderDrawer(false); } }
    else if (act === "close") closeDrawer();
    else if (act === "side") setSidebarOpen(!$("#sidebar")?.classList?.contains?.("open"));
    else if (act === "side-close") setSidebarOpen(false);
    else if (act === "toggle-cmds") {
      const box = a.closest(".plan-checks");
      if (!box) return;
      const items = $$("details.check-item", box);
      const openAll = items.some((el) => !el.open);
      items.forEach((el) => { el.open = openAll; if (el.dataset.key) S.open[el.dataset.key] = openAll; });
      a.textContent = openAll ? T("plan_collapse_all_cmds") : T("plan_expand_all_cmds");
    } else if (act === "copy" || act === "copy-text") {
      copyToClipboard(a, a.dataset.copy || "");
    } else if (act === "theme") {
      theme = theme === "dark" ? "light" : "dark";
      localStorage.setItem("os.theme", theme);
      desk?.prefs(lang, theme);
      applyTheme();
    } else if (act === "lang") {
      lang = lang === "zh" ? "en" : "zh";
      localStorage.setItem("os.lang", lang);
      desk?.prefs(lang, theme);
      applyI18n(); applyTheme(); renderSidebar(); renderAll();
      if (S.drawer && S.drawer.kind !== "item") renderDrawer(false);
    }
  });
  document.addEventListener("toggle", (e) => {
    const el = e.target;
    if (el && el.dataset && el.dataset.key && el.tagName === "DETAILS") {
      S.open[el.dataset.key] = el.open;
      const checks = el.closest?.(".plan-checks");
      const toggle = checks?.querySelector('[data-act="toggle-cmds"]');
      if (toggle) toggle.textContent = T(checks.querySelector("details:not([open])") ? "plan_expand_all_cmds" : "plan_collapse_all_cmds");
    }
  }, true);
  document.addEventListener("change", (e) => {
    const el = e.target;
    if (!el) return;
    if (el.id === "projSel") { S.projFilter = el.value || ""; renderSidebar(); }
  });
  document.addEventListener("keydown", (e) => {
    if (document.querySelector("dialog[open]")) return;
    if (e.key === "Escape") {
      if (S.drawer) { e.preventDefault?.(); closeDrawer(); return; }
      if ($("#sidebar")?.classList?.contains?.("open")) { e.preventDefault?.(); setSidebarOpen(false); $("[data-side-btn]")?.focus?.(); return; }
    }
    // 抽屉打开时把 Tab 焦点限制在抽屉内
    if (e.key === "Tab" && S.drawer) {
      const dr = $("#drawer");
      const nodes = dr && dr.querySelectorAll ? [...dr.querySelectorAll('button:not([disabled]), a[href], [tabindex="0"], summary')].filter((n) => n.offsetParent !== null) : [];
      if (!nodes.length) return;
      const first = nodes[0]; const last = nodes[nodes.length - 1];
      if (!dr.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
      else if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      return;
    }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k" && !S.drawer) {
      e.preventDefault();
      const opened = $("#sidebar")?.classList?.contains?.("open");
      setSidebarOpen(!opened);
      if (opened) $("[data-side-btn]")?.focus?.();
      return;
    }
    if (e.key === "Tab" && $("#sidebar")?.classList?.contains?.("open")) {
      const nodes = $$("#sidebar input, #sidebar select, #sidebar button:not([disabled])").filter((n) => n.offsetParent !== null);
      const first = nodes[0], last = nodes.at(-1);
      if (first && e.shiftKey && e.target === first) { e.preventDefault(); last.focus(); }
      else if (first && !e.shiftKey && e.target === last) { e.preventDefault(); first.focus(); }
      return;
    }
    // 记录面板里用上下键选择
    if ((e.key === "ArrowDown" || e.key === "ArrowUp") && e.target?.closest?.("#sidebar") && e.target.tagName !== "SELECT") {
      const list = $$("#runs .run-item"); const i = list.indexOf(e.target);
      e.preventDefault(); (e.key === "ArrowUp" && i <= 0 ? $("#q") : list[Math.min(list.length - 1, i + (e.key === "ArrowDown" ? 1 : -1))])?.focus?.();
      return;
    }
    // 左右键换一条建议。焦点在输入框、代码区或弹层里时不抢。
    if ((e.key === "ArrowRight" || e.key === "ArrowLeft") && S.view && S.tab === "actions" && !S.drawer && !e.altKey && !e.ctrlKey && !e.metaKey &&
        !e.target?.closest?.("input,select,textarea,pre,dialog,[role=tab],[role=radio],.palette,.diff-scroll,.cmd")) {
      const list = queueItems(S.view); const next = list[list.indexOf(currentItem(S.view)) + (e.key === "ArrowRight" ? 1 : -1)];
      if (next) { e.preventDefault(); focusItem(next.id); }
      return;
    }
    // 标签栏支持左右方向键
    if ((e.key === "ArrowRight" || e.key === "ArrowLeft") && e.target?.getAttribute?.("role") === "tab" && e.target.closest?.("#tabs")) {
      const tabs = $$("#tabs .tab");
      const i = tabs.indexOf(e.target);
      const next = tabs[(i + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length];
      if (next) { e.preventDefault(); switchTab(next.dataset.tab, { focus: true, keepTop: true }); }
    }
  });
  const qEl = $("#q");
  if (qEl) qEl.addEventListener("input", (e) => { S.filter = e.target.value; renderSidebar(); });
  window.addEventListener("hashchange", () => {
    const h = parseHash();
    if (h.run && h.run !== S.current) {
      S.requestedRun = h.run;
      S.tab = h.tab || "actions";
      S.explicitTab = !!h.tab;
      pollRuns();
      return;
    }
    const tab = h.tab || "actions";
    if (tab !== S.tab && S.view) { S.tab = tab; S.explicitTab = !!h.tab; renderAll(); }
  });

  if (session && window.optiscoutDesk) {
    desk = window.optiscoutDesk({
      session, $, $$, esc, T, S, I18N, ICON, toast, closeDrawer,
      lang: () => lang,
      canRun: canRunActions,
      severity: mapSeverity,
      redraw: () => { if (S.view) renderAll(); },
      refresh: () => pollRun("switch"),
      // 打开刚开始的任务。记录目录可能晚一点才写好，等列表里出现后再切过去。
      follow(id, tab) { pendingRun = { id, tab }; setSidebarOpen(false); pollRuns(); },
      settle(failed) { if (failed) pendingRun = null; if (S.current) pollRun("refresh"); pollRuns(); },
      focus: focusItem,
    });
  }
  applyTheme(); applyI18n(); renderEmpty();
  desk?.ready();
  pollRuns();
  if (S.current && !S.requestedRun) pollRun("switch");
  // 后台页面不定时遍历整个历史目录。桌面任务跟踪和主动切换仍可直接请求数据。
  const visible = fn => () => !document.hidden && fn();
  setInterval(visible(pollRuns), 5000);
  setInterval(visible(() => pollRun(false)), 2000);
  setInterval(visible(() => pollRun("refresh")), 30000);
  document.addEventListener("visibilitychange", visible(() => {
    pollRuns();
    if (!S.requestedRun) pollRun(false);
    desk?.ticktock();
  }));
})();
