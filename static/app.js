const state = {
  targetNode: localStorage.getItem("gms_monitor_target") || "",
  selectedSuite: "",
  selectedRun: "",
  intervalSec: 8,
  countdown: 8,
  filterStatus: "all",
  searchQuery: "",
  lastData: null,
  animatedValues: {},
  timerId: null,
  abortController: null,
  reqSeq: 0,
  expandedModules: {},
  activeView: "live",
  historyData: null,
  historySuiteFilter: "all",
  historySearch: "",
  expandedSnapshots: {},
  manualPinRun: false,
  pageSize: 50,
  currentPage: 1,
  lang: localStorage.getItem("gms_monitor_lang") || "zh",
};

const I18N_DICT = {
  zh: {
    appTitle: "Google GMS/xTS 实时进度看板",
    subtitle: "自动扫描 CTS · CTS-on-GSI · VTS · STS · GTS",
    connecting: "正在连接监控服务...",
    nodeLabel: "监控节点 (IP / user@IP)",
    nodePlaceholder: "本机 (或输入远端 IP)",
    connect: "连接",
    local: "本机",
    runLabel: "测试批次",
    refreshLabel: "自动刷新",
    sec5: "每 5 秒",
    sec8: "每 8 秒",
    sec10: "每 10 秒",
    paused: "已暂停",
    tabLive: "实时看板",
    tabGuide: "准备事项",
    tabHistory: "历史报告",
    pipelineTitle: "测试执行阶段流水线",
    overallProgress: "整体模块进度",
    runStatus: "运行状态",
    elapsedTime: "已运行时间",
    totalCases: "总用例统计",
    modulePct: "模块完成进度",
    activeModule: "当前测试模块",
    noActiveModule: "当前没有正在运行的模块",
    caseDist: "用例结果分布",
    moduleBreakdown: "模块执行明细",
    histTotalRuns: "历史测试报告总数",
    histLatestRate: "最近一次通过率",
    histSuiteTypes: "覆盖套件类型",
    histLatestCases: "最近报告总用例",
    historyReports: "历史报告 (History Reports)",
    historySearchPlaceholder: "搜索设备、Build 或时间...",
    colType: "类型 / 来源",
    colTimeRange: "开始时间 → 结束时间",
    colDeviceBuild: "设备 / Build",
    colModProgress: "模块进度",
    colTotalCases: "总用例",
    colPassRate: "通过率",
    colActions: "明细",
    langBtn: "中文 / EN",
  },
  en: {
    appTitle: "Google GMS/xTS Real-time Progress Dashboard",
    subtitle: "Auto-scan CTS · CTS-on-GSI · VTS · STS · GTS",
    connecting: "Connecting to monitor service...",
    nodeLabel: "Monitor Node (IP / user@IP)",
    nodePlaceholder: "local (or remote IP)",
    connect: "Connect",
    local: "Local",
    runLabel: "Test Run",
    refreshLabel: "Auto Refresh",
    sec5: "Every 5s",
    sec8: "Every 8s",
    sec10: "Every 10s",
    paused: "Paused",
    tabLive: "Live Dashboard",
    tabGuide: "Setup Guide",
    tabHistory: "History Reports",
    pipelineTitle: "Execution Stage Pipeline",
    overallProgress: "Overall Module Progress",
    runStatus: "Status",
    elapsedTime: "Elapsed Time",
    totalCases: "Total Cases",
    modulePct: "Module Completion",
    activeModule: "Active Module",
    noActiveModule: "No module currently running",
    caseDist: "Case Distribution",
    moduleBreakdown: "Module Breakdown",
    histTotalRuns: "Total History Runs",
    histLatestRate: "Latest Pass Rate",
    histSuiteTypes: "Covered Suites",
    histLatestCases: "Latest Run Cases",
    historyReports: "History Reports",
    historySearchPlaceholder: "Search device, Build or time...",
    colType: "Type / Source",
    colTimeRange: "Start → End Time",
    colDeviceBuild: "Device / Build",
    colModProgress: "Modules",
    colTotalCases: "Total Cases",
    colPassRate: "Pass Rate",
    colActions: "Actions",
    langBtn: "EN / 中文",
  },
};

function applyI18n() {
  const lang = state.lang === "en" ? "en" : "zh";
  const dict = I18N_DICT[lang];
  document.documentElement.lang = lang === "en" ? "en" : "zh-CN";
  document.title = dict.appTitle;
  document.querySelectorAll("[data-i18n]").forEach((el) => {
    const key = el.dataset.i18n;
    if (dict[key] !== undefined) el.textContent = dict[key];
  });
  const nodeInput = document.getElementById("node-input");
  if (nodeInput) nodeInput.placeholder = dict.nodePlaceholder;
  const histSearch = document.getElementById("history-search");
  if (histSearch) histSearch.placeholder = dict.historySearchPlaceholder;
  const langBtn = document.getElementById("lang-toggle-btn");
  if (langBtn) langBtn.textContent = dict.langBtn;
}

function tx(zh, en) {
  return state.lang === "en" ? en : zh;
}

const CIRCUMFERENCE_OVERALL = 2 * Math.PI * 66; // 414.69
const CIRCUMFERENCE_COUNTDOWN = 2 * Math.PI * 15; // 94.25
const CIRCUMFERENCE_DONUT = 2 * Math.PI * 52; // 326.73

function fmtNum(n) {
  return Number(n || 0).toLocaleString("en-US");
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function getNodeHttpOrigin() {
  const t = (state.targetNode || "").trim();
  if (!t || t === "local" || t === "localhost" || t === "127.0.0.1") return "";
  if (t.startsWith("http://") || t.startsWith("https://")) return t.replace(/\/+$/, "");
  if (t.includes(":") && !t.includes("@")) return `http://${t}`;
  const host = t.includes("@") ? t.split("@", 2)[1] : t;
  return `http://${host}:8765`;
}

function buildReportUrl(suiteId, dirName, relPath) {
  if (!suiteId || !dirName || !relPath) return "";
  const cleanRel = relPath.split("/").map(encodeURIComponent).join("/");
  const base = `/report/${encodeURIComponent(suiteId)}/${encodeURIComponent(dirName)}/${cleanRel}`;
  const t = (state.targetNode || "").trim();
  if (!t || t === "local" || t === "localhost" || t === "127.0.0.1") return base;
  return `${base}?target=${encodeURIComponent(t)}`;
}

function fmtDuration(sec) {
  if (!sec || sec <= 0) return "--";
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = Math.floor(sec % 60);
  if (h > 0) return `${h}h ${m}m ${s}s`;
  if (m > 0) return `${m}m ${s}s`;
  return `${s}s`;
}

function fmtMs(ms) {
  if (!ms || ms <= 0) return "--";
  if (ms < 1000) return `${ms}ms`;
  return fmtDuration(Math.round(ms / 1000));
}

function animateNumber(el, target) {
  const id = el.id;
  const start = state.animatedValues[id] ?? 0;
  const end = Number(target || 0);
  if (start === end) {
    el.textContent = fmtNum(end);
    return;
  }
  const duration = 550;
  const startTime = performance.now();
  function step(now) {
    const t = Math.min(1, (now - startTime) / duration);
    const eased = 1 - Math.pow(1 - t, 3);
    const val = Math.round(start + (end - start) * eased);
    el.textContent = fmtNum(val);
    if (t < 1) {
      requestAnimationFrame(step);
    } else {
      state.animatedValues[id] = end;
    }
  }
  requestAnimationFrame(step);
}

function renderSuites(suites, selectedSuite) {
  const nav = document.getElementById("suite-tabs");
  nav.innerHTML = "";
  for (const s of suites) {
    const btn = document.createElement("button");
    const cls = ["suite-tab"];
    if (s.id === selectedSuite) cls.push("active");
    if (s.is_running) cls.push("running");
    else if (s.installed) cls.push("installed");
    else cls.push("not-installed");
    btn.className = cls.join(" ");
    btn.innerHTML = `
      <span class="suite-dot"></span>
      <span>${s.label}</span>
      <span class="suite-count">${s.is_running ? "LIVE" : s.installed ? `${s.result_count} ${tx("结果", "Results")}` : tx("未安装", "Not Installed")}</span>
    `;
    btn.onclick = () => {
      state.selectedSuite = s.id;
      state.selectedRun = "";
      state.manualPinRun = false;
      setHistorySuiteFilter(s.id);
      if (state.activeView === "guide") {
        renderStandaloneGuide(s.id);
      }
      fetchOverview();
    };
    nav.appendChild(btn);
  }
}

function renderRunSelector(runs, selectedRun) {
  const sel = document.getElementById("run-select");
  sel.innerHTML = "";
  if (!runs || runs.length === 0) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = tx("暂无测试记录", "No test runs");
    sel.appendChild(opt);
    return;
  }
  for (const r of runs) {
    const opt = document.createElement("option");
    opt.value = r.run_id;
    opt.textContent = r.label;
    if (r.run_id === selectedRun) opt.selected = true;
    sel.appendChild(opt);
  }
}

