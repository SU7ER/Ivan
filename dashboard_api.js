(() => {
  const API_BASE = window.MAGNAPAK_API_BASE || "http://127.0.0.1:8000";
  const STORAGE_KEYS = { token: "magnapak_token_v4" };
  const DEFAULT_TASK_FILTER = { type: "all", status: "all", method: "all", source: "" };
  const DEFAULT_NEWS_FILTER = { query: "", source: "all" };
  const DEFAULT_FINANCE_FILTER = { user: "all", type: "all", source: "" };
  const PARSE_RESULTS_PAGE_SIZE = 20;
  const PARSE_DATABASE_PAGE_SIZE = 20;

  let accessToken = localStorage.getItem(STORAGE_KEYS.token) || "";
  let currentUser = null;
  let users = [];
  let tasks = [];
  let newsSources = [];
  let newsFeed = [];
  let newsFilterPresets = [];
  let parserSites = [];
  let parseResultsCache = {};
  let currentParseTaskId = "";
  let parseResultRows = [];
  let parseResultPage = 1;
  let parseResultCategoryMode = false;
  let parseCategorySelectedUrls = new Set();
  let parseDbTab = "crm";
  let parseDbPage = 1;
  let parseDbData = { crm: [], collected: [], result: [] };
  let currentParserDomain = "";
  let financeSummary = null;
  let financeRows = [];
  let dashboardSummary = null;
  let taskFilter = { ...DEFAULT_TASK_FILTER };
  let newsFeedFilter = { ...DEFAULT_NEWS_FILTER };
  let financePeriodDays = 30;
  let financeFilter = { ...DEFAULT_FINANCE_FILTER };
  let parseEquipmentFilters = [];
  let newsJobEquipmentFilters = [];
  let pendingCategoryRuns = new Map();

  function showToast(message) {
    const toast = document.getElementById("toast");
    if (!toast) return;
    toast.textContent = message;
    toast.classList.add("show");
    clearTimeout(window.toastTimer);
    window.toastTimer = setTimeout(() => toast.classList.remove("show"), 2200);
  }

  function isAdmin() {
    const role = String(currentUser?.role || "").trim().toLowerCase();
    return role === "администратор" || role === "admin";
  }

  function canSeeFinance() {
    return isAdmin();
  }

  function parseCost(value) {
    if (!value || value === "—") return 0;
    const clean = String(value).replace("−", "-").replace(/[₽\s]/g, "").replace(",", ".");
    const num = Number(clean);
    return Number.isFinite(num) ? num : 0;
  }

  function parseTokens(value) {
    if (!value || value === "—") return 0;
    const num = Number(String(value).replace(/\s/g, ""));
    return Number.isFinite(num) ? num : 0;
  }

  function hasActiveTaskFilter() {
    return taskFilter.type !== "all"
      || taskFilter.status !== "all"
      || taskFilter.method !== "all"
      || taskFilter.source.trim() !== "";
  }

  function formatRubLabel(value) {
    if (typeof value === "number") {
      return `₽ ${value.toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    }
    if (!value) return "₽ 0";
    return String(value).includes("₽") ? String(value) : `₽ ${value}`;
  }

  function formatTokenLabel(value) {
    if (typeof value === "number") return value.toLocaleString("ru-RU");
    return value || "0";
  }

  function formatRubShort(value) {
    const num = Number(value || 0);
    return `₽ ${num.toLocaleString("ru-RU", { minimumFractionDigits: 0, maximumFractionDigits: 0 })}`;
  }

  function getExpenseAmount(value) {
    const cost = parseCost(value);
    if (!Number.isFinite(cost)) return 0;
    return Math.abs(cost);
  }

  function parseTaskDate(value) {
    const raw = String(value || "").trim();
    if (!raw) return null;

    const match = raw.match(/^(\d{2})\.(\d{2})\.(\d{4})(?:\s+(\d{2}):(\d{2}))?/);
    if (match) {
      const d = new Date(
        Number(match[3]),
        Number(match[2]) - 1,
        Number(match[1]),
        Number(match[4] || 0),
        Number(match[5] || 0),
        0,
        0
      );
      return Number.isNaN(d.getTime()) ? null : d;
    }

    const d = new Date(raw);
    return Number.isNaN(d.getTime()) ? null : d;
  }

  function getFinancePeriodRows(rowsWithDate) {
    if (!Number.isFinite(financePeriodDays) || financePeriodDays <= 0) return rowsWithDate;
    const end = new Date();
    end.setHours(23, 59, 59, 999);
    const start = new Date(end);
    start.setDate(start.getDate() - financePeriodDays + 1);
    start.setHours(0, 0, 0, 0);
    return rowsWithDate.filter((row) => row._date && row._date >= start && row._date <= end);
  }

  function renderFinancePeriodButtons() {
    const wrap = document.getElementById("finPeriodSwitch");
    if (!wrap) return;
    wrap.querySelectorAll("[data-fin-period]").forEach((btn) => {
      const value = Number(btn.dataset.finPeriod);
      btn.classList.toggle("active", value === financePeriodDays);
    });
  }

  function renderFinanceFilterControls(periodRows) {
    const userSelect = document.getElementById("finFilterUser");
    const typeSelect = document.getElementById("finFilterType");
    const sourceInput = document.getElementById("finFilterSource");
    if (!userSelect || !typeSelect || !sourceInput) return;

    const usersList = Array.from(new Set(periodRows.map((row) => String(row.user || "").trim()).filter(Boolean)))
      .sort((a, b) => a.localeCompare(b, "ru"));
    const typesList = Array.from(new Set(periodRows.map((row) => String(row.type || "").trim()).filter(Boolean)))
      .sort((a, b) => a.localeCompare(b, "ru"));

    userSelect.innerHTML = "<option value='all'>Все пользователи</option>";
    usersList.forEach((name) => {
      userSelect.insertAdjacentHTML("beforeend", `<option value='${escapeHtml(name)}'>${escapeHtml(name)}</option>`);
    });

    typeSelect.innerHTML = "<option value='all'>Все типы</option>";
    typesList.forEach((type) => {
      typeSelect.insertAdjacentHTML("beforeend", `<option value='${escapeHtml(type)}'>${escapeHtml(type)}</option>`);
    });

    if (!usersList.includes(financeFilter.user)) financeFilter.user = "all";
    if (!typesList.includes(financeFilter.type)) financeFilter.type = "all";

    userSelect.value = financeFilter.user;
    typeSelect.value = financeFilter.type;
    sourceInput.value = financeFilter.source;
  }

  function applyFinanceFilters(rows) {
    const sourceNeedle = financeFilter.source.trim().toLowerCase();
    return rows.filter((row) => {
      if (financeFilter.user !== "all" && row.user !== financeFilter.user) return false;
      if (financeFilter.type !== "all" && row.type !== financeFilter.type) return false;
      if (sourceNeedle) {
        const hay = String(row.source || "").toLowerCase();
        if (!hay.includes(sourceNeedle)) return false;
      }
      return true;
    });
  }

  function isNegativeCost(value) {
    if (!value || value === "—") return false;
    const v = String(value).trim();
    return v.startsWith("−") || v.startsWith("-");
  }

  function formatMethod(method) {
    const mode = String(method || "").toLowerCase();
    if (mode === "analysis") return "<span class='tag analysis'>Анализ</span>";
    return "<span class='tag auto'>Авто</span>";
  }

  function formatStatus(status) {
    const map = {
      run: "<span class='badge run'>Запущена</span>",
      done: "<span class='badge done'>Выполнена</span>",
      err: "<span class='badge err'>Ошибка</span>"
    };
    return map[status] || map.run;
  }

  function getApiErrorMessage(payload, fallback) {
    if (payload && typeof payload === "object") {
      if (typeof payload.detail === "string") return payload.detail;
      if (Array.isArray(payload.detail) && payload.detail.length) {
        return JSON.stringify(payload.detail[0]);
      }
    }
    return fallback;
  }

  async function apiRequest(path, options = {}) {
    const { method = "GET", body, auth = true } = options;
    const headers = {};
    if (body !== undefined) headers["Content-Type"] = "application/json";
    if (auth && accessToken) headers.Authorization = `Bearer ${accessToken}`;

    let response;
    try {
      response = await fetch(`${API_BASE}${path}`, {
        method,
        headers,
        body: body !== undefined ? JSON.stringify(body) : undefined
      });
    } catch {
      throw new Error("Нет соединения с API. Проверьте, что backend запущен на 127.0.0.1:8000");
    }

    if (response.status === 204) return null;

    const raw = await response.text();
    let payload = null;
    if (raw) {
      try {
        payload = JSON.parse(raw);
      } catch {
        payload = null;
      }
    }

    if (!response.ok) {
      throw new Error(getApiErrorMessage(payload, `Ошибка API (${response.status})`));
    }

    return payload;
  }

  function escapeHtml(value) {
    return String(value || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function normalizeEquipmentFilters(values) {
    const out = [];
    const seen = new Set();
    (Array.isArray(values) ? values : []).forEach((raw) => {
      const value = String(raw || "").trim();
      if (!value || seen.has(value)) return;
      seen.add(value);
      out.push(value);
    });
    return out;
  }

  function keepOrSelectAll(current, available) {
    const availableSet = new Set(available);
    const kept = normalizeEquipmentFilters(current).filter((item) => availableSet.has(item));
    return kept.length ? kept : [...available];
  }

  function syncEquipmentSelections() {
    const available = normalizeEquipmentFilters(newsFilterPresets);
    if (!available.length) {
      parseEquipmentFilters = [];
      newsJobEquipmentFilters = [];
      return;
    }
    parseEquipmentFilters = keepOrSelectAll(parseEquipmentFilters, available);
    newsJobEquipmentFilters = keepOrSelectAll(newsJobEquipmentFilters, available);
  }

  function toggleEquipmentFilterSelection(current, value, checked) {
    const next = new Set(normalizeEquipmentFilters(current));
    if (checked) next.add(value);
    else next.delete(value);
    return Array.from(next);
  }

  function getActiveParseFilters() {
    const selected = normalizeEquipmentFilters(parseEquipmentFilters);
    if (selected.length) return selected;
    return normalizeEquipmentFilters(newsFilterPresets);
  }

  function getActiveNewsFilters() {
    const selected = normalizeEquipmentFilters(newsJobEquipmentFilters);
    if (selected.length) return selected;
    return normalizeEquipmentFilters(newsFilterPresets);
  }

  function renderEquipmentFilterChecklist(listId, selectAllId, selectedValues, scope) {
    const list = document.getElementById(listId);
    const selectAll = document.getElementById(selectAllId);
    if (!list) return;

    const available = normalizeEquipmentFilters(newsFilterPresets);
    const selectedSet = new Set(normalizeEquipmentFilters(selectedValues));
    list.innerHTML = "";

    if (!available.length) {
      list.insertAdjacentHTML("beforeend", "<div class='text-muted'>Фильтры пока не загружены.</div>");
      if (selectAll) {
        selectAll.checked = false;
        selectAll.disabled = true;
      }
      return;
    }

    available.forEach((item) => {
      const checked = selectedSet.has(item) ? " checked" : "";
      list.insertAdjacentHTML(
        "beforeend",
        `<label class='check-row'><input class='equipment-filter-check' type='checkbox' data-scope='${scope}' data-filter='${escapeHtml(item)}'${checked}><span>${escapeHtml(item)}</span></label>`
      );
    });

    if (selectAll) {
      selectAll.disabled = false;
      selectAll.checked = available.every((item) => selectedSet.has(item));
    }
  }

  function renderTaskFilterList() {
    renderEquipmentFilterChecklist("taskFilterList", "taskFilterSelectAll", parseEquipmentFilters, "task");
  }

  function stripNewsSourceLabel(value) {
    const raw = String(value || "").trim();
    if (!raw) return "Источник";
    return raw.split("·")[0].trim() || raw;
  }

  function extractNewsLink(item) {
    const direct = String(item?.link || "").trim();
    if (direct) return direct;
    const text = String(item?.text || "");
    const match = text.match(/Подробнее:\s*(https?:\/\/\S+)/i);
    return match ? match[1] : "";
  }

  function parseNewsDateValue(value) {
    if (value instanceof Date && !Number.isNaN(value.getTime())) {
      return value;
    }
    if (typeof value === "number" && Number.isFinite(value)) {
      const ms = value > 1e12 ? value : value * 1000;
      const d = new Date(ms);
      return Number.isNaN(d.getTime()) ? null : d;
    }
    const raw = String(value || "").trim();
    if (!raw) return null;
    if (/^\d{10,13}$/.test(raw)) {
      const numeric = Number(raw);
      if (Number.isFinite(numeric)) {
        const ms = raw.length >= 13 ? numeric : numeric * 1000;
        const d = new Date(ms);
        if (!Number.isNaN(d.getTime())) return d;
      }
    }
    const localMatch = raw.match(/^(\d{2})\.(\d{2})\.(\d{4})(?:\s+(\d{2}):(\d{2}))?/);
    if (localMatch) {
      const d = new Date(
        Number(localMatch[3]),
        Number(localMatch[2]) - 1,
        Number(localMatch[1]),
        Number(localMatch[4] || 0),
        Number(localMatch[5] || 0),
        0,
        0
      );
      if (!Number.isNaN(d.getTime())) return d;
    }
    const d = new Date(raw);
    return Number.isNaN(d.getTime()) ? null : d;
  }

  function getNewsPublishedDate(item) {
    const candidates = [
      item?.published_at,
      item?.published,
      item?.pub_date,
      item?.pubDate,
      item?.date,
      item?.created_at
    ];
    for (const value of candidates) {
      const parsed = parseNewsDateValue(value);
      if (parsed) return parsed;
    }
    return null;
  }

  function formatNewsDateTime(value) {
    if (!(value instanceof Date) || Number.isNaN(value.getTime())) return "Дата не указана";
    const p = (n) => String(n).padStart(2, "0");
    return `${p(value.getDate())}.${p(value.getMonth() + 1)}.${value.getFullYear()} ${p(value.getHours())}:${p(value.getMinutes())}`;
  }

  function formatNewsDayTitle(value, todayKey, yesterdayKey) {
    if (!(value instanceof Date) || Number.isNaN(value.getTime())) return "Без даты";
    const key = `${value.getFullYear()}-${String(value.getMonth() + 1).padStart(2, "0")}-${String(value.getDate()).padStart(2, "0")}`;
    if (key === todayKey) return "Сегодня";
    if (key === yesterdayKey) return "Вчера";
    const p = (n) => String(n).padStart(2, "0");
    return `${p(value.getDate())}.${p(value.getMonth() + 1)}.${value.getFullYear()}`;
  }

  function renderHomeAndStats() {
    const localTotal = tasks.length;
    const localRunning = tasks.filter((t) => t.status === "run").length;
    const localDone = tasks.filter((t) => t.status === "done").length;
    const localErrors = tasks.filter((t) => t.status === "err").length;

    const total = dashboardSummary?.tasks_total ?? localTotal;
    const running = dashboardSummary?.tasks_running ?? localRunning;
    const done = dashboardSummary?.tasks_done ?? localDone;

    const homeBalance = document.getElementById("homeBalance");
    const homeExpense = document.getElementById("homeExpense");
    const homeTokens = document.getElementById("homeTokens");
    const homeFinanceCard = document.getElementById("homeFinanceCard");
    const homeTokensMetric = document.getElementById("homeTokensMetric");

    if (homeFinanceCard) {
      if (canSeeFinance()) {
        homeFinanceCard.classList.remove("hidden");
      } else {
        homeFinanceCard.classList.add("hidden");
      }
    }
    if (homeTokensMetric) {
      if (canSeeFinance()) {
        homeTokensMetric.classList.remove("hidden");
      } else {
        homeTokensMetric.classList.add("hidden");
      }
    }

    if (homeBalance) homeBalance.textContent = formatRubLabel(dashboardSummary?.balance || currentUser?.balance);
    if (homeExpense) homeExpense.textContent = formatRubLabel(dashboardSummary?.expense_month || currentUser?.expense_month);
    if (homeTokens) homeTokens.textContent = formatTokenLabel(dashboardSummary?.tokens_month || currentUser?.tokens_month);

    document.getElementById("mTotal").textContent = String(total);
    document.getElementById("mRunning").textContent = String(running);
    document.getElementById("mDone").textContent = String(done);

    document.getElementById("taskTotal").textContent = String(localTotal);
    document.getElementById("taskRunning").textContent = String(localRunning);
    document.getElementById("taskErrors").textContent = String(localErrors);
  }

  function renderActiveUsers() {
    const container = document.getElementById("activeUsers");
    container.innerHTML = "";
    const list = isAdmin() ? users : [currentUser].filter(Boolean);

    list.forEach((u, idx) => {
      container.insertAdjacentHTML(
        "beforeend",
        `<div class='status-row'><span class='dot ${idx < 2 ? "on" : ""}'></span><div class='status-main'><div class='status-name'>${u.name}</div><div class='status-task'>${idx < 2 ? "Работает в системе" : "Неактивен"}</div></div></div>`
      );
    });

    if (!list.length) {
      container.insertAdjacentHTML("beforeend", "<div class='text-muted'>Нет данных по пользователям.</div>");
    }
  }

  function renderTasksTables() {
    const latestBody = document.getElementById("latestTasksBody");
    const allBody = document.getElementById("allTasksBody");
    const parseBody = document.getElementById("parseHistoryBody");
    const showFinance = canSeeFinance();
    latestBody.innerHTML = "";
    allBody.innerHTML = "";
    parseBody.innerHTML = "";

    document.querySelectorAll(".fin-col").forEach((node) => {
      if (showFinance) {
        node.classList.remove("hidden");
      } else {
        node.classList.add("hidden");
      }
    });

    tasks.forEach((task) => {
      const costClass = isNegativeCost(task.cost) ? "text-red" : "text-ok";
      const financeCells = showFinance
        ? `<td class='text-muted fin-col'>${task.tokens}</td><td class='${costClass} fin-col'>${task.cost}</td>`
        : "";
      allBody.insertAdjacentHTML(
        "beforeend",
        `<tr><td class='text-muted'>${task.date}</td><td>${task.type}</td><td>${task.source}</td><td>${formatMethod(task.method)}</td><td>${formatStatus(task.status)}</td>${financeCells}<td class='text-muted'>${task.user}</td></tr>`
      );
    });

    if (!allBody.children.length) {
      allBody.insertAdjacentHTML("beforeend", `<tr><td colspan='${showFinance ? 8 : 6}' class='text-muted'>Задачи не найдены.</td></tr>`);
    }

    tasks.slice(0, 5).forEach((task) => {
      const costClass = isNegativeCost(task.cost) ? "text-red" : "text-ok";
      const financeCells = showFinance
        ? `<td class='text-muted fin-col'>${task.tokens}</td><td class='${costClass} fin-col'>${task.cost}</td>`
        : "";
      latestBody.insertAdjacentHTML(
        "beforeend",
        `<tr><td class='text-muted'>${task.date}</td><td>${task.type}</td><td>${task.source}</td><td>${formatMethod(task.method)}</td><td>${formatStatus(task.status)}</td>${financeCells}<td class='text-muted'>${task.user}</td></tr>`
      );
    });

    if (!latestBody.children.length) {
      latestBody.insertAdjacentHTML("beforeend", `<tr><td colspan='${showFinance ? 8 : 6}' class='text-muted'>Пока нет последних задач.</td></tr>`);
    }

    tasks.filter((task) => task.type === "Парсинг").forEach((task) => {
      const financeCells = showFinance ? `<td class='text-muted fin-col'>${task.tokens}</td>` : "";
      parseBody.insertAdjacentHTML(
        "beforeend",
        `<tr data-task-id='${task.id}'><td class='text-muted'>${task.date}</td><td>${task.source}</td><td>${formatMethod(task.method)}</td><td>${formatStatus(task.status)}</td>${financeCells}<td class='text-muted'>${task.user}</td></tr>`
      );
    });

    if (!parseBody.children.length) {
      parseBody.insertAdjacentHTML("beforeend", `<tr><td colspan='${showFinance ? 6 : 5}' class='text-muted'>Парсинг-задач пока нет.</td></tr>`);
    }
  }

  function getFilteredNewsFeed() {
    const query = newsFeedFilter.query.trim().toLowerCase();
    const source = newsFeedFilter.source;

    return newsFeed.filter((item) => {
      const sourceLabel = stripNewsSourceLabel(item.source);
      if (source !== "all" && sourceLabel !== source) return false;
      if (!query) return true;

      const hay = `${item.title || ""} ${item.text || ""} ${item.source || ""}`.toLowerCase();
      return hay.includes(query);
    });
  }

  function renderNewsFilterControls() {
    const queryInput = document.getElementById("newsFilterQuery");
    const sourceSelect = document.getElementById("newsFilterSource");
    if (!queryInput || !sourceSelect) return;

    const uniqueSources = Array.from(new Set(
      newsFeed.map((item) => stripNewsSourceLabel(item.source)).filter(Boolean)
    )).sort((a, b) => a.localeCompare(b, "ru"));

    sourceSelect.innerHTML = "<option value='all'>Все источники</option>";
    uniqueSources.forEach((source) => {
      sourceSelect.insertAdjacentHTML("beforeend", `<option value='${escapeHtml(source)}'>${escapeHtml(source)}</option>`);
    });

    queryInput.value = newsFeedFilter.query;
    if (!uniqueSources.includes(newsFeedFilter.source)) {
      newsFeedFilter.source = "all";
    }
    sourceSelect.value = newsFeedFilter.source;
  }

  function renderNews() {
    const feed = document.getElementById("newsFeedGrid");
    feed.innerHTML = "";
    renderNewsFilterControls();

    const visibleFeed = getFilteredNewsFeed()
      .map((item, idx) => ({ item, _publishedDate: getNewsPublishedDate(item), _idx: idx }))
      .sort((a, b) => {
        const aTime = a._publishedDate ? a._publishedDate.getTime() : 0;
        const bTime = b._publishedDate ? b._publishedDate.getTime() : 0;
        if (aTime !== bTime) return bTime - aTime;
        return a._idx - b._idx;
      });

    const now = new Date();
    const todayKey = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
    const yesterdayDate = new Date(now);
    yesterdayDate.setDate(yesterdayDate.getDate() - 1);
    const yesterdayKey = `${yesterdayDate.getFullYear()}-${String(yesterdayDate.getMonth() + 1).padStart(2, "0")}-${String(yesterdayDate.getDate()).padStart(2, "0")}`;

    const grouped = new Map();
    visibleFeed.forEach((row) => {
      const d = row._publishedDate;
      const groupKey = d
        ? `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`
        : "unknown";
      if (!grouped.has(groupKey)) grouped.set(groupKey, []);
      grouped.get(groupKey).push(row);
    });

    const orderedGroups = Array.from(grouped.entries()).sort((a, b) => {
      if (a[0] === "unknown") return 1;
      if (b[0] === "unknown") return -1;
      return b[0].localeCompare(a[0], "en");
    });

    orderedGroups.forEach(([, rows]) => {
      const firstDate = rows[0]?._publishedDate || null;
      const title = formatNewsDayTitle(firstDate, todayKey, yesterdayKey);
      feed.insertAdjacentHTML("beforeend", `<div class='news-day-title'>${escapeHtml(title)}</div>`);

      rows.forEach(({ item, _publishedDate }) => {
      const text = (item.text || "Краткое описание новости для оценки потенциального лида.").replace(/Подробнее:\s*https?:\/\/\S+/gi, "").trim();
      const source = stripNewsSourceLabel(item.source);
      const link = extractNewsLink(item);
      const publishedLabel = formatNewsDateTime(_publishedDate);

      const inner = `<article class='news-card'><div class='news-card-body'><div class='news-card-date'>${escapeHtml(publishedLabel)}</div><div class='news-card-title'>${escapeHtml(item.title)}</div><div class='news-card-text'>${escapeHtml(text)}</div><div class='news-card-meta'><span>${escapeHtml(source)}</span>${link ? "<span class='news-open-label'>Открыть новость</span>" : ""}</div></div></article>`;
      if (link) {
        feed.insertAdjacentHTML("beforeend", `<a class='news-link' href='${escapeHtml(link)}' target='_blank' rel='noopener noreferrer'>${inner}</a>`);
      } else {
        feed.insertAdjacentHTML("beforeend", inner);
      }
      });
    });

    if (!visibleFeed.length) {
      feed.insertAdjacentHTML("beforeend", "<div class='text-muted'>По выбранным фильтрам новости не найдены.</div>");
    }

    renderSourcesModal();
    renderNewsPresetList();
  }

  function renderNewsPresetList() {
    renderEquipmentFilterChecklist("newsPresetList", "newsPresetSelectAll", newsJobEquipmentFilters, "news");
  }

  function renderSourcesModal() {
    const list = document.getElementById("sourcesList");
    list.innerHTML = "";

    newsSources.forEach((item) => {
      const sourceType = item.source_type || item.type || "—";
      list.insertAdjacentHTML(
        "beforeend",
        `<div class='status-row'><span class='dot on'></span><div class='status-main'><div class='status-name'><a href='${escapeHtml(item.url)}' target='_blank' rel='noopener noreferrer'>${escapeHtml(item.url)}</a></div><div class='status-task'>${escapeHtml(sourceType)}</div></div></div>`
      );
    });

    if (!newsSources.length) {
      list.insertAdjacentHTML("beforeend", "<div class='text-muted'>Источники пока не добавлены.</div>");
    }
  }

  function renderFinance() {
    const body = document.getElementById("financeBody");
    body.innerHTML = "";
    const dailyTitle = document.getElementById("finDailyTitle");
    if (dailyTitle) dailyTitle.textContent = `Динамика расходов (${financePeriodDays} дней)`;

    const rowsWithDate = financeRows.map((row) => ({ ...row, _date: parseTaskDate(row.date), _expense: getExpenseAmount(row.cost) }));
    const periodRows = getFinancePeriodRows(rowsWithDate);
    renderFinanceFilterControls(periodRows);
    const filteredRows = applyFinanceFilters(periodRows);
    const periodExpense = filteredRows.reduce((acc, row) => acc + row._expense, 0);
    const avgCost = filteredRows.length ? filteredRows.reduce((acc, row) => acc + row._expense, 0) / filteredRows.length : 0;

    const finBalance = document.getElementById("finBalance");
    const finExpense = document.getElementById("finExpense");
    const finAvgCost = document.getElementById("finAvgCost");
    const finTokens = document.getElementById("finTokens");
    if (finBalance) finBalance.textContent = formatRubLabel(financeSummary?.balance || currentUser?.balance);
    if (finExpense) finExpense.textContent = formatRubLabel(periodExpense);
    if (finAvgCost) finAvgCost.textContent = formatRubLabel(avgCost);
    if (finTokens) finTokens.textContent = formatTokenLabel(financeSummary?.tokens_total ?? 0);

    filteredRows.forEach((row) => {
      const costClass = isNegativeCost(row.cost) ? "text-red" : "text-ok";
      body.insertAdjacentHTML(
        "beforeend",
        `<tr><td class='text-muted'>${row.date}</td><td>${row.type}</td><td>${row.source}</td><td>${formatMethod(row.method)}</td><td class='text-muted'>${row.tokens}</td><td class='${costClass}'>${row.cost}</td><td class='text-muted'>${row.user}</td></tr>`
      );
    });

    if (!body.children.length) {
      body.insertAdjacentHTML("beforeend", "<tr><td colspan='7' class='text-muted'>За выбранный период и фильтры задач с затратами нет.</td></tr>");
    }

    renderFinancePeriodButtons();
    renderFinanceCharts(filteredRows);
  }

  function renderFinanceCharts(rowsWithDate) {
    const datedRows = rowsWithDate.filter((row) => row._expense > 0 && row._date instanceof Date);

    renderFinanceDailyChart(datedRows);

    const typeMap = new Map();
    const sourceMap = new Map();
    const userMap = new Map();
    rowsWithDate.forEach((row) => {
      if (row._expense <= 0) return;
      typeMap.set(row.type || "Прочее", (typeMap.get(row.type || "Прочее") || 0) + row._expense);
      sourceMap.set(row.source || "Источник не указан", (sourceMap.get(row.source || "Источник не указан") || 0) + row._expense);
      userMap.set(row.user || "Пользователь не указан", (userMap.get(row.user || "Пользователь не указан") || 0) + row._expense);
    });

    const sortedTypes = Array.from(typeMap.entries()).sort((a, b) => b[1] - a[1]);
    const sortedSources = Array.from(sourceMap.entries()).sort((a, b) => b[1] - a[1]).slice(0, 8);
    const sortedUsers = Array.from(userMap.entries()).sort((a, b) => b[1] - a[1]).slice(0, 8);

    renderFinanceTypeChart(sortedTypes);
    renderFinanceHorizontalChart("finSourceChart", sortedSources, "Нет данных по источникам.");
    renderFinanceHorizontalChart("finUserChart", sortedUsers, "Нет данных по пользователям.");
  }

  function renderFinanceDailyChart(rows) {
    const container = document.getElementById("finDailyChart");
    if (!container) return;

    if (!rows.length) {
      container.innerHTML = "<div class='text-muted'>Пока нет данных для графика по дням.</div>";
      return;
    }

    const end = new Date();
    end.setHours(23, 59, 59, 999);
    const start = new Date(end);
    start.setDate(start.getDate() - financePeriodDays + 1);
    start.setHours(0, 0, 0, 0);
    const labels = [];
    const series = new Map();

    for (let i = 0; i < financePeriodDays; i += 1) {
      const d = new Date(start);
      d.setDate(start.getDate() + i);
      const key = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
      labels.push({ key, text: `${String(d.getDate()).padStart(2, "0")}.${String(d.getMonth() + 1).padStart(2, "0")}` });
      series.set(key, 0);
    }

    rows.forEach((row) => {
      const key = `${row._date.getFullYear()}-${String(row._date.getMonth() + 1).padStart(2, "0")}-${String(row._date.getDate()).padStart(2, "0")}`;
      if (series.has(key)) {
        series.set(key, series.get(key) + row._expense);
      }
    });

    const values = labels.map((item) => ({ label: item.text, value: series.get(item.key) || 0 }));
    const max = Math.max(...values.map((item) => item.value), 1);

    container.innerHTML = values
      .map((item) => {
        const height = Math.max(2, Math.round((item.value / max) * 100));
        return `<div class='bar-col'><div class='bar-track'><div class='bar-fill' style='height:${height}%'></div></div><div class='bar-label'>${item.label}</div><div class='bar-value'>${formatRubShort(item.value)}</div></div>`;
      })
      .join("");
  }

  function renderFinanceTypeChart(entries) {
    const donut = document.getElementById("finTypeDonut");
    const legend = document.getElementById("finTypeLegend");
    const totalNode = document.getElementById("finTypeTotal");
    if (!donut || !legend || !totalNode) return;

    if (!entries.length) {
      donut.style.background = "conic-gradient(var(--gray-300) 0% 100%)";
      legend.innerHTML = "<div class='text-muted'>Пока нет данных по типам задач.</div>";
      totalNode.textContent = formatRubShort(0);
      return;
    }

    const palette = ["#d0021b", "#161616", "#525a67", "#8d95a3", "#b8c0cc", "#ef7181"];
    const total = entries.reduce((acc, item) => acc + item[1], 0);
    totalNode.textContent = formatRubShort(total);

    let offset = 0;
    const slices = entries.map((item, index) => {
      const part = total > 0 ? (item[1] / total) * 100 : 0;
      const start = offset;
      const end = offset + part;
      offset = end;
      return {
        name: item[0],
        value: item[1],
        color: palette[index % palette.length],
        start,
        end
      };
    });

    donut.style.background = `conic-gradient(${slices.map((s) => `${s.color} ${s.start}% ${s.end}%`).join(", ")})`;
    legend.innerHTML = slices
      .map(
        (slice) =>
          `<div class='legend-item'><div class='legend-name'><span class='legend-dot' style='background:${slice.color}'></span><span title='${escapeHtml(slice.name)}'>${escapeHtml(slice.name)}</span></div><div class='legend-value'>${formatRubShort(slice.value)}</div></div>`
      )
      .join("");
  }

  function renderFinanceHorizontalChart(containerId, entries, emptyMessage) {
    const container = document.getElementById(containerId);
    if (!container) return;

    if (!entries.length) {
      container.innerHTML = `<div class='text-muted'>${emptyMessage}</div>`;
      return;
    }

    const max = entries[0][1] || 1;
    container.innerHTML = entries
      .map(([label, value]) => {
        const width = Math.max(4, Math.round((value / max) * 100));
        return `<div class='hbar-row'><div class='hbar-head'><div class='hbar-label' title='${escapeHtml(label)}'>${escapeHtml(label)}</div><div class='hbar-value'>${formatRubShort(value)}</div></div><div class='hbar-track'><div class='hbar-fill' style='width:${width}%'></div></div></div>`;
      })
      .join("");
  }

  function getParseDbTabRows() {
    const rows = parseDbData?.[parseDbTab];
    return Array.isArray(rows) ? rows : [];
  }

  function parseDbEmptyMessage(tab) {
    if (tab === "crm") return "CRM выгрузка пока пустая.";
    if (tab === "collected") return "Сбор данных пока пуст.";
    return "Новых компаний вне CRM пока не найдено.";
  }

  function renderParseResultsDatabase() {
    const body = document.getElementById("parseDbBody");
    const summary = document.getElementById("parseDbSummary");
    const pageInfo = document.getElementById("parseDbPageInfo");
    const prevBtn = document.getElementById("parseDbPrevBtn");
    const nextBtn = document.getElementById("parseDbNextBtn");
    if (!body || !summary || !pageInfo || !prevBtn || !nextBtn) return;

    document.querySelectorAll(".parse-db-tab").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.parseDbTab === parseDbTab);
    });

    const rows = getParseDbTabRows();
    const totalPages = Math.max(1, Math.ceil(rows.length / PARSE_DATABASE_PAGE_SIZE));
    if (parseDbPage > totalPages) parseDbPage = totalPages;
    if (parseDbPage < 1) parseDbPage = 1;

    const start = (parseDbPage - 1) * PARSE_DATABASE_PAGE_SIZE;
    const pageRows = rows.slice(start, start + PARSE_DATABASE_PAGE_SIZE);
    body.innerHTML = "";

    pageRows.forEach((row, idx) => {
      const n = start + idx + 1;
      const site = String(row.site || "").trim();
      const siteHref = /^https?:\/\//i.test(site) ? site : `https://${site}`;
      const siteCell = site && site !== "—"
        ? `<a href='${escapeHtml(siteHref)}' target='_blank' rel='noreferrer'>${escapeHtml(site)}</a>`
        : "—";
      body.insertAdjacentHTML(
        "beforeend",
        `<tr><td>${n}</td><td>${escapeHtml(row.category || "—")}</td><td>${escapeHtml(row.name || "—")}</td><td>${escapeHtml(row.inn || "—")}</td><td>${siteCell}</td><td>${escapeHtml(row.source || "—")}</td><td class='text-muted'>${escapeHtml(row.date || "—")}</td></tr>`
      );
    });

    if (!body.children.length) {
      body.insertAdjacentHTML("beforeend", `<tr><td colspan='7' class='text-muted'>${parseDbEmptyMessage(parseDbTab)}</td></tr>`);
    }

    const tabTitle = (
      parseDbTab === "crm"
        ? "CRM выгрузка"
        : parseDbTab === "collected"
          ? "Сбор данных"
          : "Результат"
    );
    summary.textContent = `${tabTitle}: ${rows.length} записей.`;
    pageInfo.textContent = `Страница ${parseDbPage} из ${totalPages}`;
    prevBtn.disabled = parseDbPage <= 1;
    nextBtn.disabled = parseDbPage >= totalPages;
  }

  function renderUsers() {
    const body = document.getElementById("usersBody");
    body.innerHTML = "";

    users.forEach((u) => {
      body.insertAdjacentHTML(
        "beforeend",
        `<tr data-user-login='${u.login}'><td>${u.name}</td><td class='text-muted'>${u.login}</td><td>${u.role}</td><td class='text-muted'>${u.email}</td></tr>`
      );
    });

    if (!body.children.length) {
      body.insertAdjacentHTML("beforeend", "<tr><td colspan='4' class='text-muted'>Нет пользователей.</td></tr>");
    }
  }

  function formatIsoDate(value) {
    if (!value) return "—";
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return value;
    const p = (n) => String(n).padStart(2, "0");
    return `${p(d.getDate())}.${p(d.getMonth() + 1)}.${d.getFullYear()} ${p(d.getHours())}:${p(d.getMinutes())}`;
  }

  function shortUserLabel(fullName) {
    const name = String(fullName || "").trim();
    if (!name) return "—";
    const parts = name.split(/\s+/).filter(Boolean);
    if (parts.length >= 2) return `${parts[0]} ${parts[1][0]}.`;
    return parts[0];
  }

  function sourceLabelFromUrl(rawUrl) {
    const value = String(rawUrl || "").trim();
    if (!value) return value;
    try {
      return new URL(value).hostname || value;
    } catch {
      return value;
    }
  }

  function mergeWithPendingCategoryRuns(serverTasks) {
    const base = Array.isArray(serverTasks) ? [...serverTasks] : [];
    if (!pendingCategoryRuns.size) return base;
    const existingIds = new Set(base.map((task) => String(task?.id || "")));
    const pending = Array.from(pendingCategoryRuns.values()).filter((task) => !existingIds.has(String(task?.id || "")));
    return [...pending, ...base];
  }

  function renderParserSitesRows(body) {
    if (!body) return;
    body.innerHTML = "";
    parserSites.forEach((s) => {
      const notes = (s.notes || "—").slice(0, 90);
      body.insertAdjacentHTML(
        "beforeend",
        `<tr data-parser-domain='${s.domain}'><td>${s.domain}</td><td>${s.parser_kind}</td><td>${s.status}</td><td>${s.is_active ? "Да" : "Нет"}</td><td>${s.has_script ? "Есть" : "Нет"}</td><td>${s.success_runs} / ${s.fail_runs}</td><td class='text-muted'>${formatIsoDate(s.updated_at)}</td><td class='text-muted'>${notes}</td></tr>`
      );
    });
    if (!body.children.length) {
      body.insertAdjacentHTML("beforeend", "<tr><td colspan='8' class='text-muted'>Реестр парсеров пока пуст.</td></tr>");
    }
  }

  function renderParserRegistryModal() {
    const body = document.getElementById("parserRegistryModalBody");
    const wrap = document.getElementById("parserRegistryModalWrap");
    if (!body || !wrap) return;
    if (!isAdmin()) {
      wrap.classList.remove("show");
      return;
    }
    renderParserSitesRows(body);
  }

  function renderParserSites() {
    const card = document.getElementById("parserRegistryCard");
    const body = document.getElementById("parserSitesBody");
    if (card && body) {
      if (!isAdmin()) {
        card.classList.add("hidden");
      } else {
        card.classList.remove("hidden");
        renderParserSitesRows(body);
      }
    }
    renderParserRegistryModal();
  }

  function renderProfile() {
    if (!currentUser) return;

    document.getElementById("miniAvatar").textContent = currentUser.initials || "U";
    document.getElementById("miniName").textContent = currentUser.name || "—";
    document.getElementById("miniRole").textContent = currentUser.role || "—";

    document.getElementById("profileName").textContent = currentUser.name || "—";
    document.getElementById("profileRole").textContent = currentUser.role || "—";
    document.getElementById("profileLogin").textContent = currentUser.login || "—";
    document.getElementById("profileEmail").textContent = currentUser.email || "—";
  }

  function renderFinanceVisibility() {
    const financeBtn = document.getElementById("financeMenuBtn");
    if (isAdmin()) {
      financeBtn.classList.remove("hidden");
    } else {
      financeBtn.classList.add("hidden");
      if (document.getElementById("page-finance").classList.contains("active")) {
        switchPage("home");
      }
    }
  }

  function renderAll() {
    renderProfile();
    renderFinanceVisibility();
    updateTopActions();
    renderHomeAndStats();
    renderActiveUsers();
    renderTasksTables();
    renderNews();
    renderUsers();
    renderParserSites();
    renderParseResultsDatabase();
    if (isAdmin()) renderFinance();
  }

  function switchPage(page) {
    if (page === "finance" && !isAdmin()) {
      showToast("Раздел финансов доступен только администратору");
      page = "home";
    }

    document.querySelectorAll(".page").forEach((node) => node.classList.remove("active"));
    document.querySelectorAll(".menu-item, .menu-subitem").forEach((node) => node.classList.remove("active"));

    const target = document.getElementById(`page-${page}`);
    if (target) target.classList.add("active");

    document.querySelectorAll(`[data-page='${page}']`).forEach((node) => node.classList.add("active"));
    if (page === "parsing" || page === "news") {
      document.querySelector("[data-page='tasks']")?.classList.add("active");
    }

    const titles = {
      home: ["Главная", "Рабочий стол системы"],
      tasks: ["Задачи", "Общая статистика задач"],
      parsing: ["Парсинг", "Новые и текущие задачи парсинга"],
      news: ["Новости", "Новостные задачи и лента"],
      "parse-results": ["Результаты парсинга", "CRM выгрузка, сбор данных и авто-сравнение"],
      finance: ["Финансы", "Детальная аналитика расходов в рублях"],
      users: ["Пользователи", "Личные кабинеты и доступы"]
    };

    const data = titles[page] || titles.home;
    document.getElementById("pageTitle").textContent = data[0];
    document.getElementById("pageSubtitle").textContent = data[1];
    updateTopActions(page);
  }

  function updateTopActions(page) {
    const currentPage = page || document.querySelector(".page.active")?.id?.replace("page-", "") || "home";
    const newTaskBtn = document.getElementById("newTaskBtn");
    const refreshBtn = document.getElementById("refreshBtn");
    const parserRegistryBtn = document.getElementById("parserRegistryTopBtn");
    const listBtn = document.getElementById("newsListTopBtn");
    const addBtn = document.getElementById("newsAddTopBtn");

    refreshBtn.classList.remove("hidden");
    parserRegistryBtn?.classList.add("hidden");
    listBtn.classList.add("hidden");
    addBtn.classList.add("hidden");

    if (["home", "finance", "users", "parse-results"].includes(currentPage)) {
      newTaskBtn.classList.add("hidden");
    } else {
      newTaskBtn.classList.remove("hidden");
    }

    if (currentPage === "parsing" && isAdmin()) {
      parserRegistryBtn?.classList.remove("hidden");
    }
  }

  function openTaskModal() {
    const currentPage = document.querySelector(".page.active")?.id?.replace("page-", "") || "home";
    if (currentPage === "news") {
      openNewsJobModal();
      return;
    }

    document.getElementById("taskModalWrap").classList.add("show");
    const typeInput = document.getElementById("taskType");
    if (typeInput) {
      typeInput.value = currentPage === "parsing" ? "Парсинг" : "Парсинг";
    }
    renderTaskFilterList();
    document.getElementById("taskSource").focus();
  }

  function closeTaskModal() {
    document.getElementById("taskModalWrap").classList.remove("show");
  }

  function openFilterModal() {
    document.getElementById("filterType").value = taskFilter.type;
    document.getElementById("filterStatus").value = taskFilter.status;
    document.getElementById("filterMethod").value = taskFilter.method;
    document.getElementById("filterSource").value = taskFilter.source;
    document.getElementById("filterModalWrap").classList.add("show");
  }

  function closeFilterModal() {
    document.getElementById("filterModalWrap").classList.remove("show");
  }

  function openSourcesModal() {
    renderSourcesModal();
    document.getElementById("sourcesListModalWrap").classList.add("show");
  }

  function closeSourcesModal() {
    document.getElementById("sourcesListModalWrap").classList.remove("show");
  }

  function openSourceAddModal() {
    document.getElementById("sourceAddModalWrap").classList.add("show");
    document.getElementById("sourceUrl").focus();
  }

  function closeSourceAddModal() {
    document.getElementById("sourceAddModalWrap").classList.remove("show");
  }

  function openNewsJobModal() {
    renderNewsPresetList();
    document.getElementById("newsJobModalWrap").classList.add("show");
    document.getElementById("newsJobDescription").focus();
  }

  function closeNewsJobModal() {
    document.getElementById("newsJobModalWrap").classList.remove("show");
  }

  function closeParseResultModal() {
    document.getElementById("parseResultModalWrap").classList.remove("show");
    currentParseTaskId = "";
    parseResultRows = [];
    parseResultPage = 1;
    parseResultCategoryMode = false;
    parseCategorySelectedUrls = new Set();
  }

  function closeUserProfileModal() {
    document.getElementById("userProfileModalWrap").classList.remove("show");
  }

  function closeParserSiteModal() {
    document.getElementById("parserSiteModalWrap")?.classList.remove("show");
  }

  function openParserRegistryModal() {
    if (!isAdmin()) {
      showToast("Доступно только администратору");
      return;
    }
    renderParserRegistryModal();
    document.getElementById("parserRegistryModalWrap")?.classList.add("show");
  }

  function closeParserRegistryModal() {
    document.getElementById("parserRegistryModalWrap")?.classList.remove("show");
  }

  function fillParserSiteForm(data) {
    document.getElementById("parserDomain").value = data.domain || "";
    document.getElementById("parserKind").value = data.parser_kind || "custom_script";
    document.getElementById("parserStatus").value = data.status || "draft";
    document.getElementById("parserIsActive").checked = data.is_active !== false;
    document.getElementById("parserNotes").value = data.notes || "";
    document.getElementById("parserScriptCode").value = data.script_code || "";
  }

  async function openParserSiteModal(domain = "") {
    if (!isAdmin()) {
      showToast("Доступно только администратору");
      return;
    }

    if (!domain) {
      currentParserDomain = "";
      fillParserSiteForm({
        domain: "",
        parser_kind: "custom_script",
        status: "draft",
        is_active: true,
        notes: "",
        script_code: ""
      });
      document.getElementById("parserSiteModalWrap")?.classList.add("show");
      document.getElementById("parserDomain").focus();
      return;
    }

    try {
      const detail = await apiRequest(`/parsers/sites/${encodeURIComponent(domain)}`);
      currentParserDomain = detail.domain;
      fillParserSiteForm(detail);
      document.getElementById("parserSiteModalWrap")?.classList.add("show");
      document.getElementById("parserScriptCode").focus();
    } catch (error) {
      showToast(error.message || "Не удалось открыть настройки парсера");
    }
  }

  async function openUserProfileModal(login) {
    try {
      const profile = await apiRequest(`/users/${encodeURIComponent(login)}/profile`);
      const user = profile.user;
      const showFinance = canSeeFinance();

      document.getElementById("userProfileTitle").textContent = `Профиль: ${user.name}`;
      document.getElementById("upName").textContent = user.name;
      document.getElementById("upRole").textContent = user.role;
      document.getElementById("upLogin").textContent = user.login;
      document.getElementById("upEmail").textContent = user.email;
      document.getElementById("upTotal").textContent = String(profile.total);
      document.getElementById("upStatus").textContent = `${profile.running} / ${profile.done} / ${profile.err}`;
      const spendRow = document.getElementById("upSpendRow");
      if (spendRow) {
        if (showFinance) {
          spendRow.classList.remove("hidden");
        } else {
          spendRow.classList.add("hidden");
        }
      }
      document.getElementById("upSpend").textContent = `${Number(profile.tokens_total || 0).toLocaleString("ru-RU")} / ₽ ${Number(profile.spend_total || 0).toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
      document.getElementById("upLeads").textContent = String(profile.leads_total || 0);

      const body = document.getElementById("userProfileTasksBody");
      body.innerHTML = "";

      profile.last_tasks.forEach((task) => {
        const costClass = isNegativeCost(task.cost) ? "text-red" : "text-ok";
        const financeCells = showFinance
          ? `<td class='text-muted fin-col'>${task.tokens}</td><td class='${costClass} fin-col'>${task.cost}</td>`
          : "";
        body.insertAdjacentHTML(
          "beforeend",
          `<tr><td class='text-muted'>${task.date}</td><td>${task.type}</td><td>${task.source}</td><td>${formatStatus(task.status)}</td>${financeCells}</tr>`
        );
      });

      if (!body.children.length) {
        body.insertAdjacentHTML("beforeend", `<tr><td colspan='${showFinance ? 6 : 4}' class='text-muted'>У пользователя пока нет задач.</td></tr>`);
      }

      document.getElementById("userProfileModalWrap").classList.add("show");
    } catch (error) {
      showToast(error.message || "Не удалось открыть профиль пользователя");
    }
  }

  function isCategorySelectionRows(rows) {
    return Array.isArray(rows) && rows.length > 0 && rows.every((row) => String(row.kind || "lead") === "category");
  }

  function getAllCategoryUrls() {
    if (!parseResultCategoryMode) return [];
    const out = [];
    const seen = new Set();
    parseResultRows.forEach((row) => {
      const url = String(row?.site || "").trim();
      if (!url || seen.has(url)) return;
      seen.add(url);
      out.push(url);
    });
    return out;
  }

  function updateCategorySelectAllState() {
    const allCheckbox = document.getElementById("parseSelectAllCategories");
    if (!allCheckbox) return;
    if (!parseResultCategoryMode) {
      allCheckbox.checked = false;
      return;
    }
    const allUrls = getAllCategoryUrls();
    if (!allUrls.length) {
      allCheckbox.checked = false;
      return;
    }
    allCheckbox.checked = allUrls.every((url) => parseCategorySelectedUrls.has(url));
  }

  function getParseResultTotalPages() {
    return Math.max(1, Math.ceil(parseResultRows.length / PARSE_RESULTS_PAGE_SIZE));
  }

  function renderParseResultRows(task) {
    const body = document.getElementById("parseResultBody");
    const categoryTools = document.getElementById("parseCategoryTools");
    const categoryHint = document.getElementById("parseCategoryHint");
    const exportBtn = document.getElementById("exportToSheetBtn");
    const selectAllCheckbox = document.getElementById("parseSelectAllCategories");
    const pagerWrap = document.getElementById("parseResultPagination");
    const pageInfo = document.getElementById("parseResultPageInfo");
    const prevBtn = document.getElementById("parseResultPrevBtn");
    const nextBtn = document.getElementById("parseResultNextBtn");

    body.innerHTML = "";
    const totalPages = getParseResultTotalPages();
    if (parseResultPage > totalPages) parseResultPage = totalPages;
    if (parseResultPage < 1) parseResultPage = 1;
    const start = (parseResultPage - 1) * PARSE_RESULTS_PAGE_SIZE;
    const pageRows = parseResultRows.slice(start, start + PARSE_RESULTS_PAGE_SIZE);

    if (parseResultCategoryMode) {
      pageRows.forEach((row) => {
        const link = String(row.site || "").trim();
        const checked = parseCategorySelectedUrls.has(link) ? " checked" : "";
        body.insertAdjacentHTML(
          "beforeend",
          `<tr>
            <td><label class='check-row'><input class='parse-category-check' type='checkbox' data-url='${escapeHtml(link)}'${checked}><span>${row.n}</span></label></td>
            <td>${escapeHtml(row.cat || "Категория")}</td>
            <td>${escapeHtml(row.name || "Без названия")}</td>
            <td>—</td>
            <td>—</td>
            <td><a href='${escapeHtml(link)}' target='_blank' rel='noopener noreferrer'>${escapeHtml(link)}</a></td>
          </tr>`
        );
      });
      if (categoryTools) categoryTools.classList.remove("hidden");
      if (categoryHint) {
        categoryHint.textContent = `Найдено категорий: ${parseResultRows.length}. Выбрано: ${parseCategorySelectedUrls.size}.`;
      }
      if (exportBtn) exportBtn.classList.add("hidden");
      if (pagerWrap) {
        if (parseResultRows.length > PARSE_RESULTS_PAGE_SIZE) {
          pagerWrap.classList.remove("hidden");
        } else {
          pagerWrap.classList.add("hidden");
        }
      }
      if (pageInfo) pageInfo.textContent = `Страница ${parseResultPage} из ${totalPages}`;
      if (prevBtn) prevBtn.disabled = parseResultPage <= 1;
      if (nextBtn) nextBtn.disabled = parseResultPage >= totalPages;
      document.getElementById("parseResultTitle").textContent = `Анализ сайта: ${task.source}`;
      updateCategorySelectAllState();
      return;
    }

    pageRows.forEach((row) => {
      body.insertAdjacentHTML(
        "beforeend",
        `<tr><td>${row.n}</td><td>${escapeHtml(row.cat)}</td><td>${escapeHtml(row.name)}</td><td>${escapeHtml(row.inn)}</td><td>${escapeHtml(row.rev)}</td><td><a href='${escapeHtml(row.site)}' target='_blank' rel='noopener noreferrer'>${escapeHtml(row.site)}</a></td></tr>`
      );
    });

    if (!parseResultRows.length) {
      body.insertAdjacentHTML("beforeend", "<tr><td colspan='6' class='text-muted'>Результатов пока нет.</td></tr>");
    }

    if (categoryTools) categoryTools.classList.add("hidden");
    if (exportBtn) exportBtn.classList.remove("hidden");
    if (pagerWrap) {
      if (parseResultRows.length > PARSE_RESULTS_PAGE_SIZE) {
        pagerWrap.classList.remove("hidden");
      } else {
        pagerWrap.classList.add("hidden");
      }
    }
    if (pageInfo) pageInfo.textContent = `Страница ${parseResultPage} из ${totalPages}`;
    if (prevBtn) prevBtn.disabled = parseResultPage <= 1;
    if (nextBtn) nextBtn.disabled = parseResultPage >= totalPages;
    document.getElementById("parseResultTitle").textContent = `Результаты парсинга: ${task.source}`;
  }

  async function runSelectedCategoryParses() {
    const selectedUrls = parseResultCategoryMode
      ? Array.from(parseCategorySelectedUrls)
      : Array.from(new Set(
          Array.from(document.querySelectorAll("#parseResultBody .parse-category-check:checked"))
            .map((node) => String(node.dataset.url || "").trim())
            .filter(Boolean)
        ));
    if (!selectedUrls.length) {
      showToast("Выберите хотя бы одну категорию");
      return;
    }

    const runBtn = document.getElementById("parseRunSelectedBtn");
    if (runBtn) runBtn.disabled = true;
    const selectedFilters = getActiveParseFilters();
    const availableFiltersCount = normalizeEquipmentFilters(newsFilterPresets).length;
    if (availableFiltersCount > 0 && !selectedFilters.length) {
      if (runBtn) runBtn.disabled = false;
      showToast("Выберите хотя бы один тип оборудования");
      return;
    }

    const urlsToRun = [...selectedUrls];
    const batchStamp = Date.now();
    const queuedItems = urlsToRun.map((url, idx) => {
      const tmpId = `tmp_cat_${batchStamp}_${idx + 1}`;
      return {
        tmpId,
        url,
        optimisticTask: {
          id: tmpId,
          date: formatIsoDate(new Date().toISOString()),
          type: "Парсинг",
          source: sourceLabelFromUrl(url),
          method: "auto",
          status: "run",
          tokens: "—",
          cost: "—",
          user: shortUserLabel(currentUser?.name),
          owner: currentUser?.login || ""
        }
      };
    });

    queuedItems.forEach((item) => pendingCategoryRuns.set(item.tmpId, item.optimisticTask));
    tasks = [...queuedItems.map((item) => item.optimisticTask), ...tasks];
    renderAll();

    closeParseResultModal();
    if (runBtn) runBtn.disabled = false;
    showToast(`Запускаю ${urlsToRun.length} задач по категориям в фоне...`);

    void (async () => {
      let ok = 0;
      let fail = 0;
      let cursor = 0;
      const concurrency = Math.min(4, Math.max(1, queuedItems.length));

      const worker = async () => {
        while (cursor < queuedItems.length) {
          const idx = cursor;
          cursor += 1;
          const item = queuedItems[idx];
          if (!item) continue;
          const { url, tmpId } = item;
          try {
            const createdTask = await apiRequest("/parsing/run", {
              method: "POST",
              body: { url, method: "auto", filters: selectedFilters }
            });
            pendingCategoryRuns.delete(tmpId);
            if (createdTask && createdTask.id) {
              tasks = [createdTask, ...tasks.filter((task) => task.id !== tmpId && task.id !== createdTask.id)];
            } else {
              tasks = tasks.filter((task) => task.id !== tmpId);
            }
            renderAll();
            ok += 1;
          } catch {
            pendingCategoryRuns.delete(tmpId);
            tasks = tasks.map((task) => {
              if (task.id !== tmpId) return task;
              return { ...task, status: "err" };
            });
            renderAll();
            fail += 1;
          }
        }
      };

      await Promise.all(Array.from({ length: concurrency }, () => worker()));

      try {
        await loadAllData();
      } catch {
        // Keep UI usable even if refresh fails.
      }
      showToast(fail ? `Запуск завершён: ${ok} успешно, ${fail} ошибок` : `Запуск завершён: ${ok} задач`);
    })();
  }

  async function openParseResultModal(taskId) {
    const task = tasks.find((item) => item.id === taskId);
    if (!task) return;

    try {
      if (!parseResultsCache[taskId]) {
        parseResultsCache[taskId] = await apiRequest(`/parsing/results/${encodeURIComponent(taskId)}`);
      }

      parseResultRows = Array.isArray(parseResultsCache[taskId]) ? parseResultsCache[taskId] : [];
      parseResultCategoryMode = isCategorySelectionRows(parseResultRows);
      parseResultPage = 1;
      if (parseResultCategoryMode) {
        parseCategorySelectedUrls = new Set(getAllCategoryUrls());
      } else {
        parseCategorySelectedUrls = new Set();
      }
      renderParseResultRows(task);

      currentParseTaskId = taskId;
      document.getElementById("parseResultModalWrap").classList.add("show");
    } catch (error) {
      showToast(error.message || "Не удалось загрузить результаты парсинга");
    }
  }

  async function loadAllData() {
    const activePage = document.querySelector(".page.active")?.id?.replace("page-", "") || "home";
    const applyServerTaskFilter = hasActiveTaskFilter() && activePage === "tasks";
    const tasksPromise = applyServerTaskFilter
      ? apiRequest("/tasks/filter", { method: "POST", body: taskFilter })
      : apiRequest("/tasks");

    const usersPromise = isAdmin() ? apiRequest("/users") : Promise.resolve([currentUser].filter(Boolean));
    const financeSummaryPromise = isAdmin() ? apiRequest("/finance/summary") : Promise.resolve(null);
    const financeRowsPromise = isAdmin() ? apiRequest("/finance/rows") : Promise.resolve([]);
    const parserSitesPromise = isAdmin() ? apiRequest("/parsers/sites") : Promise.resolve([]);
    const parseDbCrmPromise = apiRequest("/parse-results/crm");
    const parseDbCollectedPromise = apiRequest("/parse-results/collected");
    const parseDbResultPromise = apiRequest("/parse-results/result");

    const results = await Promise.allSettled([
      apiRequest("/dashboard/summary"),
      tasksPromise,
      usersPromise,
      apiRequest("/news/feed"),
      apiRequest("/news/sources"),
      apiRequest("/news/filter-presets"),
      parserSitesPromise,
      financeSummaryPromise,
      financeRowsPromise,
      parseDbCrmPromise,
      parseDbCollectedPromise,
      parseDbResultPromise
    ]);

    const getValue = (index, fallback) => (
      results[index]?.status === "fulfilled" ? results[index].value : fallback
    );

    if (results[1]?.status !== "fulfilled") {
      throw (results[1].reason || new Error("Не удалось загрузить список задач"));
    }

    dashboardSummary = getValue(0, dashboardSummary || null);
    tasks = mergeWithPendingCategoryRuns(Array.isArray(getValue(1, [])) ? getValue(1, []) : []);
    users = Array.isArray(getValue(2, [])) ? getValue(2, []) : [];
    newsFeed = Array.isArray(getValue(3, [])) ? getValue(3, []) : [];
    newsSources = Array.isArray(getValue(4, [])) ? getValue(4, []) : [];
    newsFilterPresets = Array.isArray(getValue(5, [])) ? getValue(5, []) : [];
    syncEquipmentSelections();
    parserSites = Array.isArray(getValue(6, [])) ? getValue(6, []) : [];
    financeSummary = getValue(7, financeSummary || null);
    financeRows = Array.isArray(getValue(8, [])) ? getValue(8, []) : [];
    parseDbData = {
      crm: Array.isArray(getValue(9, [])) ? getValue(9, []) : [],
      collected: Array.isArray(getValue(10, [])) ? getValue(10, []) : [],
      result: Array.isArray(getValue(11, [])) ? getValue(11, []) : []
    };
    parseResultsCache = {};

    renderAll();
  }

  async function refreshNewsNow() {
    const jobs = await apiRequest("/news/jobs");
    if (!Array.isArray(jobs) || !jobs.length) {
      showToast("Сначала создайте новостную задачу");
      return;
    }

    const runResult = await apiRequest(`/news/jobs/${jobs[0].id}/run-now`, {
      method: "POST"
    });

    await loadAllData();
    const items = Number(runResult.items || 0);
    const fetched = Number(runResult.fetched || 0);
    const matched = Number(runResult.matched || 0);
    if (Number.isFinite(fetched) && Number.isFinite(matched) && fetched > 0) {
      showToast(`Новости: добавлено ${items} (найдено ${matched} из ${fetched})`);
    } else {
      showToast(`Новости обновлены: ${items}`);
    }
  }

  function showApp() {
    document.getElementById("authScreen").classList.add("hidden");
    document.getElementById("app").classList.remove("hidden");
  }

  function showAuth() {
    document.getElementById("app").classList.add("hidden");
    document.getElementById("authScreen").classList.remove("hidden");
  }

  async function bootstrapSession() {
    if (!accessToken) return;

    try {
      currentUser = await apiRequest("/auth/me");
      showApp();
      await loadAllData();
      switchPage("home");
    } catch {
      localStorage.removeItem(STORAGE_KEYS.token);
      accessToken = "";
      currentUser = null;
      showAuth();
    }
  }

  function setupEvents() {
    document.getElementById("loginForm").addEventListener("submit", async (event) => {
      event.preventDefault();
      const login = document.getElementById("loginInput").value.trim();
      const password = document.getElementById("passwordInput").value.trim();
      if (!login || !password) return;

      try {
        const tokenData = await apiRequest("/auth/login", {
          method: "POST",
          body: { login, password },
          auth: false
        });

        accessToken = tokenData.access_token;
        localStorage.setItem(STORAGE_KEYS.token, accessToken);
        currentUser = await apiRequest("/auth/me");

        showApp();
        await loadAllData();
        switchPage("home");
        showToast(`Добро пожаловать, ${currentUser.name}`);
      } catch (error) {
        showToast(error.message || "Неверный логин или пароль");
      }
    });

    document.getElementById("logoutBtn").addEventListener("click", () => {
      localStorage.removeItem(STORAGE_KEYS.token);
      accessToken = "";
      currentUser = null;
      users = [];
      tasks = [];
      newsSources = [];
      newsFeed = [];
      newsFilterPresets = [];
      parseEquipmentFilters = [];
      newsJobEquipmentFilters = [];
      parserSites = [];
      financeSummary = null;
      financeRows = [];
      parseDbData = { crm: [], collected: [], result: [] };
      parseDbTab = "crm";
      parseDbPage = 1;
      parseResultsCache = {};
      currentParserDomain = "";
      newsFeedFilter = { ...DEFAULT_NEWS_FILTER };
      financeFilter = { ...DEFAULT_FINANCE_FILTER };
      financePeriodDays = 30;
      pendingCategoryRuns = new Map();
      document.getElementById("loginForm").reset();
      showAuth();
      showToast("Вы вышли из системы");
    });

    document.getElementById("menu").addEventListener("click", (event) => {
      const item = event.target.closest("[data-page]");
      if (!item) return;
      switchPage(item.dataset.page);
    });

    document.getElementById("refreshBtn").addEventListener("click", async () => {
      try {
        const activePage = document.querySelector(".page.active")?.id?.replace("page-", "") || "home";
        currentUser = await apiRequest("/auth/me");
        if (activePage === "news") {
          await refreshNewsNow();
        } else {
          await loadAllData();
          showToast("Данные обновлены");
        }
      } catch (error) {
        showToast(error.message || "Не удалось обновить данные");
      }
    });

    document.getElementById("parseDbTabs")?.addEventListener("click", (event) => {
      const tabBtn = event.target.closest("[data-parse-db-tab]");
      if (!tabBtn) return;
      const nextTab = tabBtn.dataset.parseDbTab;
      if (!nextTab || nextTab === parseDbTab) return;
      parseDbTab = nextTab;
      parseDbPage = 1;
      renderParseResultsDatabase();
    });
    document.getElementById("parseDbPrevBtn")?.addEventListener("click", () => {
      if (parseDbPage <= 1) return;
      parseDbPage -= 1;
      renderParseResultsDatabase();
    });
    document.getElementById("parseDbNextBtn")?.addEventListener("click", () => {
      const totalPages = Math.max(1, Math.ceil(getParseDbTabRows().length / PARSE_DATABASE_PAGE_SIZE));
      if (parseDbPage >= totalPages) return;
      parseDbPage += 1;
      renderParseResultsDatabase();
    });
    document.getElementById("parseResultsRefreshBtn")?.addEventListener("click", async () => {
      try {
        await loadAllData();
        showToast("Раздел результатов обновлён");
      } catch (error) {
        showToast(error.message || "Не удалось обновить раздел");
      }
    });

    document.getElementById("newTaskBtn").addEventListener("click", openTaskModal);
    document.getElementById("parserRegistryTopBtn")?.addEventListener("click", openParserRegistryModal);
    document.querySelectorAll("[data-open-modal='task']").forEach((btn) => btn.addEventListener("click", openTaskModal));
    document.querySelectorAll("[data-close-modal='task']").forEach((btn) => btn.addEventListener("click", closeTaskModal));
    document.getElementById("taskModalWrap").addEventListener("click", (event) => {
      if (event.target.id === "taskModalWrap") closeTaskModal();
    });

    document.getElementById("openFilterBtn").addEventListener("click", openFilterModal);
    document.getElementById("openFilterBtnAll").addEventListener("click", openFilterModal);
    document.querySelectorAll("[data-close-modal='filter']").forEach((btn) => btn.addEventListener("click", closeFilterModal));
    document.getElementById("filterModalWrap").addEventListener("click", (event) => {
      if (event.target.id === "filterModalWrap") closeFilterModal();
    });

    document.getElementById("newsListTopBtn")?.addEventListener("click", openSourcesModal);
    document.getElementById("newsAddTopBtn")?.addEventListener("click", openSourceAddModal);
    document.getElementById("newsOpenSourcesBtn")?.addEventListener("click", openSourcesModal);
    document.getElementById("newsOpenAddSourceBtn")?.addEventListener("click", openSourceAddModal);
    document.getElementById("newsFilterQuery")?.addEventListener("input", (event) => {
      newsFeedFilter.query = event.target.value;
      renderNews();
    });
    document.getElementById("newsFilterSource")?.addEventListener("change", (event) => {
      newsFeedFilter.source = event.target.value;
      renderNews();
    });
    document.getElementById("newsFilterResetBtn")?.addEventListener("click", () => {
      newsFeedFilter = { ...DEFAULT_NEWS_FILTER };
      renderNews();
    });
    document.getElementById("taskFilterSelectAll")?.addEventListener("change", (event) => {
      const checked = Boolean(event.target.checked);
      parseEquipmentFilters = checked ? normalizeEquipmentFilters(newsFilterPresets) : [];
      renderTaskFilterList();
    });
    document.getElementById("taskFilterList")?.addEventListener("change", (event) => {
      const check = event.target.closest(".equipment-filter-check[data-scope='task']");
      if (!check) return;
      const value = String(check.dataset.filter || "").trim();
      if (!value) return;
      parseEquipmentFilters = toggleEquipmentFilterSelection(parseEquipmentFilters, value, check.checked);
      renderTaskFilterList();
    });
    document.getElementById("newsPresetSelectAll")?.addEventListener("change", (event) => {
      const checked = Boolean(event.target.checked);
      newsJobEquipmentFilters = checked ? normalizeEquipmentFilters(newsFilterPresets) : [];
      renderNewsPresetList();
    });
    document.getElementById("newsPresetList")?.addEventListener("change", (event) => {
      const check = event.target.closest(".equipment-filter-check[data-scope='news']");
      if (!check) return;
      const value = String(check.dataset.filter || "").trim();
      if (!value) return;
      newsJobEquipmentFilters = toggleEquipmentFilterSelection(newsJobEquipmentFilters, value, check.checked);
      renderNewsPresetList();
    });
    document.getElementById("finPeriodSwitch")?.addEventListener("click", (event) => {
      const btn = event.target.closest("[data-fin-period]");
      if (!btn) return;
      const period = Number(btn.dataset.finPeriod);
      if (!Number.isFinite(period) || period <= 0) return;
      financePeriodDays = period;
      if (isAdmin()) renderFinance();
    });
    document.getElementById("finFilterUser")?.addEventListener("change", (event) => {
      financeFilter.user = event.target.value;
      if (isAdmin()) renderFinance();
    });
    document.getElementById("finFilterType")?.addEventListener("change", (event) => {
      financeFilter.type = event.target.value;
      if (isAdmin()) renderFinance();
    });
    document.getElementById("finFilterSource")?.addEventListener("input", (event) => {
      financeFilter.source = event.target.value;
      if (isAdmin()) renderFinance();
    });
    document.getElementById("finFilterResetBtn")?.addEventListener("click", () => {
      financeFilter = { ...DEFAULT_FINANCE_FILTER };
      if (isAdmin()) renderFinance();
    });

    document.querySelectorAll("[data-close-modal='sourcesList']").forEach((btn) => btn.addEventListener("click", closeSourcesModal));
    document.getElementById("sourcesListModalWrap").addEventListener("click", (event) => {
      if (event.target.id === "sourcesListModalWrap") closeSourcesModal();
    });

    document.querySelectorAll("[data-close-modal='sourcesAdd']").forEach((btn) => btn.addEventListener("click", closeSourceAddModal));
    document.getElementById("sourceAddModalWrap").addEventListener("click", (event) => {
      if (event.target.id === "sourceAddModalWrap") closeSourceAddModal();
    });

    document.querySelectorAll("[data-close-modal='newsJob']").forEach((btn) => btn.addEventListener("click", closeNewsJobModal));
    document.getElementById("newsJobModalWrap")?.addEventListener("click", (event) => {
      if (event.target.id === "newsJobModalWrap") closeNewsJobModal();
    });

    document.querySelectorAll("[data-close-modal='parseResult']").forEach((btn) => btn.addEventListener("click", closeParseResultModal));
    document.getElementById("parseResultModalWrap").addEventListener("click", (event) => {
      if (event.target.id === "parseResultModalWrap") closeParseResultModal();
    });
    document.getElementById("parseRunSelectedBtn")?.addEventListener("click", async () => {
      try {
        await runSelectedCategoryParses();
      } catch (error) {
        showToast(error.message || "Не удалось запустить выбранные категории");
      }
    });
    document.getElementById("parseResultPrevBtn")?.addEventListener("click", () => {
      if (parseResultPage <= 1) return;
      parseResultPage -= 1;
      const task = tasks.find((item) => item.id === currentParseTaskId);
      if (task) renderParseResultRows(task);
    });
    document.getElementById("parseResultNextBtn")?.addEventListener("click", () => {
      const totalPages = getParseResultTotalPages();
      if (parseResultPage >= totalPages) return;
      parseResultPage += 1;
      const task = tasks.find((item) => item.id === currentParseTaskId);
      if (task) renderParseResultRows(task);
    });
    document.getElementById("parseSelectAllCategories")?.addEventListener("change", (event) => {
      if (!parseResultCategoryMode) return;
      const checked = Boolean(event.target.checked);
      parseCategorySelectedUrls = checked ? new Set(getAllCategoryUrls()) : new Set();
      const task = tasks.find((item) => item.id === currentParseTaskId);
      if (task) renderParseResultRows(task);
    });
    document.getElementById("parseResultBody")?.addEventListener("change", (event) => {
      if (!parseResultCategoryMode) return;
      const check = event.target.closest(".parse-category-check");
      if (!check) return;
      const url = String(check.dataset.url || "").trim();
      if (!url) return;
      if (check.checked) parseCategorySelectedUrls.add(url);
      else parseCategorySelectedUrls.delete(url);
      updateCategorySelectAllState();
      const categoryHint = document.getElementById("parseCategoryHint");
      if (categoryHint) {
        categoryHint.textContent = `Найдено категорий: ${parseResultRows.length}. Выбрано: ${parseCategorySelectedUrls.size}.`;
      }
    });
    document.getElementById("exportToSheetBtn")?.addEventListener("click", async () => {
      if (!currentParseTaskId) {
        showToast("Не выбрана задача парсинга");
        return;
      }
      try {
        const result = await apiRequest(`/parsing/export/${encodeURIComponent(currentParseTaskId)}/google-sheet`, {
          method: "POST"
        });
        if (result.status === "disabled") {
          showToast("Выгрузка отключена в настройках backend");
          return;
        }
        if (result.status === "already_exported") {
          showToast(`Уже выгружено. Пропущено строк: ${result.skipped}`);
          return;
        }
        showToast(`Выгрузка выполнена: добавлено ${result.appended}, пропущено ${result.skipped}`);
      } catch (error) {
        showToast(error.message || "Не удалось выгрузить данные в Google Sheets");
      }
    });
    document.querySelectorAll("[data-close-modal='parserSite']").forEach((btn) => btn.addEventListener("click", closeParserSiteModal));
    document.querySelectorAll("[data-close-modal='parserRegistry']").forEach((btn) => btn.addEventListener("click", closeParserRegistryModal));
    document.getElementById("parserRegistryModalWrap")?.addEventListener("click", (event) => {
      if (event.target.id === "parserRegistryModalWrap") closeParserRegistryModal();
    });
    document.getElementById("parserSiteModalWrap")?.addEventListener("click", (event) => {
      if (event.target.id === "parserSiteModalWrap") closeParserSiteModal();
    });
    document.getElementById("parserRefreshBtn")?.addEventListener("click", async () => {
      try {
        await loadAllData();
        showToast("Реестр парсеров обновлён");
      } catch (error) {
        showToast(error.message || "Не удалось обновить реестр парсеров");
      }
    });
    document.getElementById("parserAddSiteBtn")?.addEventListener("click", () => openParserSiteModal(""));
    document.getElementById("parserRegistryModalAddBtn")?.addEventListener("click", () => openParserSiteModal(""));
    document.getElementById("parserRegistryModalRefreshBtn")?.addEventListener("click", async () => {
      try {
        await loadAllData();
        showToast("Реестр парсеров обновлён");
      } catch (error) {
        showToast(error.message || "Не удалось обновить реестр парсеров");
      }
    });
    document.getElementById("parserSitesBody")?.addEventListener("click", async (event) => {
      const row = event.target.closest("tr[data-parser-domain]");
      if (!row) return;
      await openParserSiteModal(row.dataset.parserDomain);
    });
    document.getElementById("parserRegistryModalBody")?.addEventListener("click", async (event) => {
      const row = event.target.closest("tr[data-parser-domain]");
      if (!row) return;
      await openParserSiteModal(row.dataset.parserDomain);
    });
    document.getElementById("parserGenerateDraftBtn")?.addEventListener("click", async () => {
      const domain = document.getElementById("parserDomain").value.trim();
      if (!domain) {
        showToast("Введите домен");
        return;
      }
      try {
        const detail = await apiRequest("/parsers/sites/generate-draft", {
          method: "POST",
          body: { domain, force: true }
        });
        currentParserDomain = detail.domain;
        fillParserSiteForm(detail);
        await loadAllData();
        showToast("Draft-скрипт сгенерирован");
      } catch (error) {
        showToast(error.message || "Не удалось сгенерировать draft");
      }
    });

    document.querySelectorAll("[data-close-modal='userProfile']").forEach((btn) => btn.addEventListener("click", closeUserProfileModal));
    document.getElementById("userProfileModalWrap").addEventListener("click", (event) => {
      if (event.target.id === "userProfileModalWrap") closeUserProfileModal();
    });

    document.getElementById("taskForm").addEventListener("submit", (event) => {
      event.preventDefault();

      const source = document.getElementById("taskSource").value.trim();
      const type = "Парсинг";
      const method = "auto";
      const submitBtn = event.target.querySelector("button[type='submit']");
      if (!source) return;
      const selectedFilters = getActiveParseFilters();
      const availableFiltersCount = normalizeEquipmentFilters(newsFilterPresets).length;
      if (availableFiltersCount > 0 && !selectedFilters.length) {
        showToast("Выберите хотя бы один тип оборудования");
        return;
      }

      const optimisticId = `tmp_${Date.now()}`;
      const normalizedSource = (() => {
        try {
          return new URL(source).hostname || source;
        } catch {
          return source;
        }
      })();
      const optimisticTask = {
        id: optimisticId,
        date: formatIsoDate(new Date().toISOString()),
        type,
        source: normalizedSource,
        method,
        status: "run",
        tokens: "—",
        cost: "—",
        user: shortUserLabel(currentUser?.name),
        owner: currentUser?.login || ""
      };

      const requestPayload = type === "Парсинг"
        ? { path: "/parsing/run", body: { url: source, method, filters: selectedFilters } }
        : { path: "/tasks", body: { type, source, method } };

      const defaultBtnText = submitBtn?.textContent || "Создать";
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = "Создание...";
      }
      tasks = [optimisticTask, ...tasks.filter((item) => item.id !== optimisticId)];
      renderAll();
      event.target.reset();
      closeTaskModal();
      if (submitBtn) {
        submitBtn.disabled = false;
        submitBtn.textContent = defaultBtnText;
      }
      showToast("Задача отправлена в очередь и выполняется в фоне.");

      void (async () => {
        try {
          const createdTask = await apiRequest(requestPayload.path, {
            method: "POST",
            body: requestPayload.body
          });

          if (createdTask && createdTask.id) {
            tasks = [createdTask, ...tasks.filter((item) => item.id !== optimisticId && item.id !== createdTask.id)];
            renderAll();
          }

          try {
            await loadAllData();
          } catch {
            // Task is already created and shown locally; keep UI responsive.
          }
          showToast("Новая задача создана");
        } catch (error) {
          tasks = tasks.filter((item) => item.id !== optimisticId);
          renderAll();
          showToast(error.message || "Не удалось создать задачу");
        }
      })();
    });

    const parseForm = document.getElementById("parseForm");
    if (parseForm) {
      parseForm.addEventListener("submit", async (event) => {
        event.preventDefault();

        const url = document.getElementById("parseUrl").value.trim();
        const method = "auto";
        if (!url) return;
        const selectedFilters = getActiveParseFilters();
        const availableFiltersCount = normalizeEquipmentFilters(newsFilterPresets).length;
        if (availableFiltersCount > 0 && !selectedFilters.length) {
          showToast("Выберите хотя бы один тип оборудования");
          return;
        }

        try {
          const createdTask = await apiRequest("/parsing/run", {
            method: "POST",
            body: { url, method, filters: selectedFilters }
          });

          if (createdTask && createdTask.id) {
            tasks = [createdTask, ...tasks.filter((item) => item.id !== createdTask.id)];
            renderAll();
          }

          try {
            await loadAllData();
          } catch {
            // Task is already created and shown locally; keep UI responsive.
          }
          event.target.reset();
          showToast("Задача парсинга добавлена");
        } catch (error) {
          showToast(error.message || "Не удалось запустить парсинг");
        }
      });
    }

    document.getElementById("parseHistoryBody").addEventListener("click", async (event) => {
      const row = event.target.closest("tr[data-task-id]");
      if (!row) return;
      await openParseResultModal(row.dataset.taskId);
    });

    document.getElementById("usersBody").addEventListener("click", async (event) => {
      const row = event.target.closest("tr[data-user-login]");
      if (!row) return;
      await openUserProfileModal(row.dataset.userLogin);
    });

    document.getElementById("sourceForm").addEventListener("submit", async (event) => {
      event.preventDefault();

      const url = document.getElementById("sourceUrl").value.trim();
      const sourceType = document.getElementById("sourceType").value;
      if (!url) return;

      try {
        await apiRequest("/news/sources", {
          method: "POST",
          body: { url, source_type: sourceType }
        });

        await loadAllData();
        event.target.reset();
        closeSourceAddModal();
        showToast("Источник добавлен");
      } catch (error) {
        showToast(error.message || "Не удалось добавить источник");
      }
    });

    document.getElementById("newsJobForm")?.addEventListener("submit", async (event) => {
      event.preventDefault();

      const description = document.getElementById("newsJobDescription").value.trim();
      const sourceUrl = document.getElementById("newsJobSourceUrl").value.trim();
      const sourceType = document.getElementById("newsJobSourceType").value;
      const mode = "auto";
      const frequency = document.getElementById("newsJobFrequency").value;
      const summaryTime = document.getElementById("newsJobTime").value || "09:00";
      const selectedFilters = getActiveNewsFilters();
      const availableFiltersCount = normalizeEquipmentFilters(newsFilterPresets).length;
      if (availableFiltersCount > 0 && !selectedFilters.length) {
        showToast("Выберите хотя бы один тип оборудования");
        return;
      }
      if (!description && !sourceUrl) {
        showToast("Заполните описание задачи или добавьте источник");
        return;
      }

      try {
        let sourceAdded = false;
        if (sourceUrl) {
          const exists = newsSources.some((item) => String(item.url || "").trim() === sourceUrl);
          if (!exists) {
            await apiRequest("/news/sources", {
              method: "POST",
              body: { url: sourceUrl, source_type: sourceType }
            });
            sourceAdded = true;
          }
        }

        if (description) {
          await apiRequest("/news/jobs", {
            method: "POST",
            body: {
              description,
              mode,
              frequency,
              summary_time: summaryTime,
              filters: selectedFilters
            }
          });
        }

        await loadAllData();
        event.target.reset();
        document.getElementById("newsJobTime").value = "09:00";
        closeNewsJobModal();
        if (description && sourceAdded) {
          showToast("Источник добавлен и задача сохранена");
        } else if (description) {
          showToast("Новостная задача сохранена");
        } else if (sourceAdded) {
          showToast("Источник добавлен");
        } else {
          showToast("Источник уже есть в списке");
        }
      } catch (error) {
        showToast(error.message || "Не удалось сохранить новостную задачу");
      }
    });

    document.getElementById("parserSiteForm")?.addEventListener("submit", async (event) => {
      event.preventDefault();
      const domain = document.getElementById("parserDomain").value.trim();
      if (!domain) {
        showToast("Введите домен");
        return;
      }

      const payload = {
        domain,
        parser_kind: document.getElementById("parserKind").value,
        status: document.getElementById("parserStatus").value,
        is_active: document.getElementById("parserIsActive").checked,
        notes: document.getElementById("parserNotes").value.trim(),
        script_code: document.getElementById("parserScriptCode").value
      };

      try {
        const detail = await apiRequest("/parsers/sites/upsert", {
          method: "POST",
          body: payload
        });
        currentParserDomain = detail.domain;
        await loadAllData();
        closeParserSiteModal();
        showToast("Парсер сохранён");
      } catch (error) {
        showToast(error.message || "Не удалось сохранить парсер");
      }
    });

    document.getElementById("filterForm").addEventListener("submit", async (event) => {
      event.preventDefault();
      taskFilter = {
        type: document.getElementById("filterType").value,
        status: document.getElementById("filterStatus").value,
        method: document.getElementById("filterMethod").value,
        source: document.getElementById("filterSource").value.trim()
      };

      try {
        await loadAllData();
        closeFilterModal();
        showToast("Фильтры применены");
      } catch (error) {
        showToast(error.message || "Не удалось применить фильтры");
      }
    });

    document.getElementById("resetFilterBtn").addEventListener("click", async () => {
      taskFilter = { ...DEFAULT_TASK_FILTER };

      try {
        await loadAllData();
        closeFilterModal();
        showToast("Фильтры сброшены");
      } catch (error) {
        showToast(error.message || "Не удалось сбросить фильтры");
      }
    });

    document.getElementById("passwordForm").addEventListener("submit", async (event) => {
      event.preventDefault();

      const oldPass = document.getElementById("oldPassword").value;
      const newPass = document.getElementById("newPassword").value;

      if (newPass.length < 6) {
        showToast("Новый пароль слишком короткий");
        return;
      }

      try {
        await apiRequest("/users/me/password", {
          method: "POST",
          body: {
            old_password: oldPass,
            new_password: newPass
          }
        });

        event.target.reset();
        showToast("Пароль обновлён");
      } catch (error) {
        showToast(error.message || "Не удалось сменить пароль");
      }
    });

    document.getElementById("inviteBtn").addEventListener("click", () => {
      showToast("Функция приглашений будет подключена далее");
    });
  }

  setupEvents();
  bootstrapSession();
})();
