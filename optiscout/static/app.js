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
      partial_title: "本次未查完（已保留断点进度）", partial_tip: "达到预算上限或手动中断，检查尚未查完，结果待核实。复制下面命令可从断点继续：",
      failed_title: "运行中断或失败", failed_tip: "已保留已完成阶段的记录，可直接复制命令续跑：",
      pending_plans_title: "有待审批的改进方案", pending_plans_tip: "本面板严格只读，请在终端核对并执行白名单批准命令。",
      broken_plans_title: "有失效需修复的方案", broken_plans_tip: "部分方案无法直接批准。请查看卡片上的原因，代码已变化时请重新定方案。",
      hero_kicker: "一句话结论", kpi_total: "候选总数", kpi_replace: "可直接换库", kpi_adapt: "值得借鉴", kpi_unverified: "未核实/待确认",
      top3_title: "优先建议（最多 3 条）", top3_sub: "按影响、风险与投入排序，每条答齐三问",
      no_top3: "本次暂无已核实且建议立即推进的优化项。",
      badge_replace: "别自己写了，用现成库", badge_gpl: "GPL/AGPL 只借思路，禁止照抄", badge_archived: "仓库已归档",
      q_prob: "现在哪里不好", q_gain: "换了能好多少", q_cost: "代价是什么",
      adopt_title: "别自己写了，用现成库", rest_title: "其余已核实建议", unverified_title: "未核实 / 待人工确认", rejected_title: "已评估暂不处理",
      pending_count: (n) => n + " 待处理", accept_count: (n) => n + " 份改进等你验收",
      go_accept: "去验收", copy_ok: "已复制 ✓", failed_log: "看失败日志",
      resume_budget: "本轮预算已用完。续跑命令已调高上限，复制后在终端运行即可。",
      copy: "复制命令", copied: "已复制到剪贴板", detail: "查看证据与详情", view_plan_md: "查看完整任务书", view_patrol_md: "查看巡逻报告",
      unverified_link: "链接未核实",
      progress_title: "实时侦察事件流", progress_empty: "尚无 events.jsonl 事件记录（旧版本运行或尚未开始）。",
      comp_title: "同类项目对比", comp_empty: "本次未取得已核实的同类项目结果。", gap_title: "从竞品发现的功能差距",
      patrol_title: "巡逻变化跟踪", patrol_empty_title: "暂无巡逻记录",
      patrol_empty_body: "巡逻模式会持续跟踪已收录库的新版本、归档、许可证变更及源码改动，无实质变化时零模型调用。复制下面命令即可启动巡逻：",
      patrol_waiting: (n) => n + " 条建议待提醒，后续巡逻会优先处理。",
      patrol_running_title: "巡逻进行中", patrol_running_body: "正在比对项目快照与已跟踪参考，完成后会自动刷新变化列表。",
      patrol_dry_title: "巡逻预演模式", patrol_dry_body: "本次仅预演巡逻流程，未推进巡逻基线，也未推送提醒。",
      patrol_corrupt_title: "巡逻结果缺失或已损坏", patrol_corrupt_body: "patrol.json 缺失或格式损坏，无法读取本次巡逻结论，请检查运行目录或重新巡逻。",
      patrol_init: "本次为首次建立基线，按规矩不推送提醒，后续巡逻将只报告实质变化。",
      patrol_init_empty: "首次基线已建立，后续运行 patrol 将对比实质变化。",
      patrol_incomplete: "巡逻尚未查完，当前仅为部分结果，基线未推进，结果待核实。",
      patrol_incomplete_empty: "本次巡逻尚未查完，结果待核实，请使用续跑命令完成剩余检查。",
      patrol_done_empty: "本次巡逻已完成，未发现需要提醒的新变化。",
      patrol_act: "建议立即处理（act）", patrol_watch: "持续关注（watch）", patrol_dismissed: "已驳回 / 忽略",
      patrol_delta_title: "项目侧变化", patrol_readme_note: "README 功能段变化仅供复核，不单独提醒。",
      patrol_actions_note: "本次为巡逻运行，请前往「巡逻变化」标签查看变化详情与行动命令。", patrol_go_tab: "前往巡逻变化",
      plan_cmd_label: "定方案", dismiss_cmd_label: "驳回变化",
      change_types: { new_version: "新版本", new_release: "新版本", stdlib_feature: "标准库新特性", archived: "仓库归档", license_changed: "许可证变更", stale_maintenance: "长期未维护", new_reference: "新发现参考", evidence_changed: "本地证据变化", new_candidate: "新增候选", dependency_changed: "依赖变化" },
      dependency_delta: (d) => {
        const p = [];
        if (d.updated) p.push(`变更 ${d.updated}`);
        if (d.added) p.push(`新增 ${d.added}`);
        if (d.removed) p.push(`移除 ${d.removed}`);
        if (d.uncompared_locks) p.push(`锁文件待核实 ${d.uncompared_locks}`);
        if (d.uncompared_manifests) p.push(`清单待核实 ${d.uncompared_manifests}`);
        return p.length ? `依赖记录：${p.join("，")}` : "文件已变更，未识别出具体版本变化";
      },
      dependency_more: (n) => `另有 ${n} 项未展开，请对照原始清单。`,
      dependency_lock: "锁定版本",
      dependency_go_sum: "Go 校验记录",
      plan_title: "方案与白名单审批", plan_empty_title: "当前运行还没有生成改进方案",
      plan_empty_body: "在「行动清单」或「巡逻变化」卡片中复制 `optiscout plan` 命令生成自包含任务书后，审批状态会自动展示在这里。",
      plan_stale: "任务书已修改，请重新审查后再批准。",
      plan_stale_unapprovable: "该方案已失效且当前无法批准，请修复问题或重新生成方案。",
      plan_rejected_note: "该方案已驳回",
      plan_status: { pending: "待审批", draft: "待审批", approved: "已批准", rejected: "已驳回", stale: "已失效" },
      plan_flow: { pending: "待审批", approved: "已批准", improving: "改进中", accept: "待你验收", adopted: "已采纳" },
      plan_stage: { pending: "待审批", approved: "已批准", running: "改进中", partial: "暂停·可续跑", done: "待你验收", adopted: "已采纳", adopted_dirty: "已采纳·待清理", rejected: "已驳回", stale: "已失效", failed: "失败", discarded: "已放弃" },
      plan_next_kicker: "下一步",
      approve_cmd: "批准方案", reapprove_cmd: "重新批准", reject_cmd: "驳回方案",
      plan_approve_hint: "批准即允许下面这些检查命令在独立工作树里运行",
      plan_improve_btn: "开始改进",
      plan_improve_hint: "在独立工作树里动手改，你的分支不会被碰",
      plan_improve_no_git: "当前目录没有 Git 基线提交，请先 git init 并提交一次后再重新定方案。",
      plan_improve_blocked: "当前暂时不能启动改进，请先处理上方提示的问题。",
      plan_improving_hint: "正在独立工作树里改代码、跑检查，完成后会自动刷新。",
      plan_resume_btn: "继续改进",
      plan_adopt_btn: "确认采纳合并",
      plan_adopt_hint: "只做快进合并、不推送；采纳前你的工作区要干净",
      plan_discard_btn: "放弃并清理",
      plan_clean_btn: "清理工作树（不影响已合并代码）",
      plan_merged_to: (b) => (b ? `已合并到 ${b} ✓` : "已合并 ✓"),
      plan_cleaned_note: "独立工作树和临时分支已清理，代码已留在主分支。",
      plan_uncleaned_note: "代码已合并进主分支，可以顺手清掉临时工作树。",
      plan_discarded_note: "已放弃这次改动并清掉工作树，审查证据留着随时可看。",
      plan_failed_label: "这次改进没跑成",
      plan_scope_title: "允许修改范围",
      plan_scope_whole_dir: "整个目录",
      plan_allow_delete: "允许删除",
      plan_checks_title: (n) => `将运行的自动检查（${n} 条）`,
      plan_checks_none: "没有自动检查命令（仅靠人工验收）",
      plan_check_kind: { metric: "指标", guard: "Guard", verify: "验证", compare: "对照" },
      plan_metric_max: "越大越好",
      plan_metric_min: "越小越好",
      plan_metric_delta: (d) => (Number(d) > 0 ? `改善门槛 ≥ ${d}` : "改善门槛 > 0"),
      plan_view_cmd: "看命令",
      plan_expand_all_cmds: "展开全部命令",
      plan_collapse_all_cmds: "收起全部命令",
      plan_more_details: "原方案范围、检查与说明",
      plan_goal_label: "目标",
      plan_license_label: "许可证结论",
      plan_stop_label: "STOP 条件",
      plan_files_label: "计划文件",
      plan_manual: "人工验收", plan_prohibitions: "禁止事项", plan_source_patrol: "来自巡逻", plan_source_cand: "来自候选",
      imp_title: "改进结果",
      imp_changes: "改了哪些文件",
      imp_lines: (n) => `共改 ${n} 行`,
      imp_file_kind: { A: "新增", M: "修改", D: "删除" },
      imp_rounds_title: "各轮取舍",
      imp_col_round: "轮次", imp_col_attempt: "尝试了什么", imp_col_metric: "指标", imp_col_decision: "保留/回退", imp_col_reason: "原因",
      imp_round_base: "基线",
      imp_round_n: (n) => `第 ${n} 轮`,
      imp_kept: "保留", imp_reverted: "回退", imp_pivot_tag: "换思路", imp_pivot_next: "下一轮换思路", imp_fork_tag: "换思路（旧版）",
      imp_early_stop: "提前收手：",
      imp_verify_title: "自动验证",
      imp_verify_pass: "通过", imp_verify_fail: "失败", imp_verify_manual: "无自动验证，需人工验收", imp_verify_pending: "待验证",
      imp_review_title: "交叉审查",
      imp_review_verdict: { pass: "通过", rework: "需返工", reject: "否决", pending: "待审查" },
      imp_review_none: "没有提出问题",
      imp_sev: { high: "高", medium: "中", low: "低" },
      imp_manual_title: "人工验收",
      imp_open_evidence: "打开证据",
      imp_evidence_title: "改进证据",
      imp_tech_details: "技术细节",
      imp_raw_data: "高级：原始数据",
      imp_worktree: "工作树路径",
      imp_worktree_cleaned: "工作树已清理",
      imp_branch: "改进分支",
      imp_adopted_branch: "合入分支",
      imp_commit: "最终提交",
      imp_calls_stat: (c, s) => `${c} 次调用 · 耗时 ${s} 秒`,
      imp_tamper_title: "安全警报：检测到异常改动",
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
      partial_title: "Incomplete Run (Checkpoint Saved)", partial_tip: "Stopped due to budget limit or interrupt; inspection is incomplete and pending verification. Resume with:",
      failed_title: "Run Interrupted or Failed", failed_tip: "Completed stages are preserved. Resume with:",
      pending_plans_title: "Plans Awaiting Approval", pending_plans_tip: "This panel is strictly read-only. Copy whitelist commands to approve in terminal.",
      broken_plans_title: "Stale Plans Requiring Repair", broken_plans_tip: "Some plans cannot be approved due to missing brief, corrupt files, missing target, or dismissed source; repair or regenerate.",
      hero_kicker: "Executive Summary", kpi_total: "Candidates", kpi_replace: "Use Library", kpi_adapt: "Adapt Idea", kpi_unverified: "Unverified",
      top3_title: "Top recommendations (up to 3)", top3_sub: "Ranked by impact, risk, and effort",
      no_top3: "No verified actionable recommendations yet.",
      badge_replace: "Don't Reinvent: Use Library", badge_gpl: "GPL/AGPL: Ideas Only, No Copy", badge_archived: "Archived Repo",
      q_prob: "What's wrong now", q_gain: "Expected gain", q_cost: "Trade-off & cost",
      adopt_title: "Ready-to-Use Libraries", rest_title: "Other Verified Suggestions", unverified_title: "Unverified / Needs Check", rejected_title: "No Action",
      pending_count: (n) => n + " pending", accept_count: (n) => n + " ready for review",
      go_accept: "Review now", copy_ok: "Copied ✓", failed_log: "View failure log",
      resume_budget: "Budget used up. Copy and run the resume command with the increased limit.",
      copy: "Copy", copied: "Copied to clipboard", detail: "Evidence & Details", view_plan_md: "View Plan Brief", view_patrol_md: "View Patrol Report",
      unverified_link: "Unverified URL",
      progress_title: "Live Event Stream", progress_empty: "No events.jsonl entries recorded.",
      comp_title: "Competitor Comparison", comp_empty: "No verified competitors found.", gap_title: "Feature Gaps from Competitors",
      patrol_title: "Patrol Changes", patrol_empty_title: "No Patrol Records Yet",
      patrol_empty_body: "Patrol tracks new library releases, archival, license changes, and local edits with zero model calls when unchanged. Copy the command below to start:",
      patrol_waiting: (n) => n + " pending alerts will be prioritized on future patrols.",
      patrol_running_title: "Patrol In Progress", patrol_running_body: "Comparing project snapshot and tracked references; results will appear automatically when finished.",
      patrol_dry_title: "Patrol Dry Run", patrol_dry_body: "Preview run only; patrol baseline was not advanced and no notifications were emitted.",
      patrol_corrupt_title: "Patrol Data Missing or Corrupt", patrol_corrupt_body: "patrol.json is missing or truncated; cannot load patrol findings. Inspect the run folder or re-run patrol.",
      patrol_init: "Initial baseline run: notifications suppressed by design.",
      patrol_init_empty: "Initial baseline recorded; subsequent patrol runs will compare against it.",
      patrol_incomplete: "Patrol is incomplete; results are partial, baseline was not advanced, and findings remain pending verification.",
      patrol_incomplete_empty: "Patrol did not finish and findings remain pending verification. Use the resume command to complete.",
      patrol_done_empty: "Patrol finished with no actionable changes.",
      patrol_act: "Actionable (act)", patrol_watch: "Watchlist (watch)", patrol_dismissed: "Dismissed / Ignored",
      patrol_delta_title: "Project Changes", patrol_readme_note: "README section changes are advisory only and not pushed separately.",
      patrol_actions_note: "This is a patrol run. Open the Patrol tab to inspect detected changes and commands.", patrol_go_tab: "Open Patrol Tab",
      plan_cmd_label: "Create Plan", dismiss_cmd_label: "Dismiss",
      change_types: { new_version: "New Version", new_release: "New Release", stdlib_feature: "Stdlib Feature", archived: "Archived", license_changed: "License Changed", stale_maintenance: "Stale Upkeep", new_reference: "New Reference", evidence_changed: "Evidence Changed", new_candidate: "New Candidate", dependency_changed: "Dependency Changed" },
      dependency_delta: (d) => {
        const p = [];
        if (d.updated) p.push(`updated ${d.updated}`);
        if (d.added) p.push(`added ${d.added}`);
        if (d.removed) p.push(`removed ${d.removed}`);
        if (d.uncompared_locks) p.push(`lockfiles to verify ${d.uncompared_locks}`);
        if (d.uncompared_manifests) p.push(`manifests to verify ${d.uncompared_manifests}`);
        return p.length ? `Dependency records: ${p.join(", ")}` : "Files changed. No specific version changes identified.";
      },
      dependency_more: (n) => `${n} more omitted. Check the original manifests.`,
      dependency_lock: "Locked version",
      dependency_go_sum: "Go checksum entry",
      plan_title: "Plans & Whitelist Approval", plan_empty_title: "No Plans Generated Yet",
      plan_empty_body: "Copy an `optiscout plan` command from Actions or Patrol cards to generate a self-contained brief; approval status will appear here.",
      plan_stale: "The plan has changed. Review it again before approving.",
      plan_stale_unapprovable: "This plan is stale and cannot currently be approved; repair or regenerate it.",
      plan_rejected_note: "Plan rejected",
      plan_status: { pending: "Pending", draft: "Pending", approved: "Approved", rejected: "Rejected", stale: "Stale" },
      plan_flow: { pending: "Pending", approved: "Approved", improving: "Improving", accept: "Review", adopted: "Adopted" },
      plan_stage: { pending: "Pending", approved: "Approved", running: "Improving", partial: "Paused · Resumable", done: "Ready to Accept", adopted: "Adopted", adopted_dirty: "Adopted · Cleanup", rejected: "Rejected", stale: "Stale", failed: "Failed", discarded: "Discarded" },
      plan_next_kicker: "Next Step",
      approve_cmd: "Approve Plan", reapprove_cmd: "Re-approve", reject_cmd: "Reject Plan",
      plan_approve_hint: "Approving lets these check commands run in an isolated worktree",
      plan_improve_btn: "Start Improve",
      plan_improve_hint: "Edits happen in an isolated worktree; your branch stays untouched",
      plan_improve_no_git: "No Git baseline commit yet. Run git init and make a commit, then regenerate the plan.",
      plan_improve_blocked: "Improve is currently paused; resolve the alert above first.",
      plan_improving_hint: "Running edits and checks in an isolated worktree; results refresh automatically.",
      plan_resume_btn: "Resume Improve",
      plan_adopt_btn: "Adopt & Merge",
      plan_adopt_hint: "Fast-forward merge only, no push. Keep your working tree clean first.",
      plan_discard_btn: "Discard & Clean",
      plan_clean_btn: "Clean Worktree (keeps merged code)",
      plan_merged_to: (b) => (b ? `Merged into ${b} ✓` : "Merged ✓"),
      plan_cleaned_note: "Isolated worktree and temp branch cleaned; merged code stays on your branch.",
      plan_uncleaned_note: "Merged into your branch. You can safely clean up the temp worktree.",
      plan_discarded_note: "Discarded changes and cleaned worktree; review evidence is preserved.",
      plan_failed_label: "Improvement failed",
      plan_scope_title: "Allowed Scope",
      plan_scope_whole_dir: "whole dir",
      plan_allow_delete: "May Delete",
      plan_checks_title: (n) => `Automatic Checks (${n})`,
      plan_checks_none: "No automatic checks (manual acceptance only)",
      plan_check_kind: { metric: "Metric", guard: "Guard", verify: "Verify", compare: "Compare" },
      plan_metric_max: "Higher is better",
      plan_metric_min: "Lower is better",
      plan_metric_delta: (d) => (Number(d) > 0 ? `Min gain ≥ ${d}` : "Min gain > 0"),
      plan_view_cmd: "Command",
      plan_expand_all_cmds: "Show all commands",
      plan_collapse_all_cmds: "Hide all commands",
      plan_more_details: "Plan Scope, Checks & Details",
      plan_goal_label: "Goal",
      plan_license_label: "License Note",
      plan_stop_label: "STOP Conditions",
      plan_files_label: "Target Files",
      plan_manual: "Manual Acceptance", plan_prohibitions: "Prohibitions", plan_source_patrol: "From Patrol", plan_source_cand: "From Candidate",
      imp_title: "Improvement Result",
      imp_changes: "Changed Files",
      imp_lines: (n) => `${n} lines changed`,
      imp_file_kind: { A: "Added", M: "Modified", D: "Deleted" },
      imp_rounds_title: "Experiment Rounds",
      imp_col_round: "Round", imp_col_attempt: "What Was Tried", imp_col_metric: "Metric", imp_col_decision: "Decision", imp_col_reason: "Reason",
      imp_round_base: "Baseline",
      imp_round_n: (n) => `#${n}`,
      imp_kept: "Kept", imp_reverted: "Reverted", imp_pivot_tag: "Pivot", imp_pivot_next: "Pivot next round", imp_fork_tag: "Pivot (legacy)",
      imp_early_stop: "Early stop: ",
      imp_verify_title: "Verification",
      imp_verify_pass: "Passed", imp_verify_fail: "Failed", imp_verify_manual: "Manual acceptance only", imp_verify_pending: "Pending",
      imp_review_title: "Cross-Review",
      imp_review_verdict: { pass: "Pass", rework: "Needs Rework", reject: "Rejected", pending: "Pending" },
      imp_review_none: "No issues raised",
      imp_sev: { high: "High", medium: "Med", low: "Low" },
      imp_manual_title: "Manual Acceptance",
      imp_open_evidence: "Open Evidence",
      imp_evidence_title: "Improvement Evidence",
      imp_tech_details: "Technical Details",
      imp_raw_data: "Advanced: Raw Data",
      imp_worktree: "Worktree Path",
      imp_worktree_cleaned: "Worktree cleaned",
      imp_branch: "Branch",
      imp_adopted_branch: "Merged Into",
      imp_commit: "Final Commit",
      imp_calls_stat: (c, s) => `${c} calls · ${s}s`,
      imp_tamper_title: "Safety Alert: Unexpected Changes",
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
    view: null, stamp: "", sig: "", tab: H.tab || "actions", explicitTab: !!H.tab,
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
      const meta = [mdhm(r.created), T(`st_${r.status}`), r.has_report && r.replace_count ? `${r.replace_count} 可换库` : r.has_report && r.total_count ? `${r.verified_count}/${r.total_count}` : "", r.plans_count ? `${r.plans_count} 方案` : ""].filter(Boolean).join(" · ");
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
      ? `<button class="${btnCls}" disabled${opt.tip ? ` title="${esc(opt.tip)}"` : ""}>${esc(label || T("copy"))}</button>`
      : `<button class="${btnCls}" data-act="copy" data-copy="${esc(cmd)}">${esc(label || T("copy"))}</button>`;
    return `<div class="cmd-row"><code title="${esc(cmd)}">${esc(cmd)}</code>${tag}${btn}${opt.extra || ""}</div>`;
  }

  function canRunActions(v) {
    // S1 统一操作门禁：必须已完成、未中断且无只读变动警报
    return !!(v && v.status === "done" && !v.tamper_warning && !(v.state && v.state.incomplete));
  }

  function canPlanItem(v, item) {
    return !!(canRunActions(v) && item && item.next_cmd && item.status === "verified" && item.verdict !== "no_action");
  }

  function scrubIncomplete(s) {
    return String(s ?? "").replace(/\u65e0\u53d8\u5316|\u6ca1\u6709\u53d8\u5316|\u6682\u65e0\u53d8\u5316|\bno\s+changes?\b/gi, "尚未查完，结果待核实");
  }

  function renderResumeControl(v) {
    // 集中门禁：存在只读变动警报、正在运行、或已完成巡逻矛盾态时绝不展示续跑按钮
    if (!v || !v.resume_cmd || v.tamper_warning || v.status === "running") return "";
    if (v.kind === "patrol" && v.state && v.state.status === "done") return "";
    return cmdRow(v.resume_cmd, T("copy"), { primary: true });
  }

  // 数字、横幅和排序使用同一套门槛，已完成或无下一步命令的方案不计入待办。
  function planQueue(v) {
    const byPlan = new Map((v.improvements || []).map((row) => [row.plan_id, row]));
    return (v.plans || []).map((p) => {
      const imp = byPlan.get(p.id);
      let rank = 3;
      if (canRunActions(v) && !imp?.tamper_warning) {
        if (imp?.status === "done" && imp.adopt_cmd) rank = 0;
        else if (imp?.status === "partial" && imp.resume_cmd) rank = 1;
        else if (!imp && ((p.status === "approved" && p.improve_cmd) ||
          (["pending", "draft", "stale"].includes(p.status) && p.approve_cmd))) rank = 2;
      }
      return { p, imp, rank };
    });
  }

  function renderBanner(v) {
    const out = [];
    if (v.tamper_warning) {
      const files = ((v.tamper_detail || {}).changed || []).slice(0, 6).join("、");
      out.push(`<div class="banner bad"><div class="banner-icon">!</div><div class="banner-body"><b>${esc(T("tamper_title"))}</b><p>${esc(T("tamper_body"))}${files ? `（涉及：${esc(files)}）` : ""}</p></div></div>`);
    }
    if (v.status === "partial") {
      const partMsg = scrubIncomplete((v.error && v.error.message) || T("partial_tip"));
      out.push(`<div class="banner warn"><div class="banner-icon">!</div><div class="banner-body"><b>${esc(T("partial_title"))}</b><p>${esc(partMsg)}</p>${renderResumeControl(v)}</div></div>`);
    } else if (v.status === "failed") {
      out.push(`<div class="banner bad"><div class="banner-icon">✕</div><div class="banner-body"><b>${esc(T("failed_title"))}</b><p>${esc((v.error && v.error.message) || T("failed_tip"))}</p>${renderResumeControl(v)}</div></div>`);
    }
    if (v.simulated) {
      out.push(`<div class="banner info"><div class="banner-icon">i</div><div class="banner-body"><b>${esc(T("sim_title"))}</b><p>${esc(T("sim_body"))}</p></div></div>`);
    }
    // M4：严格区分“可审批方案”与“已失效需修复（不可直接批准）方案”，已有改进记录的方案不重复提醒审批
    const impByPlan = new Map((v.improvements || []).map((row) => [row.plan_id, row]));
    const approvablePlans = (v.plans || []).filter((p) => !impByPlan.has(p.id) && (p.status === "pending" || p.status === "draft" || p.status === "stale") && !!p.approve_cmd);
    const brokenPlans = (v.plans || []).filter((p) => impByPlan.get(p.id)?.action_blocked ||
      (!impByPlan.has(p.id) && p.status === "stale" && !p.approve_cmd));
    const ready = planQueue(v).filter(({ rank }) => rank === 0).length;
    if (ready) {
      out.push(`<div class="banner info accept-banner"><div class="banner-icon">✓</div><div class="banner-body"><b>${esc(T("accept_count", ready))}</b></div><button class="btn primary" data-act="tab" data-tab="plans" data-review="1">${esc(T("go_accept"))}</button></div>`);
    }
    if (approvablePlans.length) {
      out.push(`<div class="banner warn"><div class="banner-icon">P</div><div class="banner-body"><b>${esc(T("pending_plans_title"))}（${approvablePlans.length}）</b><p>${esc(T("pending_plans_tip"))}</p></div></div>`);
    }
    if (brokenPlans.length) {
      out.push(`<div class="banner bad"><div class="banner-icon">!</div><div class="banner-body"><b>${esc(T("broken_plans_title"))}（${brokenPlans.length}）</b><p>${esc(T("broken_plans_tip"))}</p></div></div>`);
    }
    $("#banner").innerHTML = out.join("");
  }

  function renderTabs(v) {
    const r = v.report || {};
    const topN = (r.top3 || []).length;
    const evN = (v.events || []).length;
    const compN = (r.competitors || []).length;
    const patrolN = ((v.patrol || {}).changes || []).length;
    const planN = planQueue(v).filter(({ rank }) => rank < 3).length;
    const tabs = [
      { id: "actions", label: T("tab_actions"), n: topN || (r.items || []).length },
      { id: "progress", label: T("tab_progress"), n: evN },
      { id: "competitors", label: T("tab_competitors"), n: compN },
      { id: "patrol", label: T("tab_patrol"), n: patrolN },
      { id: "plans", label: T("tab_plans"), n: planN && T("pending_count", planN), cls: planN ? "has-tasks" : "" },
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
    const canPlan = canPlanItem(v, item);
    const detailBtn = `<button class="btn" data-act="item" data-id="${esc(item.id)}">${esc(T("detail"))}</button>`;
    const footer = canPlan
      ? cmdRow(item.next_cmd, T("copy"), { primary: true, extra: detailBtn })
      : `<div class="cmd-row" style="justify-content:flex-end">${detailBtn}</div>`;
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
      ${footer}
    </article>`;
  }

  function renderActionsTab(v) {
    const r = v.report;
    if (!r) {
      if (v.kind === "patrol") {
        return `<div class="slot-empty"><h3>${esc(T("kind_patrol"))} · ${esc(T(`st_${v.status}`))}</h3><p>${esc(T("patrol_actions_note"))}</p><button class="btn primary" data-act="tab" data-tab="patrol">${esc(T("patrol_go_tab"))}</button></div>`;
      }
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

  function renderDependencies(delta) {
    if (!delta || !Array.isArray(delta.items)) return "";
    const rows = delta.items.filter((d) => d && typeof d === "object");
    const title = esc(T("dependency_delta", delta));
    if (!rows.length && !delta.omitted) return `<p class="muted">${title}</p>`;
    return `<details class="dep-delta"${rows.length <= 5 ? " open" : ""}>
      <summary>${title}</summary>
      ${rows.map((d) => {
        const group = d.group === "lock" ? T("dependency_lock") :
          d.group === "go_sum" ? T("dependency_go_sum") : d.group;
        return `<div class="dep-row">
          <span class="muted">${esc(d.file)}${group ? " · " + esc(group) : ""}</span>
          <code>${esc(d.before || "—")}</code><span class="muted">→</span><code>${esc(d.after || "—")}</code>
        </div>`;
      }).join("")}
      ${delta.omitted ? `<p class="muted">${esc(T("dependency_more", delta.omitted))}</p>` : ""}
    </details>`;
  }

  function renderPatrolTab(v) {
    const p = v.patrol || {};
    const pState = p.patrol_state || (p.available ? (p.incomplete ? "incomplete" : "done") : "none");
    if (!p.available || pState === "none") {
      const startCmd = (v.patrol_cmd && !v.tamper_warning && v.status !== "running")
        ? cmdRow(v.patrol_cmd, T("copy"), { primary: true })
        : "";
      return `<div class="slot-empty"><h3>${esc(T("patrol_empty_title"))}</h3><p>${esc(T("patrol_empty_body"))}</p>${startCmd}</div>`;
    }
    const banners = [];
    // M5：严格区分 5 态（运行中 / 预演 / 数据损坏缺失 / 未查完中断 / 正常完成）
    if (pState === "running") {
      banners.push(`<div class="banner info"><div class="banner-icon">…</div><div class="banner-body"><b>${esc(T("patrol_running_title"))}</b><p>${esc(T("patrol_running_body"))}</p></div></div>`);
    } else if (pState === "corrupt") {
      banners.push(`<div class="banner bad"><div class="banner-icon">!</div><div class="banner-body"><b>${esc(T("patrol_corrupt_title"))}</b><p>${esc(p.summary || T("patrol_corrupt_body"))}</p></div></div>`);
    } else if (pState === "dry") {
      banners.push(`<div class="banner info"><div class="banner-icon">i</div><div class="banner-body"><b>${esc(T("patrol_dry_title"))}</b><p>${esc(T("patrol_dry_body"))}</p></div></div>`);
    } else if (pState === "incomplete") {
      if (v.status !== "partial" && v.status !== "failed") {
        banners.push(`<div class="banner warn"><div class="banner-icon">!</div><div class="banner-body"><b>未查完</b><p>${esc(T("patrol_incomplete"))}</p>${renderResumeControl(v)}</div></div>`);
      }
    } else if (p.is_initial_baseline && !v.dry) {
      banners.push(`<div class="banner info"><div class="banner-icon">i</div><div class="banner-body"><b>首次基线</b><p>${esc(T("patrol_init"))}</p></div></div>`);
    }
    if (pState === "done" && p.pending_count > 0) {
      banners.push(`<div class="banner info" style="margin-bottom:10px"><div class="banner-icon">i</div><div class="banner-body"><b>${esc(T("patrol_waiting", p.pending_count))}</b></div></div>`);
    }
    const renderGroup = (title, rows, tone) => {
      if (!rows.length) return "";
      const allowCmds = pState === "done" && canRunActions(v) && !v.dry;
      return `<div class="sec-title"><h2>${esc(title)}</h2><small>${rows.length} 条</small></div><div class="action-list">${rows.map((c) => {
        const typeLbl = TM("change_types", c.change_type) || c.change_type || c.decision;
        const deltaChip = c.change_type === "dependency_changed" ? ""
          : c.change_type === "new_version" && c.previous_version && c.key_new_value
          ? `${c.previous_version} → ${c.key_new_value}`
          : c.change_type === "license_changed" && c.previous_license && c.key_new_value
            ? `${c.previous_license} → ${c.key_new_value}`
            : c.key_new_value;
        const valTone = (c.change_type === "archived" || c.change_type === "license_changed") ? "bad" : "";
        return `<article class="slot-card">
        <header>
          <div><h3>${c.id ? `${esc(c.id)} · ` : ""}${esc(c.title)}</h3></div>
          <div class="chips"><span class="chip ${tone}">${esc(typeLbl)}</span>${deltaChip ? `<span class="chip mono ${valTone}">${esc(deltaChip)}</span>` : ""}${c.candidate_id ? `<span class="chip mono">${esc(c.candidate_id)}</span>` : ""}${c.dismissed ? '<span class="chip bad">已驳回</span>' : ""}</div>
        </header>
        ${c.summary ? `<p>${esc(c.summary)}</p>` : ""}
        ${c.dismissed && c.dismiss_reason ? `<p class="muted"><b>驳回理由：</b>${esc(c.dismiss_reason)}</p>` : ""}
        ${(c.problem || c.expected_gain || c.cost) ? `<div class="tri-grid">
          <div class="tri-box q-prob"><div class="k">${esc(T("q_prob"))}</div><div class="v">${esc(c.problem || "—")}</div></div>
          <div class="tri-box q-gain"><div class="k">${esc(T("q_gain"))}</div><div class="v">${esc(c.expected_gain || "—")}</div></div>
          <div class="tri-box q-cost"><div class="k">${esc(T("q_cost"))}</div><div class="v">${esc(c.cost || "—")}</div></div>
        </div>` : ""}
        ${c.change_type === "dependency_changed" ? renderDependencies(c.dependency_delta) : ""}
        ${c.ref ? `<div class="refs-strip">${renderRefPill(c.ref)}</div>` : ""}
        ${allowCmds && c.next_cmd ? cmdRow(c.next_cmd, T("plan_cmd_label"), { primary: c.decision === "act" }) : ""}
        ${allowCmds && c.dismiss_cmd && !c.dismissed ? cmdRow(c.dismiss_cmd, T("dismiss_cmd_label")) : ""}
      </article>`;
      }).join("")}</div>`;
    };
    const changes = p.changes || [];
    const acts = changes.filter((c) => !c.dismissed && c.decision === "act");
    const watches = changes.filter((c) => !c.dismissed && c.decision === "watch");
    const dismissed = changes.filter((c) => c.dismissed || c.decision === "ignore");
    const baseShort = p.baseline_run ? String(p.baseline_run).split(/[\\/]/).filter(Boolean).pop() : "";
    const budget = p.budget || {};
    const budgetChip = budget.max_calls != null ? `<span class="chip mono">预算 ${esc(budget.calls_used ?? budget.calls ?? 0)}/${esc(budget.max_calls)}</span>` : "";
    const mdBtn = p.patrol_md ? `<button class="btn" data-act="file" data-path="${esc(p.patrol_md)}" data-title="patrol.md">${esc(T("view_patrol_md"))}</button>` : "";
    const meta = `<div class="chips" style="margin-bottom:10px;align-items:center">${baseShort ? `<span class="chip" title="${esc(p.baseline_run)}">基线 ${esc(baseShort)}</span>` : ""}${p.last_tracked ? `<span class="chip">上次跟踪 ${esc(mdhm(p.last_tracked))}</span>` : ""}${p.last_wide_search ? `<span class="chip">上次广搜 ${esc(mdhm(p.last_wide_search))}</span>` : ""}${budgetChip}${mdBtn}</div>`;
    const pc = p.project_changes || {};
    const addedN = pc.added_count ?? (pc.added || []).length;
    const modN = pc.modified_count ?? (pc.modified || []).length;
    const delN = pc.deleted_count ?? (pc.deleted || []).length;
    const pcParts = [];
    if (pc.head_changed) pcParts.push('<span class="chip info">HEAD 已更新</span>');
    if (pc.deps_changed) pcParts.push('<span class="chip warn">' + (lang === "en" ? "Dependency or config files changed" : "依赖或配置文件有变化") + '</span>');
    if (addedN) pcParts.push(`<span class="chip ok" title="${esc((pc.added || []).join("、"))}">新增 ${esc(addedN)}</span>`);
    if (modN) pcParts.push(`<span class="chip info" title="${esc((pc.modified || []).join("、"))}">修改 ${esc(modN)}</span>`);
    if (delN) pcParts.push(`<span class="chip bad" title="${esc((pc.deleted || []).join("、"))}">删除 ${esc(delN)}</span>`);
    const pcHtml = pcParts.length ? `<div class="chips" style="margin-bottom:10px"><span class="muted" style="font-size:12px">${esc(T("patrol_delta_title"))}：</span>${pcParts.join("")}</div>` : "";
    const readmeNote = (p.readme_signals || []).length ? `<p class="muted" style="font-size:12px;margin-top:8px">${esc(T("patrol_readme_note"))}</p>` : "";
    let body;
    if (changes.length) {
      body = renderGroup(T("patrol_act"), acts, "ok") + renderGroup(T("patrol_watch"), watches, "info") + renderGroup(T("patrol_dismissed"), dismissed, "");
    } else if (pState === "running") {
      body = `<p class="muted" style="margin-top:12px">${esc(T("patrol_running_body"))}</p>`;
    } else if (pState === "corrupt") {
      body = `<p class="muted" style="margin-top:12px">${esc(p.summary || T("patrol_corrupt_body"))}</p>`;
    } else if (pState === "dry") {
      body = `<p class="muted" style="margin-top:12px">${esc(p.summary || T("patrol_dry_body"))}</p>`;
    } else if (pState === "incomplete") {
      body = `<p class="muted" style="margin-top:12px">${esc(T("patrol_incomplete_empty"))}</p>`;
    } else if (p.is_initial_baseline && !v.dry) {
      body = `<p class="muted" style="margin-top:12px">${esc(T("patrol_init_empty"))}</p>`;
    } else if (!p.is_patrol_run) {
      const startCmd = (v.patrol_cmd && !v.tamper_warning && v.status !== "running")
        ? cmdRow(v.patrol_cmd, T("copy"), { primary: true })
        : "";
      body = `<div class="slot-empty" style="margin-top:12px"><p>${esc(T("patrol_empty_body"))}</p>${startCmd}</div>`;
    } else {
      body = `<p class="muted" style="margin-top:12px">${esc(p.summary || T("patrol_done_empty"))}</p>`;
    }
    return banners.join("") + meta + pcHtml + renderDependencies(pc.dependency_delta) + body + readmeNote;
  }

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
        states[0].state = "stopped";
        states[0].tone = "bad";
        chipCls = "bad";
        chipLabel = TM("plan_stage", p.status === "rejected" ? "rejected" : "stale");
        terminal = { cls: "bad", icon: "!", label: chipLabel };
      } else if (st === "adopted") {
        for (let i = 0; i < 4; i++) states[i].state = "done";
        states[4].state = "current";
        states[4].tone = "ok";
        chipCls = "ok";
        chipLabel = TM("plan_stage", imp.worktree_cleaned ? "adopted" : "adopted_dirty");
      } else if (st === "done") {
        for (let i = 0; i < 3; i++) states[i].state = "done";
        states[3].state = "current";
        chipCls = "info";
        chipLabel = TM("plan_stage", "done");
      } else if (st === "running") {
        states[0].state = "done";
        states[1].state = "done";
        states[2].state = "current";
        chipCls = "info";
        chipLabel = TM("plan_stage", "running");
      } else if (st === "partial") {
        states[0].state = "done";
        states[1].state = "done";
        states[2].state = "current";
        states[2].tone = "warn";
        chipCls = "warn";
        chipLabel = TM("plan_stage", "partial");
      } else if (st === "failed") {
        states[0].state = "done";
        states[1].state = "done";
        states[2].state = "stopped";
        states[2].tone = "bad";
        chipCls = "bad";
        chipLabel = TM("plan_stage", "failed");
        terminal = { cls: "bad", icon: "✕", label: TM("plan_stage", "failed") };
      } else if (st === "discarded") {
        states[0].state = "done";
        states[1].state = "done";
        chipCls = "";
        chipLabel = TM("plan_stage", "discarded");
        terminal = { cls: "warn", icon: "–", label: TM("plan_stage", "discarded") };
      } else {
        states[0].state = "done";
        states[1].state = "done";
        states[2].state = "current";
        chipCls = "info";
        chipLabel = String(st || TM("plan_stage", "running"));
      }
    } else if (p.status === "approved") {
      states[0].state = "done";
      states[1].state = "current";
      chipCls = "ok";
      chipLabel = TM("plan_stage", "approved");
    } else if (p.status === "rejected") {
      states[0].state = "stopped";
      states[0].tone = "bad";
      chipCls = "bad";
      chipLabel = TM("plan_stage", "rejected");
      terminal = { cls: "bad", icon: "✕", label: TM("plan_stage", "rejected") };
    } else if (p.status === "stale") {
      if (p.raw_status === "approved") {
        states[0].state = "done";
        states[1].state = "stopped";
        states[1].tone = "bad";
      } else {
        states[0].state = "stopped";
        states[0].tone = "bad";
      }
      chipCls = "bad";
      chipLabel = TM("plan_stage", "stale");
      terminal = { cls: "bad", icon: "!", label: TM("plan_stage", "stale") };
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
        : s.state === "current" ? (s.tone === "ok" ? "✓" : "●")
        : s.state === "stopped" ? "✕" : String(idx + 1);
      const curAttr = s.state === "current" ? ' aria-current="step"' : "";
      const arrow = idx > 0 ? '<span class="pf-arrow" aria-hidden="true">→</span>' : "";
      return `${arrow}<span class="${cls}"${curAttr}><i class="pf-mark" aria-hidden="true">${mark}</i><span>${esc(TM("plan_flow", s.key))}</span></span>`;
    }).join("");
    const termHtml = info.terminal
      ? `<span class="chip ${info.terminal.cls} strong pf-term">${esc(info.terminal.icon)} ${esc(info.terminal.label)}</span>`
      : "";
    return `<div class="plan-flow" role="list">${stepsHtml}${termHtml}</div>`;
  }

  function renderPlanNextStep(v, p, imp) {
    const kicker = `<div class="plan-next-kicker">${esc(T("plan_next_kicker"))}</div>`;
    if (!imp) {
      if (p.status === "pending" || p.status === "draft" || p.status === "stale") {
        if (canRunActions(v) && p.approve_cmd) {
          const lbl = p.status === "stale" ? T("reapprove_cmd") : T("approve_cmd");
          return `<div class="plan-next tone-warn">${kicker}${cmdRow(p.approve_cmd, lbl, { primary: true })}<p class="plan-next-hint">${esc(T("plan_approve_hint"))}</p></div>`;
        }
        return "";
      }
      if (p.status === "approved") {
        if (p.improve_cmd) {
          return `<div class="plan-next tone-accent">${kicker}${cmdRow(p.improve_cmd, T("plan_improve_btn"), { primary: true })}<p class="plan-next-hint">${esc(T("plan_improve_hint"))}</p></div>`;
        }
        const why = !p.baseline_head ? T("plan_improve_no_git") : T("plan_improve_blocked");
        return `<div class="plan-next tone-muted">${kicker}<p class="plan-next-hint">${esc(why)}</p></div>`;
      }
      return "";
    }

    const st = imp.status;
    if (imp.action_blocked) {
      const discardRow = imp.discard_cmd ? cmdRow(imp.discard_cmd, imp.discard_label || T("plan_discard_btn")) : "";
      return `<div class="plan-next tone-warn">${kicker}<p class="plan-next-hint">${esc(imp.action_blocked)}</p>${discardRow}</div>`;
    }
    if (st === "running") {
      return `<div class="plan-next tone-accent">${kicker}<p class="plan-next-status"><i class="dot st-running"></i>${esc(T("plan_improving_hint"))}</p></div>`;
    }
    if (st === "partial") {
      const resumeRow = imp.resume_cmd ? cmdRow(imp.resume_cmd, T("plan_resume_btn"), { primary: true }) : "";
      const discardRow = imp.discard_cmd ? cmdRow(imp.discard_cmd, imp.discard_label || T("plan_discard_btn")) : "";
      if (!resumeRow && !discardRow) return "";
      return `<div class="plan-next tone-warn">${kicker}${resumeRow}${discardRow}</div>`;
    }
    if (st === "done") {
      const adoptRow = imp.adopt_cmd ? cmdRow(imp.adopt_cmd, T("plan_adopt_btn"), { primary: true }) : "";
      const hint = adoptRow ? `<p class="plan-next-hint">${esc(T("plan_adopt_hint"))}</p>` : "";
      const discardRow = imp.discard_cmd ? cmdRow(imp.discard_cmd, T("plan_discard_btn")) : "";
      return `<div class="plan-next tone-ok">${kicker}${adoptRow}${hint}${discardRow}</div>`;
    }
    if (st === "adopted") {
      const mergedLine = `<div class="plan-merged-ok">${esc(T("plan_merged_to", adoptedBranch(imp)))}</div>`;
      if (!imp.worktree_cleaned && imp.discard_cmd) {
        const cleanRow = cmdRow(imp.discard_cmd, imp.discard_label || T("plan_clean_btn"));
        return `<div class="plan-next tone-ok">${kicker}${mergedLine}<p class="plan-next-hint">${esc(T("plan_uncleaned_note"))}</p>${cleanRow}</div>`;
      }
      return `<div class="plan-next tone-ok">${mergedLine}<p class="plan-next-hint">${esc(T("plan_cleaned_note"))}</p></div>`;
    }
    if (st === "failed") {
      const reason = imp.summary || T("plan_failed_label");
      const discardRow = imp.discard_cmd ? cmdRow(imp.discard_cmd, imp.discard_label || T("plan_discard_btn")) : "";
      return `<div class="plan-next tone-bad">${kicker}<p class="plan-next-fail">${esc(reason)}</p>${discardRow}</div>`;
    }
    if (st === "discarded") {
      return `<div class="plan-next tone-muted"><p class="plan-next-hint">${esc(T("plan_discarded_note"))}</p></div>`;
    }
    return "";
  }

  function renderPlanScopeAndChecks(p) {
    const scopeList = Array.isArray(p.allowed_scope) ? p.allowed_scope : [];
    const delList = Array.isArray(p.allow_delete) ? p.allow_delete : [];
    const scopeHtml = scopeList.length ? `<div class="plan-subblock">
      <div class="plan-subhead"><span>${esc(T("plan_scope_title"))}</span><small class="muted">${scopeList.length}</small></div>
      <div class="chips">${scopeList.map((s) => (isScopeDir(s)
        ? `<span class="chip warn strong mono">${esc(s)}<em class="scope-dir-tag">${esc(T("plan_scope_whole_dir"))}</em></span>`
        : `<span class="chip mono">${esc(s)}</span>`)).join("")}</div>
      ${delList.length ? `<div class="scope-delete"><span class="chip bad strong">${esc(T("plan_allow_delete"))}</span>${delList.map((f) => `<span class="chip bad mono">${esc(f)}</span>`).join("")}</div>` : ""}
    </div>` : (delList.length ? `<div class="plan-subblock"><div class="scope-delete"><span class="chip bad strong">${esc(T("plan_allow_delete"))}</span>${delList.map((f) => `<span class="chip bad mono">${esc(f)}</span>`).join("")}</div></div>` : "");

    const notes = (p.command_notes && typeof p.command_notes === "object") ? p.command_notes : {};
    const items = [];
    const metric = (p.metric && typeof p.metric === "object") ? p.metric : {};
    if (metric.command) {
      const dirLbl = metric.direction === "min" ? T("plan_metric_min") : T("plan_metric_max");
      const deltaLbl = metric.sampling === "python_timeit_v1"
        ? (lang === "zh" ? "至少快 5%，且达到波动门槛" : "≥5% faster and above timing noise")
        : T("plan_metric_delta", metric.min_delta ?? 0);
      items.push({
        kind: "metric",
        cmd: String(metric.command),
        note: typeof notes.metric === "string" ? notes.metric.trim() : "",
        meta: `<span class="chip info">${esc(dirLbl)}</span><span class="chip mono">${esc(deltaLbl)}</span>`,
      });
    }
    if (p.comparison_note && p.comparison) {
      items.push({
        kind: "compare",
        note: p.comparison_note,
        meta: "",
        toggle: lang === "zh" ? "看输入" : "Inputs",
        cmd: (lang === "zh" ? "用于生成对照的原始输入" : "Seed inputs") + "\n" +
          JSON.stringify(p.comparison.seeds || []) + "\n\n" +
          (lang === "zh" ? "对照输入指纹 " : "Input digest ") + String(p.comparison.inputs_sha256 || ""),
      });
    }
    const guards = Array.isArray(metric.guards) ? metric.guards : [];
    const gNotes = Array.isArray(notes.guards) ? notes.guards : [];
    guards.forEach((cmd, idx) => {
      items.push({
        kind: "guard",
        cmd: String(cmd),
        note: typeof gNotes[idx] === "string" ? gNotes[idx].trim() : "",
        meta: "",
      });
    });
    const verifies = Array.isArray(p.verify_commands) ? p.verify_commands : [];
    const vNotes = Array.isArray(notes.verify_commands) ? notes.verify_commands : [];
    verifies.forEach((cmd, idx) => {
      items.push({
        kind: "verify",
        cmd: String(cmd),
        note: typeof vNotes[idx] === "string" ? vNotes[idx].trim() : "",
        meta: "",
      });
    });

    const foldedCount = items.filter((it) => !!it.note).length;
    const toggleAllBtn = foldedCount >= 2
      ? `<button type="button" class="btn btn-xs" data-act="toggle-cmds">${esc(T("plan_expand_all_cmds"))}</button>`
      : "";
    const checkRows = items.map((it) => {
      const kindCls = it.kind === "metric" ? "indigo" : it.kind === "guard" ? "warn" : "";
      const kindChip = `<span class="chip ${kindCls}">${esc(TM("plan_check_kind", it.kind))}</span>`;
      if (it.note) {
        return `<details class="check-item">
          <summary class="check-row">${kindChip}<span class="check-note">${esc(it.note)}</span>${it.meta}<span class="check-toggle">${esc(it.toggle || T("plan_view_cmd"))}</span></summary>
          <pre class="check-cmd"><code>${esc(it.cmd)}</code></pre>
        </details>`;
      }
      return `<div class="check-item expanded">
        <div class="check-row">${kindChip}${it.meta}</div>
        <pre class="check-cmd"><code>${esc(it.cmd)}</code></pre>
      </div>`;
    }).join("");

    const checksHtml = `<div class="plan-subblock plan-checks">
      <div class="plan-subhead"><span>${esc(items.length ? T("plan_checks_title", items.length) : T("plan_checks_none"))}</span>${toggleAllBtn}</div>
      ${p.measurement_note ? `<p class="warn-txt">${esc(p.measurement_note)}</p>` : ""}
      ${p.comparison?.count ? `<p class="muted">${esc(lang === "zh"
        ? "批准后会在独立工作树中额外调用被测函数。请确认它不会修改文件、访问网络或依赖全局状态。"
        : "Approval allows extra calls in the worktree. Check for file writes, network access and shared state.")}</p>` : ""}
      ${checkRows ? `<div class="check-list">${checkRows}</div>` : ""}
    </div>`;

    return scopeHtml + checksHtml;
  }

  function renderPlanContext(p, showManual) {
    const showTri = p.problem || p.expected_gain || p.cost;
    const manualList = showManual && Array.isArray(p.manual_acceptance) ? p.manual_acceptance : [];
    const filesDiff = Array.isArray(p.files) && p.files.length && JSON.stringify(p.files) !== JSON.stringify(p.allowed_scope || []);
    return `
      ${p.goal ? `<p><b>${esc(T("plan_goal_label"))}：</b>${esc(p.goal)}</p>` : ""}
      ${showTri ? `<div class="tri-grid">
        <div class="tri-box q-prob"><div class="k">${esc(T("q_prob"))}</div><div class="v">${esc(p.problem || "—")}</div></div>
        <div class="tri-box q-gain"><div class="k">${esc(T("q_gain"))}</div><div class="v">${esc(p.expected_gain || "—")}</div></div>
        <div class="tri-box q-cost"><div class="k">${esc(T("q_cost"))}</div><div class="v">${esc(p.cost || "—")}</div></div>
      </div>` : ""}
      ${p.license_conclusion ? `<p><b>${esc(T("plan_license_label"))}：</b>${esc(p.license_conclusion)}</p>` : ""}
      ${filesDiff ? `<div class="chips"><span class="muted" style="font-size:12px">${esc(T("plan_files_label"))}：</span>${p.files.map((f) => `<span class="chip mono">${esc(f)}</span>`).join("")}</div>` : ""}
      ${(p.refs || []).length ? `<div class="refs-strip">${p.refs.map(renderRefPill).join("")}</div>` : ""}
      ${manualList.length ? `<div class="plan-subblock"><div class="plan-subhead"><span>${esc(T("plan_manual"))}</span></div><ul class="plain-list">${manualList.slice(0, 3).map((m) => `<li>${esc(m)}</li>`).join("")}</ul></div>` : ""}
      ${(p.prohibitions || []).length ? `<p><b>${esc(T("plan_prohibitions"))}：</b>${esc(p.prohibitions.join("；"))}</p>` : ""}
      ${(p.stop_conditions || []).length ? `<p><b>${esc(T("plan_stop_label"))}：</b>${esc(p.stop_conditions.join("；"))}</p>` : ""}
    `;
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
    return parts.length ? `<div class="muted">${esc(parts.join(" · "))}</div>` : "";
  }

  function renderImprovementSection(p, imp, stageInfo) {
    const evBtn = imp.evidence_file
      ? `<button class="btn" data-act="file" data-path="${esc(imp.evidence_file)}" data-title="${esc(`${p.id} · ${T("imp_evidence_title")}`)}">${esc(T("imp_open_evidence"))}</button>`
      : "";
    const tamperBanner = imp.tamper_warning
      ? `<div class="banner bad" style="margin-top:0"><div class="banner-icon">!</div><div class="banner-body"><b>${esc(T("imp_tamper_title"))}</b><p>${esc(imp.summary || "")}</p></div></div>`
      : "";

    // 改动文件与总行数
    const scope = (imp.scope && typeof imp.scope === "object") ? imp.scope : {};
    let changesHtml = "";
    if (scope.files && typeof scope.files === "object" && !Array.isArray(scope.files)) {
      const entries = Object.entries(scope.files);
      if (entries.length) {
        const chips = entries.map(([fp, kind]) => {
          const kCls = kind === "A" ? "ok" : kind === "D" ? "bad" : "info";
          const kLbl = TM("imp_file_kind", kind) || kind;
          return `<span class="chip mono"><em class="diff-k ${kCls}">${esc(kLbl)}</em>${esc(fp)}</span>`;
        }).join("");
        const linesBadge = typeof scope.lines === "number" ? `<span class="chip mono">${esc(T("imp_lines", scope.lines))}</span>` : "";
        changesHtml = `<div class="imp-row"><span class="imp-lbl">${esc(T("imp_changes"))}</span><div class="chips">${chips}${linesBadge}</div></div>`;
      }
    } else if (Array.isArray(scope.files) && scope.files.length) {
      const linesBadge = typeof scope.lines === "number" ? `<span class="chip mono">${esc(T("imp_lines", scope.lines))}</span>` : "";
      changesHtml = `<div class="imp-row"><span class="imp-lbl">${esc(T("imp_changes"))}</span><div class="chips">${scope.files.map((fp) => `<span class="chip mono">${esc(fp)}</span>`).join("")}${linesBadge}</div></div>`;
    } else if (scope.ok === false && scope.reason) {
      changesHtml = `<div class="imp-row"><span class="imp-lbl">${esc(T("imp_changes"))}</span><span class="chip bad">${esc(scope.reason)}</span></div>`;
    }

    // 各轮取舍表（有指标时）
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
        const compareNote = compared ? `<div class="muted">${esc(comparison.count)} ${lang === "zh" ? "组" : "cases"} · ${esc(compared + exceptionNote)}</div>` : "";
        const decChip = isBase
          ? `<span class="chip">${esc(T("imp_round_base"))}</span>`
          : r.kept
            ? `<span class="chip ok">${esc(T("imp_kept"))}</span>`
            : `<span class="chip warn">${esc(T("imp_reverted"))}</span>`;
        // 触发轮只提示“下一轮换思路”，真正换了思路的那一轮在“尝试了什么”前标 chip。
        const pivotTag = r.pivot
          ? ` <span class="muted" title="${esc(typeof r.pivot === "string" ? r.pivot : T("imp_pivot_next"))}">→ ${esc(T("imp_pivot_next"))}</span>`
          : r.fork
            ? ` <span class="chip indigo" title="${esc(typeof r.fork === "string" ? r.fork : T("imp_fork_tag"))}">${esc(T("imp_fork_tag"))}</span>`
            : "";
        const appliedTag = r.pivot_applied === true ? `<span class="chip indigo">${esc(T("imp_pivot_tag"))}</span> ` : "";
        return `<tr>
          <td class="mono col-round">${esc(rLbl)}</td>
          <td class="col-attempt">${appliedTag}${esc(attemptVal)}</td>
          <td class="mono col-metric">${esc(metricVal)}</td>
          <td class="col-decision">${decChip}</td>
          <td class="col-reason">${esc(r.reason || "—")}${pivotTag}${compareNote}${comparisonCoverage(comparison)}</td>
        </tr>`;
      }).join("");
      const earlyStop = imp.early_stop_reason || (rounds.find((r) => r.early_stop) || {}).early_stop || "";
      roundsHtml = `<div class="imp-sub">
        <div class="imp-lbl">${esc(T("imp_rounds_title"))}</div>
        <div class="table-wrap"><table class="rounds-table">
          <thead><tr><th>${esc(T("imp_col_round"))}</th><th>${esc(T("imp_col_attempt"))}</th><th>${esc(T("imp_col_metric"))}</th><th>${esc(T("imp_col_decision"))}</th><th>${esc(T("imp_col_reason"))}</th></tr></thead>
          <tbody>${bodyRows}</tbody>
        </table></div>
        ${earlyStop ? `<p class="early-stop-note">${esc(T("imp_early_stop"))}${esc(earlyStop)}</p>` : ""}
      </div>`;
    }

    // 验证 + 交叉审查
    const ver = mapVerification(imp.verification);
    const rolledBack = imp.status === "failed" && String(imp.verification).startsWith("已回退");
    if (rolledBack) {
      ver.cls = "warn";
      ver.label = lang === "zh" ? imp.verification : "Reverted, no candidate to accept";
    }
    if (p.metric?.sampling === "python_timeit_v1" && String(imp.verification).startsWith("无自动验证")) {
      if (rounds.some((r) => r.kept && r.round > 0 && r.mad_ms != null)) {
        ver.label = lang === "zh" ? "已核对计时样例，仍需人工验收" : "Timing cases checked, manual acceptance required";
      } else if (imp.status === "failed") {
        ver.label = lang === "zh" ? "未保留改动，无需验收" : "Reverted, no review needed";
      }
    }
    const rev = (imp.review && typeof imp.review === "object") ? imp.review : null;
    const revKey = rev && rev.verdict ? String(rev.verdict) : "pending";
    const revCls = revKey === "pass" ? "ok" : revKey === "rework" ? "warn" : revKey === "reject" ? "bad" : "";
    const revLbl = rolledBack && !rev ? (lang === "zh" ? "未送审" : "Skipped") : TM("imp_review_verdict", revKey);
    const issues = (rev && Array.isArray(rev.issues)) ? rev.issues : [];
    const issuesHtml = rev
      ? (issues.length
        ? `<ul class="review-issues">${issues.map((it) => {
          const sev = mapSeverity(it && it.severity);
          return `<li><span class="chip ${sev.cls}">${esc(sev.label)}</span><span>${esc((it && it.message) || "")}</span></li>`;
        }).join("")}</ul>`
        : `<p class="muted" style="font-size:12.5px">${esc(T("imp_review_none"))}</p>`)
      : "";

    const logBtn = imp.failed_log
      ? `<button class="btn" data-act="file" data-path="${esc(imp.failed_log)}" data-title="${esc(T("failed_log"))}">${esc(T("failed_log"))}</button>`
      : "";
    const summary = imp.status === "partial" && / --max-(calls|input-chars) \d+/.test(imp.resume_cmd || "")
      ? T("resume_budget") : imp.summary;
    const verRevHtml = `<div class="imp-vr">
      <div class="imp-vr-row">
        <span class="imp-lbl">${esc(T("imp_verify_title"))}</span><span class="chip ${ver.cls} strong">${esc(ver.label)}</span>${logBtn}
        <span class="imp-lbl" style="margin-left:10px">${esc(T("imp_review_title"))}</span><span class="chip ${revCls} strong">${esc(revLbl)}</span>
      </div>
      ${issuesHtml}
    </div>`;

    // 人工验收（最多 3 条）
    const manualItems = (Array.isArray(imp.manual_acceptance) && imp.manual_acceptance.length ? imp.manual_acceptance : (p.manual_acceptance || [])).slice(0, 3);
    const manualHtml = !imp.action_blocked && !rolledBack && manualItems.length ? `<div class="imp-sub">
      <div class="imp-lbl">${esc(T("imp_manual_title"))}</div>
      <ul class="plain-list">${manualItems.map((m) => `<li>${esc(m)}</li>`).join("")}</ul>
    </div>` : "";

    // 技术细节（仅未清理时显示工作树路径 + 高级：原始数据）
    const techLines = [];
    if (!imp.worktree_cleaned && imp.worktree) {
      techLines.push(`<div class="tech-kv"><span>${esc(T("imp_worktree"))}</span><code class="mono">${esc(imp.worktree)}</code></div>`);
    } else if (imp.worktree_cleaned) {
      techLines.push(`<div class="tech-kv"><span>${esc(T("imp_worktree"))}</span><span class="muted">${esc(T("imp_worktree_cleaned"))}</span></div>`);
    }
    if (imp.adopted_branch) {
      techLines.push(`<div class="tech-kv"><span>${esc(T("imp_adopted_branch"))}</span><code class="mono">${esc(imp.adopted_branch)}</code></div>`);
    } else if (!imp.worktree_cleaned && imp.branch) {
      techLines.push(`<div class="tech-kv"><span>${esc(T("imp_branch"))}</span><code class="mono">${esc(imp.branch)}</code></div>`);
    }
    if (imp.final_commit) {
      techLines.push(`<div class="tech-kv"><span>${esc(T("imp_commit"))}</span><code class="mono">${esc(String(imp.final_commit).slice(0, 12))}</code></div>`);
    }
    if (Array.isArray(imp.calls) && imp.elapsed_seconds != null) {
      techLines.push(`<div class="tech-kv"><span>${esc(T("imp_tech_details"))}</span><span class="muted mono">${esc(T("imp_calls_stat", imp.calls.length, imp.elapsed_seconds))}</span></div>`);
    }
    const techFold = `<details class="fold imp-tech">
      <summary><span>${esc(T("imp_tech_details"))}</span></summary>
      <div class="imp-tech-body">
        ${techLines.join("")}
        <details class="fold imp-raw">
          <summary><span>${esc(T("imp_raw_data"))}</span></summary>
          <pre class="doc-pre">${esc(JSON.stringify(imp, null, 2))}</pre>
        </details>
      </div>
    </details>`;

    return `<section class="imp-box">
      <div class="imp-head">
        <div class="chips"><strong class="imp-title">${esc(T("imp_title"))}</strong><span class="chip ${stageInfo.chipCls} strong">${esc(stageInfo.chipLabel)}</span></div>
        ${evBtn}
      </div>
      ${tamperBanner}
      ${summary && !imp.action_blocked && !imp.tamper_warning && !["adopted", "failed"].includes(imp.status) ? `<p class="imp-summary">${esc(summary)}</p>` : ""}
      ${changesHtml}
      ${roundsHtml}
      ${verRevHtml}
      ${manualHtml}
      ${techFold}
    </section>`;
  }

  function renderPlansTab(v) {
    const plans = planQueue(v).sort((a, b) => a.rank - b.rank);
    if (!plans.length) {
      return `<div class="slot-empty"><h3>${esc(T("plan_empty_title"))}</h3><p>${esc(T("plan_empty_body"))}</p></div>`;
    }
    return `<div class="sec-title"><h2>${esc(T("plan_title"))}</h2><small>${plans.length} 份方案</small></div><div class="action-list">${plans.map(({ p, imp }) => {
      const stageInfo = planStageInfo(p, imp);
      const srcChip = p.patrol_change_id
        ? `<span class="chip indigo mono">${esc(T("plan_source_patrol"))} ${esc(p.patrol_change_id)}</span>`
        : p.candidate_id ? `<span class="chip mono">${esc(T("plan_source_cand"))} ${esc(p.candidate_id)}</span>` : "";
      const timeChip = p.decided_at ? `<span class="chip">${esc(mdhm(p.decided_at))}</span>` : "";
      const staleHead = p.approve_cmd ? T("plan_stale") : T("plan_stale_unapprovable");
      const showStaleBanner = !imp && p.status === "stale";
      const showRejectedBanner = !imp && p.status === "rejected";
      const nextStepHtml = renderPlanNextStep(v, p, imp);
      const impHtml = imp ? renderImprovementSection(p, imp, stageInfo) : "";
      const scopeChecksHtml = renderPlanScopeAndChecks(p);
      const contextHtml = renderPlanContext(p, !imp);
      const planBodyHtml = (imp || p.status === "rejected")
        ? `<details class="fold plan-more"><summary><span>${esc(T("plan_more_details"))}</span></summary><div class="plan-more-body">${scopeChecksHtml}${contextHtml}</div></details>`
        : `${scopeChecksHtml}${contextHtml}`;
      const rejectRow = (!imp && v.status !== "running" && p.reject_cmd && p.status !== "rejected")
        ? `<div class="plan-reject-foot">${cmdRow(p.reject_cmd, T("reject_cmd"))}</div>`
        : "";

      return `<article class="slot-card plan-card">
        <header>
          <div><h3>${esc(p.id)} · ${esc(p.title)}</h3><div class="muted mono" style="font-size:11.5px">基线 ${esc(p.baseline_head ? String(p.baseline_head).slice(0, 10) : "无")}${p.content_digest ? ` · 指纹 ${esc(p.content_digest.slice(0, 12))}` : ""}</div></div>
          <div class="chips"><span class="chip ${stageInfo.chipCls} strong">${esc(stageInfo.chipLabel)}</span>${srcChip}${timeChip}${p.md_file ? `<button class="btn" data-act="file" data-path="${esc(p.md_file)}" data-title="${esc(p.id)}">${esc(T("view_plan_md"))}</button>` : ""}</div>
        </header>
        ${renderPlanFlow(stageInfo)}
        ${showStaleBanner ? `<div class="banner bad" style="margin-top:2px"><div class="banner-icon">!</div><div class="banner-body"><b>${esc(staleHead)}</b>${p.stale_reason ? `<p>${esc(p.stale_reason)}</p>` : ""}</div></div>` : ""}
        ${showRejectedBanner ? `<div class="banner warn" style="margin-top:2px"><div class="banner-icon">✕</div><div class="banner-body"><b>${esc(T("plan_rejected_note"))}</b>${p.reject_reason ? `<p>${esc(p.reject_reason)}</p>` : ""}</div></div>` : ""}
        ${nextStepHtml}
        ${impHtml}
        ${planBodyHtml}
        ${rejectRow}
      </article>`;
    }).join("")}</div>`;
  }

  function renderReportTab(v) {
    const text = (v.report || {}).markdown || "";
    if (!text) {
      if (v.patrol && v.patrol.patrol_md) {
        return `<div class="slot-empty"><h3>${esc(T("view_patrol_md"))}</h3><p>${esc(T("patrol_actions_note"))}</p><button class="btn primary" data-act="file" data-path="${esc(v.patrol.patrol_md)}" data-title="patrol.md">${esc(T("view_patrol_md"))}</button></div>`;
      }
      return `<div class="slot-empty"><h3>${esc(T("tab_report"))}</h3><p>当前尚未生成有效报告。</p></div>`;
    }
    return `<div class="doc"><div class="md">${md(text, verifiedUrlSet(v))}</div></div>`;
  }

  // ---------- 右栏：项目画像与风险 ----------
  function renderRail(v) {
    const p = v.profile || {};
    const git = p.git || {};
    const coverage = p.excerpt_coverage;
    const usage = v.state?.model_usage;
    const dirtyLabel = git.dirty === true ? T("dirty_yes") : git.dirty === false ? T("dirty_no") : T("dirty_unk");
    const langs = Object.entries(p.languages || {}).sort((a, b) => (b[1].lines || 0) - (a[1].lines || 0));
    const totalLines = langs.reduce((s, [, d]) => s + (Number(d.lines) || 0), 0) || 1;
    const langBar = langs.length ? `<div class="lang-bar">${langs.map(([, d], i) => `<i style="width:${Math.max(2, Math.round(((d.lines || 0) / totalLines) * 100))}%;background:${LANG_COLORS[i % LANG_COLORS.length]}"></i>`).join("")}</div>
      <div class="legend">${langs.slice(0, 6).map(([k, d], i) => `<span><i style="background:${LANG_COLORS[i % LANG_COLORS.length]}"></i>${esc(k)} ${esc(d.lines || 0)}</span>`).join("")}</div>` : '<span class="muted">—</span>';

    const risks = [];
    const seenRisk = new Set();
    const pushRisk = (bad, text) => { if (!seenRisk.has(text)) { seenRisk.add(text); risks.push({ bad, text }); } };
    const scanRef = (prefix, ref) => {
      if (!ref) return;
      if (ref.license_level === "danger") pushRisk(true, `${prefix} · ${ref.name || "参考"}：${ref.license_risk || "GPL/AGPL 许可警示"}`);
      else if (ref.archived || ref.maintenance_level === "danger") pushRisk(false, `${prefix} · ${ref.name || "参考"}：${ref.maintenance_risk || "仓库已归档或长期未维护"}`);
    };
    for (const item of ((v.report || {}).items || [])) for (const ref of (item.refs || [])) scanRef(item.id, ref);
    for (const ch of ((v.patrol || {}).changes || [])) scanRef(ch.id || "巡逻", ch.ref);
    for (const pl of (v.plans || [])) for (const ref of (pl.refs || [])) scanRef(pl.id, ref);
    const riskHtml = risks.length ? risks.slice(0, 8).map((rk) => `<div class="risk-item ${rk.bad ? "" : "warn"}">${esc(rk.text)}</div>`).join("") : `<p class="muted" style="font-size:12px">${esc(T("no_risks"))}</p>`;

    const fileEntries = [
      ["report_md", "report.md"], ["patrol_md", "patrol.md"], ["patrol_json", "patrol.json"],
      ["patrol_checkpoint_json", "patrol_checkpoint.json"], ["plan_approvals_json", "plan_approvals.json"],
      ["events_jsonl", "events.jsonl"], ["log_txt", "log.txt"], ["queries_json", "queries.json"], ["state_json", "state.json"],
    ].filter(([k]) => (v.files || {})[k]);
    const filesHtml = fileEntries.map(([k, lbl]) => `<button class="file-btn" data-act="file" data-path="${esc(v.files[k])}" data-title="${esc(lbl)}"><span class="mono">${esc(lbl)}</span><span class="muted">→</span></button>`).join("");

    return `
      <div class="panel">
        <h4>${esc(T("rail_profile"))}</h4>
        <div class="stat-card">
          <div class="stat-kv"><span>${esc(T("f_files"))}</span><b class="mono">${esc(p.files ?? "—")}</b></div>
          <div class="stat-kv"><span>${esc(T("f_lines"))}</span><b class="mono">${esc(p.lines ?? "—")}</b></div>
          ${coverage ? `<div class="stat-kv"><span>${lang === "zh" ? "含正文摘录" : "With excerpts"}</span><b class="mono">${esc(coverage.files)}/${esc(coverage.total)}</b></div>` : ""}
          ${coverage?.indexed_only ? `<div class="stat-kv"><span>${lang === "zh" ? "仅列路径" : "Paths only"}</span><b class="mono">${esc(coverage.indexed_only)}</b></div>` : ""}
          ${usage ? `<div class="stat-kv"><span>${lang === "zh" ? "本次模型调用" : "Model calls"}</span><b class="mono">${esc(usage.calls)}</b></div><div class="stat-kv"><span>${lang === "zh" ? "输入字符" : "Input characters"}</span><b class="mono">${esc(usage.input_chars)}</b></div>` : ""}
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
    // S1 + N7：报告失效或原候选已不存在时关闭旧抽屉；若仍在且运行状态/警报变化则立刻同步重绘抽屉清除失效操作按钮
    if (S.drawer && S.drawer.kind === "item") {
      const items = (S.view.report && S.view.report.items) || [];
      if (!S.view.report || !items.some((x) => x.id === S.drawer.itemId)) closeDrawer();
      else openItemDrawer(S.drawer.itemId, S.drawer.active);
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

  function openItemDrawer(cid, activeTab = "overview") {
    const item = (((S.view || {}).report || {}).items || []).find((x) => x.id === cid);
    if (!item) return;
    const canPlan = canPlanItem(S.view, item);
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
      ${canPlan ? `<div class="kv-item"><div class="k">${esc(T("plan_cmd_label"))}</div><div class="v">${cmdRow(item.next_cmd, T("copy"), { primary: true })}</div></div>` : ""}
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
    }, activeTab, { kind: "item", itemId: cid });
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
      Object.assign(S, { current: id, view: null, stamp: "", sig: "", tab: tab || "actions", explicitTab: !!tab, loadError: "" });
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
          selectRun(hit, S.explicitTab ? S.tab : "");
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
      const isFirstView = !S.view;
      S.view = d; S.stamp = d.stamp; S.sig = sig; S.loadError = "";
      if (isFirstView && !S.explicitTab && d.kind === "patrol" && !d.report) {
        S.tab = "patrol";
        setHash();
      }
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
    else if (act === "tab") {
      if (!S.view) return;
      S.tab = a.dataset.tab; S.explicitTab = true; setHash(); renderTabs(S.view); renderView();
      if (a.dataset.review) $("#view .plan-card")?.scrollIntoView({ block: "start" });
    }
    else if (act === "item") openItemDrawer(a.dataset.id);
    else if (act === "file") openDrawer({ title: a.dataset.title || a.dataset.path, sub: a.dataset.path, tabs: [{ id: "file", label: T("d_file"), path: a.dataset.path }] }, "file");
    else if (act === "dtab") { if (S.drawer) { S.drawer.active = a.dataset.id; renderDrawer(); } }
    else if (act === "close") closeDrawer();
    else if (act === "toggle-cmds") {
      const box = a.closest(".plan-checks");
      if (!box) return;
      const items = $$("details.check-item", box);
      const openAll = items.some((el) => !el.open);
      items.forEach((el) => { el.open = openAll; });
      a.textContent = openAll ? T("plan_collapse_all_cmds") : T("plan_expand_all_cmds");
    } else if (act === "copy") {
      const txt = a.dataset.copy || "";
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(txt).then(() => {
          const label = a.dataset.originalLabel || a.textContent;
          a.dataset.originalLabel = label;
          a.textContent = T("copy_ok");
          clearTimeout(a.copyTimer);
          a.copyTimer = setTimeout(() => { a.textContent = label; }, 1500);
          toast(T("copied"));
        }, () => toast(txt));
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
      S.explicitTab = !!h.tab;
      pollRuns();
      return;
    }
    const tab = h.tab || "actions";
    if (tab !== S.tab && S.view) { S.tab = tab; S.explicitTab = !!h.tab; renderTabs(S.view); renderView(); }
  });

  applyTheme(); applyI18n(); renderEmpty();
  pollRuns();
  if (S.current && !S.requestedRun) pollRun("switch");
  setInterval(pollRuns, 5000);
  setInterval(() => pollRun(false), 2000);
  setInterval(() => pollRun("refresh"), 30000);
})();