function renderDonut(stats) {
  const segGroup = document.getElementById("donut-segments");
  segGroup.innerHTML = "";
  const items = [
    { val: stats.passed || 0, color: "#10b981" },
    { val: stats.failed || 0, color: "#f43f5e" },
    { val: stats.assumption_failure || 0, color: "#f59e0b" },
    { val: stats.ignored || 0, color: "#8b5cf6" },
  ];
  const total = items.reduce((a, b) => a + b.val, 0);
  if (total === 0) return;

  let offset = 0;
  for (const item of items) {
    if (item.val <= 0) continue;
    const len = (item.val / total) * CIRCUMFERENCE_DONUT;
    const circle = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    circle.setAttribute("cx", "70");
    circle.setAttribute("cy", "70");
    circle.setAttribute("r", "52");
    circle.setAttribute("class", "donut-seg");
    circle.setAttribute("stroke", item.color);
    circle.setAttribute("stroke-dasharray", `${len} ${CIRCUMFERENCE_DONUT - len}`);
    circle.setAttribute("stroke-dashoffset", String(-offset));
    segGroup.appendChild(circle);
    offset += len;
  }
}

function renderActiveModules(detail) {
  const body = document.getElementById("active-module-body");
  const badge = document.getElementById("active-mod-badge");
  if (!detail || !detail.is_running || !detail.active_modules || detail.active_modules.length === 0) {
    badge.textContent = detail && detail.is_running ? tx("调度中", "SCHEDULING") : tx("已结束 / 空闲", "IDLE / DONE");
    badge.className = detail && detail.is_running ? "badge badge-live" : "badge";
    const hint = detail && detail.current_module_log ? `${tx("最近模块", "Last module")}: ${detail.current_module_log}` : tx("当前没有正在运行的模块", "No module currently running");
    body.innerHTML = `<div class="empty-state">${hint}</div>`;
    return;
  }

  const am = detail.active_modules[0];
  badge.textContent = "RUNNING";
  badge.className = "badge badge-live";
  const aggDone = am.tests_completed || am.live_case_done || 0;
  const aggTotal = am.tests_expected || am.live_case_total || 0;
  const pct = aggTotal > 0 ? Math.min(100, (aggDone / aggTotal) * 100) : 0;
  const estPrefix = am.is_estimated ? "~" : "";
  const estTag = am.is_estimated ? ` <span class="badge" title="${tx("基于历史完成基线估算，随实测自动微调", "Estimated from baseline, auto-refined during run")}">${tx("基线估算", "Baseline Est.")}</span>` : "";
  const subDone = am.live_case_done || 0;
  const subTotal = am.live_case_total || 0;
  const subPct = subTotal > 0 ? Math.min(100, (subDone / subTotal) * 100) : 0;
  const subHint = am.live_sub_hint && am.live_sub_hint !== am.id ? am.live_sub_hint : "";
  const hasSeparateBatch = subTotal > 0 && subTotal !== aggTotal;
  const caseLine = am.live_case_name
    ? `${am.live_case_name} [${am.live_case_status || "RUNNING"}]`
    : tx("正在初始化或等待用例输出...", "Initializing or waiting for test output...");

  body.innerHTML = `
    <div class="active-mod-title">
      <span class="pulse-dot"></span>
      <span>${am.id}${subHint ? ` (${subHint})` : ""}</span>
    </div>
    <div class="sub-progress-row">
      <span>${tx("模块累计进度", "Module Progress")}: <strong>${fmtNum(aggDone)}</strong> / ${estPrefix}${fmtNum(aggTotal)}${estTag}</span>
      <span><strong>${pct.toFixed(1)}%</strong></span>
    </div>
    <div class="sub-bar-wrap">
      <div class="sub-bar-fill" style="width: ${pct.toFixed(2)}%"></div>
    </div>
    ${
      hasSeparateBatch
        ? `<div class="sub-batch-hint">Current Batch (${subHint || "Active"}): <strong>${fmtNum(subDone)}</strong> / ${fmtNum(subTotal)} (${subPct.toFixed(1)}%)</div>`
        : ""
    }
    <div class="live-case-box">${caseLine}</div>
  `;
}

function renderModulesTable(modules) {
  const tbody = document.getElementById("module-tbody");
  const countEl = document.getElementById("visible-mod-count");
  const pagEl = document.getElementById("module-pagination");
  if (!modules || modules.length === 0) {
    countEl.textContent = tx("0 个模块", "0 modules");
    tbody.innerHTML = `<tr><td colspan="7" class="empty-state">${tx("暂无模块记录", "No module records")}</td></tr>`;
    pagEl.innerHTML = "";
    return;
  }

  const q = state.searchQuery.trim().toLowerCase();
  const filtered = modules.filter((m) => {
    if (state.filterStatus === "incomplete") {
      if (m.status !== "incomplete" && m.done !== false) return false;
    } else if (state.filterStatus !== "all" && m.status !== state.filterStatus) {
      return false;
    }
    if (q && !m.id.toLowerCase().includes(q)) return false;
    return true;
  });

  countEl.textContent = `${filtered.length} / ${modules.length} ${tx("个模块", "modules")}`;
  if (filtered.length === 0) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-state">${tx("没有匹配的模块", "No matching modules")}</td></tr>`;
    pagEl.innerHTML = "";
    return;
  }

  const size = state.pageSize > 0 ? state.pageSize : filtered.length;
  const totalPages = Math.max(1, Math.ceil(filtered.length / size));
  if (state.currentPage > totalPages) state.currentPage = totalPages;
  if (state.currentPage < 1) state.currentPage = 1;
  const startIdx = (state.currentPage - 1) * size;
  const endIdx = Math.min(filtered.length, startIdx + size);
  const pageItems = filtered.slice(startIdx, endIdx);

  const rows = pageItems.map((m) => {
    const tagMap = {
      running: `<span class="status-tag tag-running"><span class="pulse-dot"></span>Running</span>`,
      passed: `<span class="status-tag tag-passed">Passed</span>`,
      failed: `<span class="status-tag tag-failed">Failed</span>`,
      incomplete: `<span class="status-tag tag-incomplete">Incomplete</span>`,
    };
    const subs = Array.isArray(m.sub_suites) ? m.sub_suites : [];
    const hasSubs = subs.length > 0;
    const hasReason = Boolean(m.reason);
    const isExpandable = hasSubs || hasReason;
    const isExpanded = Boolean(state.expandedModules[m.id]);
    const doneCount = m.tests_completed || 0;
    const expectedCount = m.tests_expected || 0;
    const totalCell = m.is_running && expectedCount > 0
      ? `${fmtNum(doneCount)} / ${m.is_estimated ? "~" : ""}${fmtNum(expectedCount)}`
      : fmtNum(doneCount || expectedCount);

    const expandPrefix = isExpandable
      ? `<span class="expand-arrow">${isExpanded ? "▾" : "▸"}</span>`
      : "";
    const subBadge = hasSubs
      ? `<span class="sub-count-badge">${subs.length} ${subs.length > 1 ? "Sub-suites" : "Sub-suite"}</span>`
      : "";
    const curDetail = (state.lastData && state.lastData.detail) || {};
    const modReportUrl =
      m.report_file && curDetail.result_dir_name
        ? buildReportUrl(curDetail.suite_id, curDetail.result_dir_name, m.report_file)
        : "";
    const modHtmlLink =
      modReportUrl && (m.tests_failed > 0 || m.status === "incomplete")
        ? `<a href="${modReportUrl}" target="_blank" rel="noopener" class="mod-html-link" onclick="event.stopPropagation()" title="Open module HTML report in a new tab">Report ↗</a>`
        : "";
    const reasonBadge =
      hasReason && !modHtmlLink
        ? `<span class="mod-reason-badge" title="${escapeHtml(m.reason.split("\n")[0])}">Reason ${isExpanded ? "▴" : "▾"}</span>`
        : "";

    let html = `
      <tr class="${isExpandable ? "expandable-row" : ""}" data-mod-id="${isExpandable ? m.id : ""}">
        <td>${tagMap[m.status] || m.status}</td>
        <td class="mod-name-cell" title="${m.id}">${expandPrefix}${m.id}${subBadge}${modHtmlLink}${reasonBadge}</td>
        <td class="num text-pass">${fmtNum(m.tests_passed)}</td>
        <td class="num ${m.tests_failed > 0 ? "text-fail" : ""}">${fmtNum(m.tests_failed)}</td>
        <td class="num">${fmtNum(m.tests_skipped)}</td>
        <td class="num">${totalCell}</td>
        <td class="num">${m.is_running ? "Running" : fmtMs(m.duration_ms)}</td>
      </tr>
    `;

    if (hasSubs && isExpanded) {
      const subRows = subs
        .map((s) => {
          const spct = s.expected > 0 ? Math.min(100, (s.completed / s.expected) * 100) : 0;
          return `
            <tr>
              <td>
                <span class="status-tag ${s.is_running ? "tag-running" : "tag-passed"}">
                  ${s.is_running ? '<span class="pulse-dot"></span>Running' : "Done"}
                </span>
              </td>
              <td>${s.name} ${s.batches > 1 ? `<span class="sub-count-badge">${s.batches} Batches</span>` : ""}</td>
              <td class="num text-pass">${fmtNum(s.passed)}</td>
              <td class="num ${s.failed > 0 ? "text-fail" : ""}">${fmtNum(s.failed)}</td>
              <td class="num">${fmtNum(s.assumption_failure)}</td>
              <td class="num">${fmtNum(s.ignored)}</td>
              <td class="num">${fmtNum(s.completed)} / ${fmtNum(s.expected)} (${spct.toFixed(1)}%)</td>
            </tr>
          `;
        })
        .join("");

      html += `
        <tr class="sub-detail-row">
          <td colspan="7">
            <div class="sub-table-wrap">
              <table class="sub-table">
                <thead>
                  <tr>
                    <th>Status</th>
                    <th>Sub-suite / Batches</th>
                    <th class="num">Passed</th>
                    <th class="num">Failed</th>
                    <th class="num">Assumption Fail</th>
                    <th class="num">Ignored</th>
                    <th class="num">Sub-suite Progress</th>
                  </tr>
                </thead>
                <tbody>${subRows}</tbody>
              </table>
            </div>
          </td>
        </tr>
      `;
    }
    if (hasReason && isExpanded) {
      html += `
        <tr class="sub-detail-row">
          <td colspan="7">
            <div class="reason-box-wrap">
              <div class="reason-box-title">Failure / Incomplete Reason</div>
              <pre class="reason-box">${escapeHtml(m.reason)}</pre>
            </div>
          </td>
        </tr>
      `;
    }
    return html;
  });
  tbody.innerHTML = rows.join("");

  if (state.pageSize === 0 || totalPages <= 1) {
    pagEl.innerHTML = `<span>${tx(`显示第 ${startIdx + 1} - ${endIdx} 条，共 ${filtered.length} 条`, `Showing ${startIdx + 1} - ${endIdx} of ${filtered.length}`)}</span><span></span>`;
  } else {
    pagEl.innerHTML = `
      <span>${tx(`显示第 ${startIdx + 1} - ${endIdx} 条，共 ${filtered.length} 条`, `Showing ${startIdx + 1} - ${endIdx} of ${filtered.length}`)}</span>
      <div class="pagination-controls">
        <button class="page-btn" data-page="1" ${state.currentPage <= 1 ? "disabled" : ""}>${tx("首页", "First")}</button>
        <button class="page-btn" data-page="${state.currentPage - 1}" ${state.currentPage <= 1 ? "disabled" : ""}>${tx("上一页", "Prev")}</button>
        <span class="page-info">${tx(`第 ${state.currentPage} / ${totalPages} 页`, `Page ${state.currentPage} / ${totalPages}`)}</span>
        <button class="page-btn" data-page="${state.currentPage + 1}" ${state.currentPage >= totalPages ? "disabled" : ""}>${tx("下一页", "Next")}</button>
        <button class="page-btn" data-page="${totalPages}" ${state.currentPage >= totalPages ? "disabled" : ""}>${tx("末页", "Last")}</button>
      </div>
    `;
  }
}

const STAGE_HELP_INFO = {
  SETUP: {
    title: "SETUP · 环境与动态下载准备",
    what: "检测设备连接、系统属性与基线状态，并按设备 Mainline 版本下载 MCTS 所需测试包。",
    scope: "前置检查，不计入模块测试总数。",
  },
  STATIC_XTS: {
    title: "STATIC_XTS · 静态 CTS 主测试",
    what: "打包在 CTS 工具内的核心兼容性测试套件，验证 Android 基础系统能力。",
    scope: "涵盖 Framework API、GPU 图形 (CtsDeqpTestCases)、音视频媒体、Camera、传感器、权限与安全策略等（1,100+ 模块）。",
  },
  MCTS: {
    title: "MCTS · Mainline 动态模块测试",
    what: "针对可通过 Google Play 独立更新的 Project Mainline 系统组件进行动态测试。",
    scope: "涵盖 Media/Codec、AdServices 隐私沙盒、Permission、DNSResolver/网络、Wi-Fi、Bluetooth、Statsd、HealthFitness 等（约 140+ 模块）。",
  },
  MOBLY: {
    title: "MOBLY · Mobly Python 专项测试",
    what: "基于 Google Mobly (Python) 框架运行的跨端/硬件专项自动化测试。",
    scope: "当前主要执行 CtsNpuManagerMoblyTestCases，用于验证 NPU / NNAPI 硬件加速与推理管理接口。",
  },
  TEARDOWN: {
    title: "TEARDOWN · 报告汇总与归档",
    what: "在所有测试阶段结束后，统一汇总结果并生成正式报告。",
    scope: "合并 STATIC_XTS + MCTS + MOBLY 结果，输出最终 test_result.xml 与 .zip 归档。",
  },
};

const SUITE_GUIDE_INFO = {
  cts: {
    title: "CTS (Compatibility Test Suite) 准备事项",
    source: [
      "测试包：在 source.android.com 官网下载对应版本的 android-cts 与 android-cts-media。",
      "媒体素材：解压 media 包后运行 ./copy_media.sh all 推入设备，避免媒体用例缺文件失败。",
    ],
    device: [
      "开启开发者选项与 USB 调试，关闭锁屏密码 / PIN（设为无锁屏）。",
      "连接稳定可访问 Google 服务的外网 Wi-Fi，开启屏幕常亮（Stay awake）。",
    ],
    run: [
      "进入 android-cts/tools 启动 ./cts-tradefed。",
      "若设备有已知重启模块问题可先排除后跑全量，跑完后统一补测。",
    ],
  },
  vts: {
    title: "VTS (Vendor Test Suite) 准备事项",
    source: [
      "自测调试：可在 AOSP 源码中执行 m vts 编译，或从 ci.android.com 获取。",
      "正式认证：必须使用 Google 官方发布的正式版 VTS 包。",
    ],
    device: [
      "设备需处于 Bootloader 已解锁（unlocked）状态，确保 fastboot / fastbootd 命令可用。",
      "部分用例需刷入官方 AOSP GSI system.img（保留原 vendor），并开启 USB 调试与 Root 权限（userdebug）。",
    ],
    run: [
      "确认 adb 与 fastboot 环境变量路径正确、USB 直连主机避免经过不稳定 Hub。",
      "启动 vts-tradefed 后执行 run vts -s &lt;serial&gt;。",
    ],
  },
  sts: {
    title: "STS (Security Test Suite) 准备事项",
    source: [
      "正式安全补丁认证包须从 Google Partner Portal 下载（公开官网通常仅提供开源基线）。",
      "确保 STS 版本与设备 ro.build.version.security_patch 安全补丁日期匹配。",
    ],
    device: [
      "开启 USB 调试并保证 adb 稳定连接，关闭可能拦截测试行为的第三方安全限制。",
      "部分内核/漏洞 PoC 用例可能需要 userdebug 或临时 root 权限（按 STS 指南配置）。",
    ],
    run: [
      "启动 sts-tradefed 后执行 run sts-dynamic-full（或 run sts），避免测试期间手动重启设备。",
      "跑测开始后本看板将自动切换为实时进度展示。",
    ],
  },
  gts: {
    title: "GTS (GMS Test Suite) 准备事项",
    source: [
      "GTS 属于 Google 专有套件，须通过拥有 MADA 授权的 Google Partner Portal 或合作方下载。",
      "确保设备端已完整集成对应版本的 GMS Prebuilt Apps 及 privapp 权限白名单。",
    ],
    device: [
      "设备必须连接稳定可访问 Google 服务的外网 Wi-Fi（部分用例需登录测试 Google 账号）。",
      "保持设备系统时间自动同步、关闭锁屏密码并跳过或完成开机向导。",
    ],
    run: [
      "正式提交建议使用 user 版签名固件；进入 gts-tradefed 执行 run gts -s &lt;serial&gt;。",
      "开始运行后看板会自动隐藏本指南并更新实时统计。",
    ],
  },
  "cts-on-gsi": {
    title: "CTS-on-GSI 准备事项",
    source: [
      "镜像下载：在 developer.android.com/topic/generic-system-image/releases（或 flash.android.com / ci.android.com）获取对应 QPR 的 ARM64 GSI（不带 GMS 版，如 cinnamonbun-qpr2-gsi）。",
      "正式认证提交须使用 Google 签名的正式 GSI system.img；测试工具可直接复用 CTS 包。",
    ],
    device: [
      "进入 fastbootd 通过 fastboot flash system system.img 替换 system 分区（若 super 空间不足先 delete-logical-partition product_a），再执行 fastboot -w 擦除数据，保留原 vendor。",
      "重要：纯正 AOSP GSI 首次开机默认关闭了 USB 调试，需外接屏幕进 Settings → About 连点 Build number 7 次后，手动开启 Developer options → USB debugging 与 Stay awake。",
    ],
    run: [
      "在 cts-tradefed 中执行 run cts-on-gsi -s &lt;serial&gt;。",
      "跑测启动后本页面将自动展示实时模块与用例进度。",
    ],
  },
};

const STAGE_HELP_INFO_EN = {
  SETUP: {
    title: "SETUP · Environment & Dynamic Download",
    what: "Checks device connectivity, system properties, and downloads MCTS packages matching the device Mainline version.",
    scope: "Pre-flight preparation; not counted in total test modules.",
  },
  STATIC_XTS: {
    title: "STATIC_XTS · Static CTS Main Suite",
    what: "Core compatibility suite bundled inside CTS to verify foundational Android platform APIs and HALs.",
    scope: "Covers Framework APIs, GPU (CtsDeqpTestCases), Media, Camera, Sensors, Permissions & Security (1,100+ modules).",
  },
  MCTS: {
    title: "MCTS · Mainline Dynamic Modules",
    what: "Dynamic tests targeting updatable Project Mainline components delivered via Google Play.",
    scope: "Covers Media/Codec, AdServices, Permission, DNSResolver/Network, Wi-Fi, Bluetooth, Statsd, HealthFitness (~140+ modules).",
  },
  MOBLY: {
    title: "MOBLY · Mobly Python Tests",
    what: "Cross-device / hardware-specific automated tests running on the Google Mobly (Python) framework.",
    scope: "Runs modules such as CtsNpuManagerMoblyTestCases for NPU / NNAPI acceleration interfaces.",
  },
  TEARDOWN: {
    title: "TEARDOWN · Report Aggregation & Archive",
    what: "Aggregates results from all completed stages and generates the final official report.",
    scope: "Merges STATIC_XTS + MCTS + MOBLY outputs into test_result.xml and .zip archive.",
  },
};

const SUITE_GUIDE_INFO_EN = {
  cts: {
    title: "CTS (Compatibility Test Suite) Setup Guide",
    source: [
      "Test Package: Download matching android-cts and android-cts-media from source.android.com.",
      "Media Assets: Extract media package and run ./copy_media.sh all to push files to device.",
    ],
    device: [
      "Enable Developer options & USB debugging, disable screen lock / PIN (None).",
      "Connect to Wi-Fi with Google internet access and enable Stay awake.",
    ],
    run: [
      "Enter android-cts/tools and launch ./cts-tradefed.",
      "Exclude known reboot-hanging modules if needed for full run, then retry them separately.",
    ],
  },
  vts: {
    title: "VTS (Vendor Test Suite) Setup Guide",
    source: [
      "Local Debug: Build via `m vts` in AOSP or download from ci.android.com.",
      "Official Certification: Must use the official Google-released VTS package.",
    ],
    device: [
      "Ensure Bootloader is unlocked so fastboot / fastbootd commands work.",
      "Flash official AOSP GSI system.img (keep vendor), and enable USB debugging + Root (userdebug).",
    ],
    run: [
      "Verify adb and fastboot are in PATH and connect directly to host USB.",
      "Launch vts-tradefed and run: run vts -s &lt;serial&gt;.",
    ],
  },
  sts: {
    title: "STS (Security Test Suite) Setup Guide",
    source: [
      "Download official certification STS package from Google Partner Portal.",
      "Match STS version with device ro.build.version.security_patch (SPL).",
    ],
    device: [
      "Enable USB debugging with stable adb connection; disable third-party security blockers.",
      "Some kernel/PoC tests may require userdebug or temporary root per STS guidelines.",
    ],
    run: [
      "Launch sts-tradefed and run: run sts-dynamic-full (or run sts) without manual reboots.",
      "This dashboard automatically switches to real-time progress once tests start.",
    ],
  },
  gts: {
    title: "GTS (GMS Test Suite) Setup Guide",
    source: [
      "GTS is proprietary; download via Google Partner Portal (MADA) or authorized 3PL.",
      "Ensure matching GMS Prebuilt Apps and privapp-permissions whitelist are integrated.",
    ],
    device: [
      "Connect to stable Wi-Fi with Google service access (some tests require a test Google account).",
      "Enable automatic time sync, disable lock screen PIN, and complete or skip OOBE.",
    ],
    run: [
      "Use signed user build for official submission; launch gts-tradefed and run: run gts -s &lt;serial&gt;.",
      "Live stats will appear automatically once execution starts.",
    ],
  },
  "cts-on-gsi": {
    title: "CTS-on-GSI Setup Guide",
    source: [
      "Image: Obtain matching ARM64 GSI (non-GMS) from developer.android.com / Partner Build.",
      "Official submission requires Google-signed GSI system.img; reuse CTS package as the test runner.",
    ],
    device: [
      "Enter fastbootd and run fastboot flash system system.img (if super lacks space, delete-logical-partition product_a first), then fastboot -w while keeping vendor.",
      "Important: Pure AOSP GSI disables USB debugging by default on first boot. Connect a display or pre-authorize adb_keys to enable Developer options → USB debugging & Stay awake.",
    ],
    run: [
      "In cts-tradefed, run: run cts-on-gsi -s &lt;serial&gt;.",
      "Live module and case progress will appear automatically once started.",
    ],
  },
};

function renderGuideContent(card, suiteId, isRunning = false) {
  if (!card) return;
  const guideMap = state.lang === "en" ? SUITE_GUIDE_INFO_EN : SUITE_GUIDE_INFO;
  const info = guideMap[suiteId] || {
    title: `${(suiteId || "xTS").toUpperCase()} ${tx("准备事项", "Setup Guide")}`,
    source: [tx("请将对应的 xTS 测试套件解压放置到 GMS 目录下并确认 tools/results/logs 结构完整。", "Extract the xTS package under GMS root with valid tools/results/logs directories.")],
    device: [tx("开启设备开发者选项、USB 调试并关闭锁屏密码，确保 adb devices 状态为 device。", "Enable Developer options & USB debugging, disable lock screen, and verify `adb devices` shows `device`.")],
    run: [tx("启动对应的 *-tradefed 开始测试后，看板将自动刷新展示实时进度。", "Start the corresponding *-tradefed runner; the dashboard will auto-update live progress.")],
  };
  const badgeText = isRunning ? tx("测试运行中", "Running") : tx("等待测试启动", "Waiting to start");
  const badgeCls = isRunning ? "badge badge-live" : "badge";
  card.innerHTML = `
    <div class="card-header" style="margin-bottom:4px;">
      <h2>${info.title}</h2>
      <span class="${badgeCls}">${badgeText}</span>
    </div>
    <div class="guide-grid">
      <div class="guide-box">
        <div class="guide-box-title">${tx("1. 测试包 / 镜像来源", "1. Package / Image Source")}</div>
        <ul>${info.source.map((x) => `<li>${x}</li>`).join("")}</ul>
      </div>
      <div class="guide-box">
        <div class="guide-box-title">${tx("2. 设备基本配置", "2. Device Setup")}</div>
        <ul>${info.device.map((x) => `<li>${x}</li>`).join("")}</ul>
      </div>
      <div class="guide-box">
        <div class="guide-box-title">${tx("3. 运行与监控提示", "3. Run & Monitor Tips")}</div>
        <ul>${info.run.map((x) => `<li>${x}</li>`).join("")}</ul>
      </div>
    </div>
  `;
}

function renderStandaloneGuide(suiteId) {
  const suites = (state.lastData && state.lastData.suites) || [];
  const meta = suites.find((s) => s.id === suiteId);
  renderGuideContent(
    document.getElementById("standalone-guide-card"),
    suiteId,
    Boolean(meta && meta.is_running)
  );
}

function renderSuiteGuide(suiteId, detail) {
  const card = document.getElementById("suite-guide-card");
  if (detail) {
    card.classList.add("hidden");
    card.innerHTML = "";
    return;
  }
  card.classList.remove("hidden");
  renderGuideContent(card, suiteId, false);
}

function renderPipeline(detail) {
  const card = document.getElementById("pipeline-card");
  const track = document.getElementById("pipeline-track");
  const badge = document.getElementById("pipeline-current-badge");
  const totalTimeEl = document.getElementById("pipeline-total-time");
  const stages = (detail && detail.pipeline_stages) || [];
  if (!detail || stages.length === 0) {
    card.classList.add("hidden");
    track.innerHTML = "";
    return;
  }
  card.classList.remove("hidden");

  totalTimeEl.textContent = `${tx("总运行时间", "Total Time")}: ${detail.pipeline_total_sec ? fmtDuration(detail.pipeline_total_sec) : "--"}`;
  const htmlActionsEl = document.getElementById("report-html-actions");
  if (htmlActionsEl) {
    if (!detail.is_live && detail.result_dir_name && detail.has_html_report) {
      const mainUrl = buildReportUrl(detail.suite_id, detail.result_dir_name, "test_result.html");
      const failUrl = detail.has_failures_html
        ? buildReportUrl(detail.suite_id, detail.result_dir_name, "test_result_failures_suite.html")
        : "";
      htmlActionsEl.innerHTML =
        `<a href="${mainUrl}" target="_blank" rel="noopener" class="report-link-btn">All result report ↗</a>` +
        (failUrl
          ? `<a href="${failUrl}" target="_blank" rel="noopener" class="report-link-btn report-link-fail">Failure result report ↗</a>`
          : "");
      htmlActionsEl.classList.remove("hidden");
    } else {
      htmlActionsEl.innerHTML = "";
      htmlActionsEl.classList.add("hidden");
    }
  }
  const runningStage = stages.find((s) => s.status === "running");
  if (runningStage) {
    badge.textContent = `Stage: ${runningStage.label}`;
    badge.className = "badge badge-live";
  } else if (detail.stage === "TEARDOWN") {
    badge.textContent = "Done · TEARDOWN";
    badge.className = "badge badge-live";
  } else {
    badge.textContent = detail.stage ? `Stage: ${detail.stage}` : "Done / Stopped";
    badge.className = "badge";
  }

  track.innerHTML = "";
  stages.forEach((s, idx) => {
    const node = document.createElement("div");
    const cls = ["stage-node", s.status];
    if (s.run_id) cls.push("clickable");
    if (s.run_id && s.run_id === detail.run_id) cls.push("selected");
    node.className = cls.join(" ");

    const iconHtml =
      s.status === "done"
        ? "✓"
        : s.status === "running"
        ? '<span class="pulse-dot"></span>'
        : s.status === "stopped"
        ? "!"
        : String(s.order);

    const statusText =
      s.status === "done"
        ? s.modules_total > 0
          ? `Done · ${s.modules_done}/${s.modules_total}`
          : "Done"
        : s.status === "running"
        ? s.modules_total > 0
          ? `Running · ${s.modules_done}/${s.modules_total}`
          : "Running"
        : s.status === "stopped"
        ? s.modules_total > 0
          ? `Stopped · ${s.modules_done}/${s.modules_total}`
          : "Stopped"
        : s.desc || "Pending";

    const durHint = s.duration_sec > 0 ? ` (耗时 ${fmtDuration(s.duration_sec)})` : "";
    const helpMap = state.lang === "en" ? STAGE_HELP_INFO_EN : STAGE_HELP_INFO;
    const helpInfo = helpMap[s.key];
    const helpHtml = helpInfo
      ? `<span class="stage-help" tabindex="0" aria-label="${s.label} ${tx("说明", "Info")}">?</span>
         <div class="stage-tooltip">
           <div class="stage-tooltip-title">${helpInfo.title}</div>
           <div class="stage-tooltip-item"><strong>${tx("功能：", "Purpose: ")}</strong>${helpInfo.what}</div>
           <div class="stage-tooltip-item"><strong>${tx("测哪些：", "Scope: ")}</strong>${helpInfo.scope}</div>
         </div>`
      : "";
    node.innerHTML = `
      <div class="stage-icon">${iconHtml}</div>
      <div class="stage-info">
        <div class="stage-name">${s.order}. ${s.label}</div>
        <div class="stage-sub">${statusText}</div>
      </div>
      ${helpHtml}
    `;
    node.title = `${s.label}${s.desc ? ` - ${s.desc}` : ""}${durHint}${s.run_id ? " (点击切换明细)" : ""}`;
    const helpEl = node.querySelector(".stage-help");
    if (helpEl) {
      helpEl.onclick = (e) => e.stopPropagation();
    }
    if (s.run_id) {
      node.onclick = () => {
        state.selectedRun = s.run_id;
        state.manualPinRun = s.status !== "running";
        fetchOverview();
      };
    }
    track.appendChild(node);
  });
}

function renderDeviceStatus(ds) {
  const bar = document.getElementById("device-status-bar");
  if (!bar) return;
  if (!ds || !ds.connected || !Array.isArray(ds.devices) || ds.devices.length === 0) {
    bar.innerHTML = `<span class="dev-chip chip-muted">${tx("ADB 设备未连接", "No ADB device connected")}</span>`;
    return;
  }
  bar.innerHTML = ds.devices.map((d) => {
    const btClass = d.build_type === "user" ? "chip-ok" : "chip-warn";
    const rootClass = d.rooted ? "chip-warn" : "chip-ok";
    const rootText = d.rooted ? tx("已 Root", "Rooted") : tx("未 Root", "Non-Root");
    const gsiClass = d.is_google_gsi ? "chip-ok" : "chip-muted";
    const tags = d.system_tags || "unknown";
    const tagsClass = tags === "release-keys" ? "chip-ok" : "chip-warn";
    const tip = escapeHtml(d.system_fingerprint || "");
    const gsiText = d.is_google_gsi ? d.gsi_label : (d.gsi_label || "").replace(/^非GSI/, tx("非GSI", "Non-GSI"));
    return (
      `<span class="dev-chip chip-info" title="${tip}">${tx("设备", "Device")}: ${escapeHtml(d.serial)}</span>` +
      `<span class="dev-chip ${btClass}">${escapeHtml(d.build_type)}</span>` +
      `<span class="dev-chip ${rootClass}">${rootText}</span>` +
      `<span class="dev-chip dev-chip-fp ${tagsClass}" title="ro.system.build.fingerprint">${escapeHtml(d.system_fingerprint || tags)}</span>` +
      `<span class="dev-chip ${gsiClass}" title="${tip}">${escapeHtml(gsiText)}</span>`
    );
  }).join("");
}

function renderDashboard(data) {
  const detail = data.detail;
  // Auto-follow next live phase (e.g. STATIC_XTS -> MCTS) unless user manually pinned a finished stage
  if (
    !state.manualPinRun &&
    detail &&
    detail.is_live &&
    !detail.is_running &&
    state.selectedRun === detail.run_id
  ) {
    const nextLive = (data.available_runs || []).find((r) => r.is_running && r.run_id !== detail.run_id);
    if (nextLive) {
      state.selectedRun = nextLive.run_id;
      fetchOverview();
      return;
    }
  }

  state.lastData = data;
  state.selectedSuite = data.selected_suite;
  state.selectedRun = data.selected_run;

  renderDeviceStatus(data.device_status);
  renderSuites(data.suites || [], data.selected_suite);
  renderRunSelector(data.available_runs || [], data.selected_run);
  if (state.activeView === "guide") {
    renderStandaloneGuide(data.selected_suite);
  }

  document.getElementById("footer-root").textContent = `${tx("节点", "Node")}: ${data.node_target || "local"} (${data.node_mode || "local"}) · GMS Root: ${data.gms_root}`;
  document.getElementById("footer-updated").textContent = `${tx("最后更新", "Updated")}: ${new Date().toLocaleTimeString()}`;

  const pill = document.getElementById("global-status-pill");
  const pillText = document.getElementById("global-status-text");
  const nodeTag = data.node_target && data.node_target !== "local" ? `[${data.node_target}] ` : "";

  if (!detail) {
    renderPipeline(null);
    renderSuiteGuide(data.selected_suite, null);
    pill.className = "status-pill idle";
    pillText.textContent = `${nodeTag}${data.selected_suite.toUpperCase()} ${tx("暂无测试数据", "No test data")}`;
    document.getElementById("overall-pct").textContent = "0.0%";
    document.getElementById("linear-pct-text").textContent = "0.0%";
    document.getElementById("modules-fraction").textContent = `0 / 0 ${tx("模块", "modules")}`;
    document.getElementById("overall-ring").style.strokeDashoffset = String(CIRCUMFERENCE_OVERALL);
    document.getElementById("overall-linear-bar").style.width = "0%";
    document.getElementById("device-badge").textContent = `${tx("设备", "Device")}: --`;
    document.getElementById("run-state-text").textContent = tx("未开始", "Not started");
    document.getElementById("elapsed-text").textContent = "--";
    document.getElementById("total-cases-text").textContent = "0";
    document.getElementById("pass-rate-badge").textContent = `${tx("通过率", "Pass Rate")} --`;

    const zeroStats = { passed: 0, failed: 0, assumption_failure: 0, ignored: 0 };
    animateNumber(document.getElementById("stat-passed"), 0);
    animateNumber(document.getElementById("stat-failed"), 0);
    animateNumber(document.getElementById("stat-assume"), 0);
    animateNumber(document.getElementById("stat-ignored"), 0);
    document.getElementById("leg-pass").textContent = "0";
    document.getElementById("leg-fail").textContent = "0";
    document.getElementById("leg-assume").textContent = "0";
    document.getElementById("leg-ignore").textContent = "0";
    renderDonut(zeroStats);

    renderActiveModules(null);
    renderModulesTable([]);
    return;
  }

  renderSuiteGuide(data.selected_suite, detail);

  if (detail.is_running) {
    pill.className = "status-pill";
    pillText.textContent = `${nodeTag}${detail.suite_id.toUpperCase()} ${tx("正在运行", "Running")} · ${tx("设备", "Device")} ${detail.device_serial}`;
  } else {
    pill.className = "status-pill idle";
    pillText.textContent = `${nodeTag}${detail.suite_id.toUpperCase()} ${detail.is_live ? tx("已停止", "Stopped") : tx("历史结果", "Result")} · ${tx("设备", "Device")} ${detail.device_serial}`;
  }

  const pct = Number(detail.overall_progress_pct || 0);
  document.getElementById("overall-pct").textContent = `${pct.toFixed(1)}%`;
  document.getElementById("linear-pct-text").textContent = `${pct.toFixed(1)}%`;
  document.getElementById("modules-fraction").textContent = `${detail.modules_done} / ${detail.modules_total} ${tx("模块", "modules")}`;
  const offset = CIRCUMFERENCE_OVERALL * (1 - Math.min(100, pct) / 100);
  document.getElementById("overall-ring").style.strokeDashoffset = String(offset);
  document.getElementById("overall-linear-bar").style.width = `${pct}%`;

  document.getElementById("device-badge").textContent = `${tx("设备", "Device")}: ${detail.device_serial}`;
  document.getElementById("run-state-text").textContent = detail.is_running ? tx("测试进行中", "Running") : tx("已结束", "Finished");
  document.getElementById("elapsed-text").textContent = detail.elapsed_sec ? fmtDuration(detail.elapsed_sec) : "--";

  const stats = detail.stats || {};
  document.getElementById("total-cases-text").textContent = fmtNum(stats.total_cases || 0);
  const totalEvaluated = (stats.passed || 0) + (stats.failed || 0);
  const passRate = totalEvaluated > 0 ? ((stats.passed / totalEvaluated) * 100).toFixed(2) : "--";
  document.getElementById("pass-rate-badge").textContent = `${tx("通过率", "Pass Rate")} ${passRate}%`;

  animateNumber(document.getElementById("stat-passed"), stats.passed || 0);
  animateNumber(document.getElementById("stat-failed"), stats.failed || 0);
  animateNumber(document.getElementById("stat-assume"), stats.assumption_failure || 0);
  animateNumber(document.getElementById("stat-ignored"), stats.ignored || 0);

  document.getElementById("leg-pass").textContent = fmtNum(stats.passed || 0);
  document.getElementById("leg-fail").textContent = fmtNum(stats.failed || 0);
  document.getElementById("leg-assume").textContent = fmtNum(stats.assumption_failure || 0);
  document.getElementById("leg-ignore").textContent = fmtNum(stats.ignored || 0);

  renderDonut(stats);
  renderPipeline(detail);
  renderActiveModules(detail);
  renderModulesTable(detail.modules || []);
}

async function fetchOverview() {
  if (state.abortController) {
    state.abortController.abort();
  }
  const controller = new AbortController();
  state.abortController = controller;
  const seq = ++state.reqSeq;

  const params = new URLSearchParams();
  if (state.targetNode) params.set("target", state.targetNode);
  if (state.selectedSuite) params.set("suite", state.selectedSuite);
  if (state.selectedRun) params.set("run", state.selectedRun);
  try {
    const res = await fetch(`/api/overview?${params.toString()}`, { signal: controller.signal });
    const data = await res.json();
    if (seq !== state.reqSeq) return;
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    renderDashboard(data);
  } catch (err) {
    if (err.name === "AbortError" || seq !== state.reqSeq) return;
    document.getElementById("global-status-pill").className = "status-pill idle";
    document.getElementById("global-status-text").textContent = `连接失败: ${err.message}`;
  }
}

function getNodeHistory() {
  try {
    const raw = localStorage.getItem("gms_monitor_nodes");
    if (raw) {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) return parsed;
    }
  } catch (e) {}
  return ["192.168.1.114"];
}

function saveNodeHistory(val) {
  if (!val) return;
  const list = getNodeHistory().filter((n) => n !== val);
  list.unshift(val);
  localStorage.setItem("gms_monitor_nodes", JSON.stringify(list.slice(0, 12)));
  renderNodeDropdown();
}

function removeNodeHistory(val) {
  const list = getNodeHistory().filter((n) => n !== val);
  localStorage.setItem("gms_monitor_nodes", JSON.stringify(list));
  renderNodeDropdown();
}

function renderNodeDropdown() {
  const dd = document.getElementById("node-dropdown");
  const list = getNodeHistory();
  dd.innerHTML = "";

  const localItem = document.createElement("div");
  localItem.className = `node-option${!state.targetNode ? " active" : ""}`;
  localItem.innerHTML = `<span class="node-option-label">本机 (local)</span>`;
  localItem.onclick = () => {
    document.getElementById("node-input").value = "";
    closeNodeDropdown();
    applyNodeTarget("");
  };
  dd.appendChild(localItem);

  for (const node of list) {
    const row = document.createElement("div");
    row.className = `node-option${state.targetNode === node ? " active" : ""}`;
    const label = document.createElement("span");
    label.className = "node-option-label";
    label.textContent = node;
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "node-del-btn";
    delBtn.title = `删除 ${node}`;
    delBtn.textContent = "×";
    delBtn.onclick = (e) => {
      e.stopPropagation();
      removeNodeHistory(node);
    };
    row.onclick = () => {
      document.getElementById("node-input").value = node;
      closeNodeDropdown();
      applyNodeTarget(node);
    };
    row.appendChild(label);
    row.appendChild(delBtn);
    dd.appendChild(row);
  }
}

function openNodeDropdown() {
  renderNodeDropdown();
  document.getElementById("node-dropdown").classList.remove("hidden");
}

function closeNodeDropdown() {
  document.getElementById("node-dropdown").classList.add("hidden");
}

function setHistorySuiteFilter(suiteId) {
  const valid = ["all", "cts", "cts-on-gsi", "vts", "sts", "gts"];
  const next = valid.includes(suiteId) ? suiteId : "all";
  state.historySuiteFilter = next;
  document.querySelectorAll("#history-suite-filters .filter-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.suite === next);
  });
  if (state.historyData) renderHistory(state.historyData);
}

function switchView(view) {
  state.activeView = view;
  document.getElementById("dashboard-main").classList.toggle("hidden", view !== "live");
  document.getElementById("guide-view").classList.toggle("hidden", view !== "guide");
  document.getElementById("history-view").classList.toggle("hidden", view !== "history");
  document.getElementById("view-live-btn").classList.toggle("active", view === "live");
  document.getElementById("view-guide-btn").classList.toggle("active", view === "guide");
  document.getElementById("view-history-btn").classList.toggle("active", view === "history");
  if (view === "guide") {
    renderStandaloneGuide(state.selectedSuite || "cts");
  } else if (view === "history") {
    if (state.selectedSuite) {
      setHistorySuiteFilter(state.selectedSuite);
    }
    fetchHistory();
  }
}

async function fetchHistory() {
  const params = new URLSearchParams();
  if (state.targetNode) params.set("target", state.targetNode);
  try {
    const res = await fetch(`/api/history?${params.toString()}`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    state.historyData = data;
    renderHistory(data);
  } catch (err) {
    document.getElementById("history-tbody").innerHTML = `<tr><td colspan="10" class="empty-state">加载历史报告失败: ${err.message}</td></tr>`;
  }
}

function renderHistory(data) {
  const reports = (data && data.reports) || [];
  document.getElementById("history-count-badge").textContent = String(reports.length);
  document.getElementById("hist-total-runs").textContent = fmtNum(reports.length);

  const suiteSet = new Set(reports.map((r) => r.suite_label));
  document.getElementById("hist-suite-types").textContent = suiteSet.size > 0 ? Array.from(suiteSet).join(" / ") : "--";

  if (reports.length > 0) {
    const latest = reports[0];
    const st = latest.stats || {};
    const evalN = (st.passed || 0) + (st.failed || 0);
    const rate = evalN > 0 ? `${((st.passed / evalN) * 100).toFixed(2)}%` : "--";
    document.getElementById("hist-latest-rate").textContent = rate;
    document.getElementById("hist-latest-cases").textContent = fmtNum(st.total_cases || 0);
  } else {
    document.getElementById("hist-latest-rate").textContent = "--";
    document.getElementById("hist-latest-cases").textContent = "0";
  }

  const q = state.historySearch.trim().toLowerCase();
  const filtered = reports.filter((r) => {
    if (state.historySuiteFilter !== "all" && r.suite_id !== state.historySuiteFilter) return false;
    if (q) {
      const hay = `${r.suite_label} ${r.stage || ""} ${r.device_serial} ${r.build_id} ${r.start_time} ${r.end_time}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  document.getElementById("history-visible-count").textContent = `${filtered.length} / ${reports.length} ${tx("条记录", "records")}`;
  const tbody = document.getElementById("history-tbody");
  if (filtered.length === 0) {
    tbody.innerHTML = `<tr><td colspan="10" class="empty-state">${tx("暂无匹配的历史测试报告", "No matching history reports")}</td></tr>`;
    return;
  }

  const rows = filtered.map((r) => {
    const st = r.stats || {};
    const evalN = (st.passed || 0) + (st.failed || 0);
    const rate = evalN > 0 ? `${((st.passed / evalN) * 100).toFixed(2)}%` : "--";
    const realStage = r.stage && r.stage !== "RUNNING" && r.stage !== "STOPPED" ? r.stage : "";
    const stageLabel = realStage ? `${r.suite_label} · ${realStage}` : r.suite_label;
    const isStageDone = Number(r.progress_pct || 0) >= 100;
    const srcTag = r.is_running
      ? `<span class="status-tag tag-running"><span class="pulse-dot"></span>${realStage ? stageLabel : `${r.suite_label} LIVE`}</span>`
      : r.source === "result"
      ? `<span class="status-tag tag-passed">${r.suite_label} RESULT</span>`
      : realStage
      ? `<span class="status-tag ${isStageDone ? "tag-passed" : "tag-incomplete"}">${stageLabel}</span>`
      : `<span class="status-tag ${isStageDone ? "tag-passed" : "tag-incomplete"}">${r.suite_label} LOG</span>`;
    const devLine = r.build_id ? `${r.device_serial} · ${r.build_id}` : r.device_serial;
    const modPct = Number(r.progress_pct || 0).toFixed(1);
    const hasFailedMods = Array.isArray(r.failed_modules) && r.failed_modules.length > 0;
    const actionBtn = r.can_open_detail
      ? `<button class="mini-btn hist-open-btn" data-suite="${r.suite_id}" data-run="${r.run_id}">${tx("查看明细", "Details")}</button>`
      : hasFailedMods
      ? `<button class="mini-btn mini-btn-ghost hist-snap-btn" data-rid="${r.report_id}">${tx("失败摘要", "Failures")} (${r.failed_modules.length})</button>`
      : `<span class="meta-label">${tx("仅摘要", "Summary")}</span>`;
    const htmlBtn =
      r.source === "result" && r.has_html_report && r.result_dir_name
        ? `<a href="${buildReportUrl(r.suite_id, r.result_dir_name, "test_result.html")}" target="_blank" rel="noopener" class="mini-btn mini-btn-ghost">HTML ↗</a>`
        : "";
    const delBtn = `<button class="mini-btn mini-btn-danger hist-del-btn" data-rid="${r.report_id}" title="${tx("从列表移除此记录 (不删磁盘原始文件)", "Remove from list (keeps files on disk)")}">${tx("删除", "Delete")}</button>`;

    let html = `
      <tr>
        <td>${srcTag}</td>
        <td><div style="font-size:12px">${r.start_time || "--"}</div><div style="font-size:11px;color:var(--text-dim)">→ ${r.end_time || "--"}</div></td>
        <td>${devLine}</td>
        <td class="num">${r.modules_done} / ${r.modules_total} (${modPct}%)</td>
        <td class="num">${fmtNum(st.total_cases || 0)}</td>
        <td class="num text-pass">${fmtNum(st.passed || 0)}</td>
        <td class="num ${st.failed > 0 ? "text-fail" : ""}">${fmtNum(st.failed || 0)}</td>
        <td class="num">${fmtNum(st.assumption_failure || 0)} / ${fmtNum(st.ignored || 0)}</td>
        <td class="num">${rate}</td>
        <td><div class="hist-actions">${actionBtn}${htmlBtn}${delBtn}</div></td>
      </tr>
    `;

    if (!r.can_open_detail && hasFailedMods && state.expandedSnapshots[r.report_id]) {
      const fRows = r.failed_modules
        .map((fm) => `<tr><td>${fm.id}</td><td class="num text-pass">${fmtNum(fm.passed)}</td><td class="num text-fail">${fmtNum(fm.failed)}</td></tr>`)
        .join("");
      html += `
        <tr class="sub-detail-row">
          <td colspan="10">
            <div class="sub-table-wrap">
              <table class="sub-table">
                <thead><tr><th>失败模块摘要 (Top ${r.failed_modules.length})</th><th class="num">Passed</th><th class="num">Failed</th></tr></thead>
                <tbody>${fRows}</tbody>
              </table>
            </div>
          </td>
        </tr>
      `;
    }
    return html;
  });
  tbody.innerHTML = rows.join("");
}

function applyNodeTarget(val) {
  state.targetNode = (val || "").trim();
  state.selectedSuite = "";
  state.selectedRun = "";
  state.manualPinRun = false;
  state.countdown = state.intervalSec;
  updateCountdownUI();
  localStorage.setItem("gms_monitor_target", state.targetNode);
  if (state.targetNode) saveNodeHistory(state.targetNode);
  renderNodeDropdown();
  document.getElementById("global-status-text").textContent = state.targetNode
    ? `正在连接远端 ${state.targetNode}...`
    : "正在加载本机数据...";
  fetchOverview();
  if (state.activeView === "history") {
    fetchHistory();
  }
}

function updateCountdownUI() {
  const label = document.getElementById("countdown-label");
  const circle = document.getElementById("countdown-circle");
  if (state.intervalSec === 0) {
    label.textContent = tx("暂停", "OFF");
    circle.style.strokeDashoffset = String(CIRCUMFERENCE_COUNTDOWN);
    return;
  }
  label.textContent = `${state.countdown}s`;
  const frac = 1 - state.countdown / state.intervalSec;
  circle.style.strokeDashoffset = String(CIRCUMFERENCE_COUNTDOWN * frac);
}

function startTimer() {
  if (state.timerId) clearInterval(state.timerId);
  state.countdown = state.intervalSec;
  updateCountdownUI();
  state.timerId = setInterval(() => {
    if (state.intervalSec === 0) return;
    state.countdown -= 1;
    if (state.countdown <= 0) {
      state.countdown = state.intervalSec;
      fetchOverview();
    }
    updateCountdownUI();
  }, 1000);
}

document.getElementById("run-select").addEventListener("change", (e) => {
  state.selectedRun = e.target.value;
  const runs = (state.lastData && state.lastData.available_runs) || [];
  const chosen = runs.find((r) => r.run_id === state.selectedRun);
  state.manualPinRun = !(chosen && chosen.is_running);
  fetchOverview();
});

document.getElementById("interval-select").addEventListener("change", (e) => {
  state.intervalSec = Number(e.target.value);
  startTimer();
});

document.getElementById("refresh-btn").addEventListener("click", () => {
  state.countdown = state.intervalSec;
  updateCountdownUI();
  fetchOverview();
});

document.getElementById("module-search").addEventListener("input", (e) => {
  state.searchQuery = e.target.value;
  state.currentPage = 1;
  if (state.lastData && state.lastData.detail) {
    renderModulesTable(state.lastData.detail.modules || []);
  }
});

document.getElementById("page-size-select").addEventListener("change", (e) => {
  state.pageSize = Number(e.target.value);
  state.currentPage = 1;
  if (state.lastData && state.lastData.detail) {
    renderModulesTable(state.lastData.detail.modules || []);
  }
});

document.getElementById("module-pagination").addEventListener("click", (e) => {
  const btn = e.target.closest(".page-btn");
  if (!btn || btn.disabled) return;
  state.currentPage = Number(btn.dataset.page);
  if (state.lastData && state.lastData.detail) {
    renderModulesTable(state.lastData.detail.modules || []);
  }
});

document.getElementById("status-filters").addEventListener("click", (e) => {
  const btn = e.target.closest(".filter-btn");
  if (!btn) return;
  document.querySelectorAll(".filter-btn").forEach((b) => b.classList.remove("active"));
  btn.classList.add("active");
  state.filterStatus = btn.dataset.filter;
  state.currentPage = 1;
  if (state.lastData && state.lastData.detail) {
    renderModulesTable(state.lastData.detail.modules || []);
  }
});

document.getElementById("module-tbody").addEventListener("click", (e) => {
  const row = e.target.closest("tr.expandable-row");
  if (!row) return;
  const modId = row.dataset.modId;
  if (!modId) return;
  state.expandedModules[modId] = !state.expandedModules[modId];
  if (state.lastData && state.lastData.detail) {
    renderModulesTable(state.lastData.detail.modules || []);
  }
});

document.getElementById("node-connect-btn").addEventListener("click", () => {
  closeNodeDropdown();
  applyNodeTarget(document.getElementById("node-input").value);
});

document.getElementById("node-local-btn").addEventListener("click", () => {
  document.getElementById("node-input").value = "";
  closeNodeDropdown();
  applyNodeTarget("");
});

document.getElementById("node-input").addEventListener("focus", () => {
  openNodeDropdown();
});

document.getElementById("node-dropdown-toggle").addEventListener("click", (e) => {
  e.stopPropagation();
  const dd = document.getElementById("node-dropdown");
  if (dd.classList.contains("hidden")) openNodeDropdown();
  else closeNodeDropdown();
});

document.getElementById("node-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    closeNodeDropdown();
    applyNodeTarget(e.target.value);
  } else if (e.key === "Escape") {
    closeNodeDropdown();
  }
});

document.addEventListener("click", (e) => {
  if (!e.target.closest("#node-picker")) {
    closeNodeDropdown();
  }
});

document.getElementById("node-input").value = state.targetNode;
renderNodeDropdown();

document.getElementById("view-live-btn").addEventListener("click", () => switchView("live"));
document.getElementById("view-guide-btn").addEventListener("click", () => switchView("guide"));
document.getElementById("view-history-btn").addEventListener("click", () => switchView("history"));

document.getElementById("history-suite-filters").addEventListener("click", (e) => {
  const btn = e.target.closest(".filter-btn");
  if (!btn) return;
  const suite = btn.dataset.suite;
  setHistorySuiteFilter(suite);
  if (suite !== "all" && suite !== state.selectedSuite) {
    state.selectedSuite = suite;
    state.selectedRun = "";
    state.manualPinRun = false;
    fetchOverview();
  }
});

document.getElementById("history-search").addEventListener("input", (e) => {
  state.historySearch = e.target.value;
  if (state.historyData) renderHistory(state.historyData);
});

document.getElementById("history-tbody").addEventListener("click", (e) => {
  const openBtn = e.target.closest(".hist-open-btn");
  if (openBtn) {
    state.selectedSuite = openBtn.dataset.suite;
    state.selectedRun = openBtn.dataset.run;
    switchView("live");
    fetchOverview();
    return;
  }
  const snapBtn = e.target.closest(".hist-snap-btn");
  if (snapBtn) {
    const rid = snapBtn.dataset.rid;
    state.expandedSnapshots[rid] = !state.expandedSnapshots[rid];
    if (state.historyData) renderHistory(state.historyData);
    return;
  }
  const delBtn = e.target.closest(".hist-del-btn");
  if (delBtn) {
    const rid = delBtn.dataset.rid;
    fetch("/api/history/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ report_id: rid, target: state.targetNode }),
    })
      .then((res) => res.json())
      .then(() => fetchHistory())
      .catch(() => {});
  }
});

document.getElementById("lang-toggle-btn").addEventListener("click", () => {
  state.lang = state.lang === "en" ? "zh" : "en";
  localStorage.setItem("gms_monitor_lang", state.lang);
  applyI18n();
  if (state.lastData) renderDashboard(state.lastData);
  if (state.activeView === "guide") renderStandaloneGuide(state.selectedSuite || "cts");
  if (state.historyData) renderHistory(state.historyData);
});

applyI18n();
fetchOverview();
fetchHistory();
startTimer();
