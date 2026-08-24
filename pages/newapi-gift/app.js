const bridge = window.AstrBotPluginPage;
const BRIDGE_READY_TIMEOUT_MS = 5000;
const REQUEST_TIMEOUT_MS = 30000;

const DATASETS = {
  redemptions: {
    title: "发放明细",
    kicker: "REDEMPTION LEDGER",
    description: "永久查看每一次额度尝试，包括成功、发放中、待核对、人工锁定与明确拒绝。",
    filters: ["status", "site_key", "group_id", "qq_id", "newapi_user_id", "date"],
    columns: [
      ["id", "记录", "mono"],
      ["lock_token", "永久锁", "fingerprint"],
      ["status", "状态", "status"],
      ["newapi_user_id", "New API ID", "mono"],
      ["qq_id", "QQ", "mono"],
      ["group_id", "群号", "mono"],
      ["amount_display", "金额", "amount"],
      ["amount_quota", "Quota", "number"],
      ["submitted_at", "提交时间", "date"],
      ["resolved_at", "完成时间", "date"],
      ["last_error", "最后错误", "text"],
      ["audit_match_request_id", "审计请求 ID", "mono"],
    ],
  },
  permanent_locks: {
    title: "永久锁账本",
    kicker: "INDEPENDENT SAFETY LEDGER",
    description: "独立于业务主库查看每一个永久领取锁；恢复旧主库后仍以此账本阻止同 QQ 或同站点 ID 二次领取。",
    filters: [
      "lock_token",
      "base_url",
      "site_key",
      "platform_id",
      "group_id",
      "qq_id",
      "newapi_user_id",
      "amount_display",
      "amount_quota",
      "date",
    ],
    columns: [
      ["lock_token", "永久锁", "fingerprint"],
      ["newapi_user_id", "New API ID", "mono"],
      ["qq_id", "QQ", "mono"],
      ["amount_display", "金额", "amount"],
      ["amount_quota", "Quota", "number"],
      ["base_url", "站点", "text"],
      ["group_id", "群号", "mono"],
      ["submitted_at", "额度提交时间", "date"],
      ["first_recorded_at", "账本记录时间", "date"],
    ],
  },
  joins: {
    title: "新人资格",
    kicker: "JOIN REGISTRY",
    description: "查看机器人实际观察到的入群记录、欢迎发送、领取期限与最终绑定状态。",
    filters: ["state", "welcome", "group_id", "qq_id", "date"],
    columns: [
      ["eligibility_state", "资格", "status"],
      ["qq_id", "QQ", "mono"],
      ["group_id", "群号", "mono"],
      ["platform_id", "平台实例", "mono"],
      ["joined_at", "入群时间", "date"],
      ["eligible_until", "领取截止", "date"],
      ["welcome_sent_at", "欢迎发送", "date"],
      ["claim_status", "领取状态", "status"],
      ["claimed_newapi_user_id", "New API ID", "mono"],
    ],
  },
  official_groups: {
    title: "官方机器人群发现",
    kicker: "QQ OFFICIAL GROUP DISCOVERY",
    description: "通过官方机器人真实群事件发现群 OpenID；选中的群只从激活时间之后计算新人资格。",
    filters: ["platform_id", "group_id", "date"],
    columns: [
      ["group_id", "群 OpenID", "mono"],
      ["group_name", "群名称", "text"],
      ["platform_id", "平台实例", "mono"],
      ["active", "当前激活", "boolean-status"],
      ["activated_at", "激活时间", "date"],
      ["first_seen_at", "首次发现", "date"],
      ["last_seen_at", "最近事件", "date"],
      ["last_event_kind", "最近事件类型", "text"],
      ["last_member_openid", "最近成员 OpenID", "mono"],
    ],
  },
  group_baselines: {
    title: "群基线状态",
    kicker: "GROUP BASELINE CONTROL",
    description: "兼容查看旧版本群基线记录；当前官方机器人版本不再调用群成员列表接口。",
    filters: ["platform_id", "group_id", "date"],
    columns: [
      ["active_configuration", "当前配置", "boolean-status"],
      ["group_id", "群号", "mono"],
      ["platform_id", "平台实例", "mono"],
      ["initialized_at", "完成时间", "date"],
      ["snapshot_member_count", "快照人数", "number"],
      ["permanent_member_rows", "永久禁领", "number"],
      ["cross_group_duplicate_members", "跨群重复", "number"],
    ],
  },
  group_members: {
    title: "初始群成员",
    kicker: "PERMANENT QQ DENYLIST",
    description: "兼容查看旧版本群成员基线；当前版本只从 GROUP_MEMBER_ADD 事件建立新人资格。",
    filters: ["platform_id", "group_id", "qq_id", "date"],
    columns: [
      ["eligibility_state", "资格", "status"],
      ["qq_id", "QQ", "mono"],
      ["group_id", "快照群", "mono"],
      ["platform_id", "平台实例", "mono"],
      ["captured_at", "采集时间", "date"],
      ["group_occurrences", "出现群数", "number"],
      ["join_record_count", "新人记录", "number"],
      ["latest_claim_status", "最近发放", "status"],
      ["block_scope", "禁领范围", "status"],
    ],
  },
  baseline: {
    title: "New API 基线",
    kicker: "HISTORICAL BASELINE",
    description: "首次初始化或管理员重建基线时锁定的全部历史 New API ID。",
    filters: ["site_key", "newapi_user_id", "date"],
    columns: [
      ["newapi_user_id", "历史 New API ID", "mono"],
      ["base_url", "站点", "text"],
      ["captured_at", "采集时间", "date"],
      ["site_key", "站点指纹", "fingerprint"],
    ],
  },
  challenges: {
    title: "历史验证记录",
    kicker: "LEGACY VERIFICATION ARCHIVE",
    description: "仅展示升级前遗留的显示名验证记录；当前版本不再创建验证码，验证码内容仍不会返回页面。",
    filters: ["state", "site_key", "group_id", "qq_id", "newapi_user_id", "date"],
    columns: [
      ["challenge_state", "状态", "status"],
      ["newapi_user_id", "New API ID", "mono"],
      ["qq_id", "QQ", "mono"],
      ["group_id", "群号", "mono"],
      ["created_at", "创建时间", "date"],
      ["expires_at", "过期时间", "date"],
      ["platform_id", "平台实例", "mono"],
      ["base_url", "站点", "text"],
    ],
  },
  audit: {
    title: "审计事件",
    kicker: "APPEND-ONLY AUDIT",
    description: "查看基线、入群、验证、额度提交、结果判定与人工核对的追加式审计。",
    filters: ["kind", "site_key", "qq_id", "newapi_user_id", "date"],
    columns: [
      ["id", "审计 ID", "mono"],
      ["created_at", "发生时间", "date"],
      ["kind", "事件类型", "event"],
      ["newapi_user_id", "New API ID", "mono"],
      ["qq_id", "QQ", "mono"],
      ["redemption_id", "领取记录", "mono"],
      ["details_text", "安全详情", "text"],
    ],
  },
  backups: {
    title: "备份记录",
    kicker: "BACKUP & RESTORE LOG",
    description: "查看每次本地快照、外部副本、校验值、文件实存状态与失败说明。",
    filters: ["kind", "success", "date"],
    columns: [
      ["id", "备份 ID", "mono"],
      ["success", "结果", "boolean-status"],
      ["kind", "类型", "event"],
      ["created_at", "创建时间", "date"],
      ["local_path", "本地路径", "path"],
      ["local_exists", "本地文件", "boolean"],
      ["external_path", "外部路径", "path"],
      ["external_exists", "外部文件", "boolean"],
      ["checksum_file_exists", "校验文件", "boolean"],
      ["message", "说明", "text"],
    ],
  },
  sites: {
    title: "站点档案",
    kicker: "SITE ARCHIVE",
    description: "查看当前与历史站点的指纹、初始化基线和累计发放数据。",
    filters: ["site_key"],
    columns: [
      ["active", "当前", "boolean-status"],
      ["base_url", "站点", "text"],
      ["initialized_at", "初始化时间", "date"],
      ["baseline_count", "基线人数", "number"],
      ["redemptions", "领取记录", "number"],
      ["granted", "成功", "number"],
      ["submitting", "发放中", "number"],
      ["uncertain", "待核对", "number"],
      ["rejected", "明确拒绝", "number"],
      ["manual_not_received_locked", "人工永久锁", "number"],
      ["amount_display", "累计金额", "amount"],
      ["site_key", "站点指纹", "fingerprint"],
    ],
  },
  baseline_exemptions: {
    title: "基线解锁记录",
    kicker: "ADMIN OVERRIDE AUDIT",
    description: "查看所有从群成员或 New API 历史基线中解除的记录，以及指定 QQ、操作人和原因。",
    filters: ["kind", "site_key", "group_id", "qq_id", "newapi_user_id", "date"],
    columns: [
      ["id", "记录", "mono"],
      ["kind", "类型", "status"],
      ["qq_id", "指定 QQ", "mono"],
      ["newapi_user_id", "New API ID", "mono"],
      ["group_id", "群号", "mono"],
      ["created_at", "解锁时间", "date"],
      ["operator", "操作人", "text"],
      ["reason", "解锁原因", "text"],
    ],
  },
};

const FIELD_LABELS = {
  id: "记录 ID",
  lock_token: "永久领取锁标识",
  first_recorded_at: "永久锁账本首次记录时间",
  active: "是否当前站点",
  base_url: "站点地址",
  site_key: "站点指纹",
  initialized_at: "初始化时间",
  baseline_count: "基线人数",
  active_configuration: "是否属于当前群配置",
  snapshot_member_count: "最近完整快照人数",
  permanent_member_rows: "永久禁领成员记录数",
  cross_group_duplicate_members: "跨群重复成员数",
  first_captured_at: "首次采集时间",
  group_occurrences: "出现群数",
  join_record_count: "历史新人资格记录数",
  latest_claim_status: "最近发放状态",
  block_scope: "禁领范围",
  newapi_user_id: "New API ID",
  platform_id: "平台实例",
  group_id: "QQ群号",
  qq_id: "QQ",
  amount_display: "发放金额",
  amount_quota: "发放 Quota",
  status: "发放状态",
  submitted_at: "提交时间",
  resolved_at: "完成时间",
  last_error: "最后错误",
  audit_match_id: "New API 审计匹配 ID",
  audit_match_request_id: "New API 审计请求 ID",
  bot_self_id: "机器人 QQ",
  joined_at: "入群时间",
  eligible_until: "领取截止时间",
  welcome_sent_at: "欢迎发送时间",
  eligibility_state: "领取资格状态",
  claim_status: "领取状态",
  claimed_newapi_user_id: "已绑定 New API ID",
  captured_at: "基线采集时间",
  created_at: "创建 / 发生时间",
  expires_at: "验证过期时间",
  challenge_state: "历史验证状态",
  kind: "事件 / 备份类型",
  redemption_id: "领取记录 ID",
  details: "结构化安全详情",
  details_text: "安全详情",
  local_path: "本地备份路径",
  external_path: "外部备份路径",
  checksum: "SHA-256 校验值",
  success: "执行结果",
  message: "结果说明",
  local_exists: "本地文件存在",
  external_exists: "外部文件存在",
  checksum_file_exists: "校验文件存在",
  operator: "操作人",
  reason: "解锁原因",
  redemptions: "领取记录数",
  granted: "成功发放数",
  submitting: "发放中数量",
  uncertain: "待核对数量",
  permanent_locks: "永久领取锁数量",
};

const STATUS_LABELS = {
  granted: "成功",
  submitting: "发放中",
  uncertain: "待核对",
  manual_not_received_locked: "人工未到账·永久锁定",
  rejected: "明确拒绝",
  permanent_blocked: "初始成员·永久禁领",
  plugin_global: "插件全局",
  active: "有效",
  expired: "已过期",
  sent: "已发送",
  pending: "未发送",
  success: "成功",
  failed: "失败",
  ready: "已就绪",
  locked: "已锁定",
  group_activation_pending: "群激活未完成",
  configuration_error: "配置错误",
  database_unavailable: "数据库不可用",
};

const state = {
  context: null,
  overview: null,
  currentView: "overview",
  dataset: "redemptions",
  page: 1,
  pageSize: 25,
  pages: 1,
  filters: {},
  rows: [],
  loading: 0,
};

const elements = {
  serviceBadge: document.getElementById("serviceBadge"),
  serviceBadgeText: document.getElementById("serviceBadgeText"),
  lastUpdated: document.getElementById("lastUpdated"),
  refreshButton: document.getElementById("refreshButton"),
  overviewView: document.getElementById("overviewView"),
  healthView: document.getElementById("healthView"),
  tableView: document.getElementById("tableView"),
  heroTitle: document.getElementById("heroTitle"),
  heroDescription: document.getElementById("heroDescription"),
  heroOrbitValue: document.getElementById("heroOrbitValue"),
  statusTotal: document.getElementById("statusTotal"),
  statusRing: document.getElementById("statusRing"),
  statusRingValue: document.getElementById("statusRingValue"),
  legendGranted: document.getElementById("legendGranted"),
  legendSubmitting: document.getElementById("legendSubmitting"),
  legendUncertain: document.getElementById("legendUncertain"),
  metricGrid: document.getElementById("metricGrid"),
  trendChart: document.getElementById("trendChart"),
  groupDistribution: document.getElementById("groupDistribution"),
  recentRedemptions: document.getElementById("recentRedemptions"),
  recentAudit: document.getElementById("recentAudit"),
  healthSummary: document.getElementById("healthSummary"),
  configurationDetails: document.getElementById("configurationDetails"),
  databaseDetails: document.getElementById("databaseDetails"),
  groupSecurityDetails: document.getElementById("groupSecurityDetails"),
  backupDetails: document.getElementById("backupDetails"),
  backupInventory: document.getElementById("backupInventory"),
  siteHistory: document.getElementById("siteHistory"),
  datasetKicker: document.getElementById("datasetKicker"),
  datasetTitle: document.getElementById("datasetTitle"),
  datasetDescription: document.getElementById("datasetDescription"),
  exportButton: document.getElementById("exportButton"),
  filterForm: document.getElementById("filterForm"),
  resetFilters: document.getElementById("resetFilters"),
  pageSizeSelect: document.getElementById("pageSizeSelect"),
  tableTotal: document.getElementById("tableTotal"),
  activeFilterCount: document.getElementById("activeFilterCount"),
  dataTableHead: document.getElementById("dataTableHead"),
  dataTableBody: document.getElementById("dataTableBody"),
  previousPage: document.getElementById("previousPage"),
  nextPage: document.getElementById("nextPage"),
  pageIndicator: document.getElementById("pageIndicator"),
  loadingOverlay: document.getElementById("loadingOverlay"),
  toastContainer: document.getElementById("toastContainer"),
  rowDialog: document.getElementById("rowDialog"),
  rowDialogTitle: document.getElementById("rowDialogTitle"),
  rowDialogContent: document.getElementById("rowDialogContent"),
  closeRowDialog: document.getElementById("closeRowDialog"),
  unlockPanel: document.getElementById("unlockPanel"),
  unlockForm: document.getElementById("unlockForm"),
  unlockKind: document.getElementById("unlockKind"),
  unlockPlatform: document.getElementById("unlockPlatform"),
  unlockGroup: document.getElementById("unlockGroup"),
  unlockNewApiField: document.getElementById("unlockNewApiField"),
  unlockNewApiId: document.getElementById("unlockNewApiId"),
  unlockSubmit: document.getElementById("unlockSubmit"),
};

function normalizeThemeHint(value) {
  if (typeof value === "boolean") return value ? "dark" : "light";
  const raw = String(value ?? "").trim().toLowerCase();
  if (!raw) return "";
  if (raw.includes("dark") || raw.includes("night")) return "dark";
  if (raw.includes("light") || raw.includes("day")) return "light";
  return "";
}

function themeFromObject(value, depth = 0) {
  const direct = normalizeThemeHint(value);
  if (direct || !value || typeof value !== "object" || depth > 2) return direct;
  for (const key of ["uiTheme", "theme", "themeMode", "colorMode", "appearance", "mode"]) {
    const found = normalizeThemeHint(value[key]);
    if (found) return found;
  }
  for (const key of ["dark", "isDark"]) {
    if (typeof value[key] === "boolean") return value[key] ? "dark" : "light";
  }
  for (const key of ["context", "settings", "config", "ui", "page", "dashboard"]) {
    const found = themeFromObject(value[key], depth + 1);
    if (found) return found;
  }
  return "";
}

function applyTheme(hint) {
  const theme =
    themeFromObject(hint) ||
    themeFromObject(state.context) ||
    themeFromObject(bridge?.getContext?.()) ||
    "light";
  document.documentElement.dataset.theme = theme;
  document.documentElement.style.colorScheme = theme;
}

function bindThemeSync() {
  applyTheme();
  try {
    const onContext = bridge?.onContext || bridge?.onContextChange;
    onContext?.((nextContext) => {
      state.context = { ...(state.context || {}), ...(nextContext || {}) };
      applyTheme(nextContext);
    });
  } catch {
    // Older bridge implementations may not expose a context listener.
  }
  window.addEventListener("message", (event) => {
    const message = event?.data;
    if (!message || typeof message !== "object") return;
    const context =
      message.channel === "astrbot-plugin-page" && message.kind === "context"
        ? message.context
        : null;
    if (!context) return;
    state.context = { ...(state.context || {}), ...context };
    applyTheme(context);
  });
}

function withTimeout(promise, timeoutMs, message) {
  let timeoutId;
  const timeout = new Promise((_, reject) => {
    timeoutId = window.setTimeout(() => reject(new Error(message)), timeoutMs);
  });
  return Promise.race([promise, timeout]).finally(() => {
    window.clearTimeout(timeoutId);
  });
}

function normalizeBridgeResult(result) {
  if (result && typeof result === "object") {
    if (result.status === "error") {
      throw new Error(result.message || "AstrBot Page 请求失败。");
    }
    if (Object.prototype.hasOwnProperty.call(result, "ok")) {
      if (!result.ok) {
        throw new Error(result.error?.message || result.message || "页面请求失败。");
      }
      return result.data || {};
    }
  }
  return result || {};
}

async function apiGet(endpoint, params = {}) {
  if (!bridge || typeof bridge.apiGet !== "function") {
    throw new Error("AstrBot Page 桥接不可用，请从 AstrBot WebUI 打开本页面。");
  }
  const result = await withTimeout(
    bridge.apiGet(endpoint, params),
    REQUEST_TIMEOUT_MS,
    "读取插件数据超时，请检查 AstrBot 与数据库状态。",
  );
  return normalizeBridgeResult(result);
}

async function apiPost(endpoint, payload = {}) {
  if (!bridge || typeof bridge.apiPost !== "function") {
    throw new Error("AstrBot Page 写入桥接不可用，请刷新 AstrBot WebUI。 ");
  }
  const result = await withTimeout(
    bridge.apiPost(endpoint, payload),
    REQUEST_TIMEOUT_MS,
    "管理操作超时，请检查 AstrBot 与数据库状态。",
  );
  return normalizeBridgeResult(result);
}

function setLoading(active) {
  state.loading = Math.max(0, state.loading + (active ? 1 : -1));
  elements.loadingOverlay.hidden = state.loading === 0;
  elements.refreshButton.disabled = state.loading > 0;
}

function showToast(message, tone = "info") {
  if (!message) return;
  const toast = document.createElement("div");
  toast.className = `toast ${tone}`;
  toast.textContent = message;
  elements.toastContainer.appendChild(toast);
  window.setTimeout(() => toast.remove(), 4200);
}

function formatNumber(value) {
  const number = Number(value || 0);
  return Number.isFinite(number) ? number.toLocaleString("zh-CN") : "0";
}

function formatAmount(value) {
  const number = Number(value || 0);
  return Number.isFinite(number)
    ? `$${number.toLocaleString("zh-CN", { maximumFractionDigits: 6 })}`
    : "$0";
}

function formatTimestamp(value) {
  if (value === null || value === undefined || value === "") return "—";
  const timestamp = Number(value);
  if (!Number.isFinite(timestamp) || timestamp <= 0) return "—";
  return new Date(timestamp * 1000).toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

function formatShortTime(value) {
  const timestamp = Number(value);
  if (!Number.isFinite(timestamp) || timestamp <= 0) return "—";
  return new Date(timestamp * 1000).toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function formatBytes(value) {
  let bytes = Number(value || 0);
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let index = 0;
  while (bytes >= 1024 && index < units.length - 1) {
    bytes /= 1024;
    index += 1;
  }
  return `${bytes.toLocaleString("zh-CN", { maximumFractionDigits: 2 })} ${units[index]}`;
}

function formatBoolean(value, yes = "是", no = "否") {
  return value ? yes : no;
}

function statusLabel(value) {
  const key = String(value ?? "");
  return STATUS_LABELS[key] || key || "—";
}

function statusClass(value) {
  const normalized = String(value ?? "").toLowerCase();
  if (["granted", "active", "sent", "success", "true", "1", "ready"].includes(normalized)) {
    return normalized === "true" || normalized === "1" ? "success" : normalized;
  }
  if (
    [
      "uncertain",
      "manual_not_received_locked",
      "permanent_blocked",
      "expired",
      "failed",
      "false",
      "0",
    ].includes(normalized)
  ) {
    return normalized === "false" || normalized === "0" ? "failed" : normalized;
  }
  if (normalized === "rejected") return "rejected";
  return normalized || "neutral";
}

function createStatusPill(value, explicitLabel = "") {
  const pill = document.createElement("span");
  pill.className = `status-pill ${statusClass(value)}`;
  pill.textContent = explicitLabel || statusLabel(value);
  return pill;
}

function clearElement(element) {
  while (element.firstChild) element.firstChild.remove();
}

function renderServiceStatus() {
  const service = state.overview?.service || {};
  elements.serviceBadge.className = "service-badge";
  if (service.ready) {
    elements.serviceBadge.classList.add("is-ready");
    elements.serviceBadgeText.textContent = "服务已就绪";
  } else {
    elements.serviceBadge.classList.add("is-error");
    elements.serviceBadgeText.textContent = statusLabel(service.state) || "服务不可用";
  }
}

function renderOverview() {
  const overview = state.overview;
  if (!overview) return;
  const counts = overview.counts || {};
  const remote = overview.remote || {};
  const service = overview.service || {};
  const activeSite = overview.active_site || {};

  renderServiceStatus();
  prefillUnlockDefaults(overview);
  elements.heroOrbitValue.textContent = formatNumber(counts.granted);
  if (service.ready) {
    elements.heroTitle.textContent = "新人礼系统已就绪，数据链路正常";
    elements.heroDescription.textContent =
      `${activeSite.base_url || "当前站点"} 已完成历史基线，` +
      `当前 New API 用户 ${formatNumber(remote.user_total)} 人，` +
      `累计成功发放 ${formatAmount(counts.granted_amount_display)}。`;
  } else {
    elements.heroTitle.textContent = "新人礼系统当前处于锁定或异常状态";
    elements.heroDescription.textContent =
      service.lock_reason || remote.error || "请检查配置、站点连接与数据库状态。";
  }

  renderStatusDistribution(counts);
  renderMetrics(overview);
  renderTrend(overview.trend || []);
  renderGroups(overview.groups || []);
  renderRecentRedemptions(overview.recent_redemptions || []);
  renderRecentAudit(overview.recent_audit || []);
}

function renderStatusDistribution(counts) {
  const granted = Number(counts.granted || 0);
  const submitting = Number(counts.submitting || 0);
  const uncertain = Number(counts.uncertain || 0);
  const total = granted + submitting + uncertain;
  const grantedRatio = total ? granted / total : 0;
  const submittingRatio = total ? submitting / total : 0;
  const grantedAngle = grantedRatio * 360;
  const submittingAngle = (grantedRatio + submittingRatio) * 360;
  elements.statusRing.style.setProperty("--granted-angle", `${grantedAngle}deg`);
  elements.statusRing.style.setProperty("--submitting-angle", `${submittingAngle}deg`);
  elements.statusRingValue.textContent = `${Math.round(grantedRatio * 100)}%`;
  elements.statusTotal.textContent = `${formatNumber(total)} RECORDS`;
  elements.legendGranted.textContent = formatNumber(granted);
  elements.legendSubmitting.textContent = formatNumber(submitting);
  elements.legendUncertain.textContent = formatNumber(uncertain);
}

function renderMetrics(overview) {
  const counts = overview.counts || {};
  const remote = overview.remote || {};
  const groupSecurity = overview.group_security || {};
  const completedAttempts = Number(counts.completed_attempts || 0);
  const successRate = completedAttempts
    ? `${((Number(counts.granted || 0) / completedAttempts) * 100).toFixed(1)}%`
    : "—";
  const metrics = [
    {
      label: "New API 当前用户",
      value: remote.user_total === null ? "不可用" : formatNumber(remote.user_total),
      note: remote.error || (remote.cached ? "60 秒缓存" : "远端实时读取"),
      color: "var(--blue)",
    },
    {
      label: "历史基线 ID",
      value: formatNumber(counts.baseline),
      note: `${formatNumber(counts.baseline_all_sites)} 条跨站点永久留存`,
      color: "var(--amber)",
    },
    {
      label: "基线后新增估算",
      value:
        counts.new_users_since_baseline_estimate === null
          ? "—"
          : formatNumber(counts.new_users_since_baseline_estimate),
      note: "当前总数减历史基线",
      color: "var(--signal)",
    },
    {
      label: "已记录入群",
      value: formatNumber(counts.joins),
      note: `${formatNumber(counts.eligible_joins)} 人仍在领取期`,
      color: "var(--cyan)",
    },
    {
      label: "已发现官方群",
      value: formatNumber(groupSecurity.activation_total),
      note: `${formatNumber(groupSecurity.configured_groups)} 个群在激活后记录事件`,
      color: "var(--cyan)",
    },
    {
      label: "基线解锁",
      value: formatNumber(counts.baseline_exemptions),
      note: `${formatNumber(counts.group_member_exemptions)} 个 QQ · ${formatNumber(counts.newapi_user_exemptions)} 个 New API ID`,
      color: "var(--amber)",
    },
    {
      label: "群激活完成",
      value: `${formatNumber(groupSecurity.initialized_groups)} / ${formatNumber(groupSecurity.configured_groups)}`,
      note: groupSecurity.ready
        ? "全部白名单群已激活"
        : `缺失：${(groupSecurity.missing_groups || []).join("、") || "等待平台"}`,
      color: groupSecurity.ready ? "var(--signal)" : "var(--danger)",
    },
    {
      label: "成功发放",
      value: formatNumber(counts.granted),
      note: `${formatNumber(counts.granted_qq)} 个成功唯一 QQ`,
      color: "var(--cyan)",
    },
    {
      label: "全部发放尝试",
      value: formatNumber(counts.redemptions),
      note: `${formatNumber(counts.redemption_qq)} 个尝试 QQ · 成功率 ${successRate}`,
      color: "var(--blue)",
    },
    {
      label: "累计发放金额",
      value: formatAmount(counts.granted_amount_display),
      note: `${formatNumber(counts.granted_quota)} quota`,
      color: "var(--signal)",
    },
    {
      label: "发放中",
      value: formatNumber(counts.submitting),
      note: "已预占，禁止重复提交",
      color: "var(--amber)",
    },
    {
      label: "待核对",
      value: formatNumber(counts.uncertain),
      note: "不确定结果，停止自动重试",
      color: "var(--danger)",
    },
    {
      label: "永久领取锁",
      value: formatNumber(counts.permanent_locks),
      note: `${formatNumber(counts.locked_qq)} 个锁定 QQ · ${formatNumber(counts.manual_not_received)} 条人工未到账`,
      color: "var(--danger)",
    },
    {
      label: "历史验证记录",
      value: formatNumber(counts.challenges),
      note: `${formatNumber(counts.active_challenges)} 条尚未过期，仅供升级审计`,
      color: "var(--blue)",
    },
    {
      label: "欢迎已发送",
      value: formatNumber(counts.welcomed),
      note: `${formatNumber(counts.expired_joins)} 条领取期已过`,
      color: "var(--cyan)",
    },
    {
      label: "审计事件",
      value: formatNumber(counts.audit_events),
      note: `${formatNumber(counts.rejected)} 次明确拒绝，均保留明细`,
      color: "var(--blue)",
    },
    {
      label: "备份成功 / 失败",
      value: `${formatNumber(counts.backup_success)} / ${formatNumber(counts.backup_failed)}`,
      note: `${formatNumber(counts.backup_runs)} 次备份记录`,
      color: counts.backup_failed ? "var(--danger)" : "var(--signal)",
    },
  ];

  clearElement(elements.metricGrid);
  metrics.forEach((metric, index) => {
    const card = document.createElement("article");
    card.className = "metric-card";
    card.style.setProperty("--metric-color", metric.color);
    card.style.animationDelay = `${index * 28}ms`;

    const label = document.createElement("span");
    label.className = "metric-label";
    label.textContent = metric.label;
    const value = document.createElement("strong");
    value.textContent = metric.value;
    value.title = metric.value;
    const note = document.createElement("small");
    note.textContent = metric.note;
    note.title = metric.note;
    card.append(label, value, note);
    elements.metricGrid.appendChild(card);
  });
}

function createSvgElement(name, attributes = {}) {
  const element = document.createElementNS("http://www.w3.org/2000/svg", name);
  Object.entries(attributes).forEach(([key, value]) => {
    element.setAttribute(key, String(value));
  });
  return element;
}

function renderTrend(trend) {
  clearElement(elements.trendChart);
  if (!trend.length) {
    elements.trendChart.appendChild(emptyState("暂无趋势数据", true));
    return;
  }

  const width = 900;
  const height = 280;
  const margin = { top: 18, right: 22, bottom: 40, left: 44 };
  const plotWidth = width - margin.left - margin.right;
  const plotHeight = height - margin.top - margin.bottom;
  const maxValue = Math.max(
    1,
    ...trend.map((item) => Number(item.joins || 0)),
    ...trend.map((item) => Number(item.granted || 0)),
  );
  const step = plotWidth / Math.max(trend.length, 1);
  const barWidth = Math.max(5, Math.min(17, step * 0.58));
  const svg = createSvgElement("svg", {
    viewBox: `0 0 ${width} ${height}`,
    role: "img",
    "aria-label": "近 30 天入群与成功发放趋势图",
  });

  for (let index = 0; index <= 4; index += 1) {
    const y = margin.top + (plotHeight * index) / 4;
    svg.appendChild(
      createSvgElement("line", {
        x1: margin.left,
        y1: y,
        x2: width - margin.right,
        y2: y,
        class: "chart-grid-line",
      }),
    );
    const label = createSvgElement("text", {
      x: margin.left - 8,
      y: y + 3,
      "text-anchor": "end",
      class: "chart-axis-label",
    });
    label.textContent = String(Math.round(maxValue * (1 - index / 4)));
    svg.appendChild(label);
  }

  const points = [];
  trend.forEach((item, index) => {
    const centerX = margin.left + step * index + step / 2;
    const joinsHeight = (Number(item.joins || 0) / maxValue) * plotHeight;
    const grantedY =
      margin.top + plotHeight - (Number(item.granted || 0) / maxValue) * plotHeight;
    const bar = createSvgElement("rect", {
      x: centerX - barWidth / 2,
      y: margin.top + plotHeight - joinsHeight,
      width: barWidth,
      height: Math.max(joinsHeight, 1),
      rx: 3,
      class: "chart-bar",
    });
    const title = createSvgElement("title");
    title.textContent =
      `${item.day} · 入群 ${item.joins} · 成功 ${item.granted} · ` +
      `发放 ${formatAmount(item.amount_display)}`;
    bar.appendChild(title);
    svg.appendChild(bar);
    points.push(`${centerX},${grantedY}`);

    if (index === 0 || index === trend.length - 1 || index % 5 === 0) {
      const label = createSvgElement("text", {
        x: centerX,
        y: height - 14,
        "text-anchor": "middle",
        class: "chart-axis-label",
      });
      label.textContent = String(item.day || "").slice(5);
      svg.appendChild(label);
    }
  });

  svg.appendChild(
    createSvgElement("polyline", {
      points: points.join(" "),
      class: "chart-line",
    }),
  );
  trend.forEach((item, index) => {
    const centerX = margin.left + step * index + step / 2;
    const y =
      margin.top + plotHeight - (Number(item.granted || 0) / maxValue) * plotHeight;
    const point = createSvgElement("circle", {
      cx: centerX,
      cy: y,
      r: 3,
      class: "chart-point",
    });
    const title = createSvgElement("title");
    title.textContent = `${item.day} · 成功 ${item.granted}`;
    point.appendChild(title);
    svg.appendChild(point);
  });
  elements.trendChart.appendChild(svg);
}

function renderGroups(groups) {
  clearElement(elements.groupDistribution);
  if (!groups.length) {
    elements.groupDistribution.appendChild(emptyState("暂无群数据", true));
    return;
  }
  const maxJoins = Math.max(1, ...groups.map((item) => Number(item.joins || 0)));
  groups.forEach((item) => {
    const row = document.createElement("div");
    row.className = "group-row";

    const head = document.createElement("div");
    head.className = "group-row-head";
    const group = document.createElement("strong");
    group.textContent = `群 ${item.group_id}`;
    const amount = document.createElement("span");
    amount.textContent = `${formatAmount(item.amount_display)} 已发放`;
    head.append(group, amount);

    const bar = document.createElement("div");
    bar.className = "group-bar";
    const fill = document.createElement("span");
    fill.style.width = `${Math.max(2, (Number(item.joins || 0) / maxJoins) * 100)}%`;
    bar.appendChild(fill);

    const foot = document.createElement("div");
    foot.className = "group-row-foot";
    foot.textContent =
      `入群 ${formatNumber(item.joins)} · 仍有效 ${formatNumber(item.eligible)} · ` +
      `成功 ${formatNumber(item.granted)} · 待核对 ${formatNumber(item.uncertain)}`;
    row.append(head, bar, foot);
    elements.groupDistribution.appendChild(row);
  });
}

function renderRecentRedemptions(rows) {
  clearElement(elements.recentRedemptions);
  if (!rows.length) {
    elements.recentRedemptions.appendChild(emptyState("暂无发放记录", true));
    return;
  }
  rows.forEach((row) => {
    const item = document.createElement("div");
    item.className = "activity-item";
    const marker = document.createElement("span");
    marker.className = `activity-marker ${statusClass(row.status)}`;
    const copy = document.createElement("div");
    copy.className = "activity-copy";
    const title = document.createElement("strong");
    title.textContent =
      `#${row.id} · New API ${row.newapi_user_id} · ${statusLabel(row.status)}`;
    const detail = document.createElement("span");
    detail.textContent =
      `QQ ${row.qq_id} / 群 ${row.group_id} / ${formatAmount(row.amount_display)}`;
    copy.append(title, detail);
    const time = document.createElement("span");
    time.className = "activity-time";
    time.textContent = formatShortTime(row.submitted_at);
    item.append(marker, copy, time);
    elements.recentRedemptions.appendChild(item);
  });
}

function renderRecentAudit(rows) {
  clearElement(elements.recentAudit);
  if (!rows.length) {
    elements.recentAudit.appendChild(emptyState("暂无审计事件", true));
    return;
  }
  rows.forEach((row) => {
    const item = document.createElement("div");
    item.className = "activity-item";
    const marker = document.createElement("span");
    marker.className = "activity-marker";
    const copy = document.createElement("div");
    copy.className = "activity-copy";
    const title = document.createElement("strong");
    title.textContent = row.kind || "未知事件";
    const detail = document.createElement("span");
    detail.textContent =
      [
        row.redemption_id ? `记录 #${row.redemption_id}` : "",
        row.newapi_user_id ? `New API ${row.newapi_user_id}` : "",
        row.qq_id ? `QQ ${row.qq_id}` : "",
      ]
        .filter(Boolean)
        .join(" · ") || "系统事件";
    copy.append(title, detail);
    const time = document.createElement("span");
    time.className = "activity-time";
    time.textContent = formatShortTime(row.created_at);
    item.append(marker, copy, time);
    elements.recentAudit.appendChild(item);
  });
}

function emptyState(text, compact = false) {
  const element = document.createElement("div");
  element.className = `empty-state${compact ? " compact" : ""}`;
  element.textContent = text;
  return element;
}

function renderHealth() {
  const overview = state.overview;
  if (!overview) return;
  const service = overview.service || {};
  const database = overview.database || {};
  const backups = overview.backups || {};
  const remote = overview.remote || {};
  const configuration = overview.configuration || {};
  const groupSecurity = overview.group_security || {};
  const invariants = database.security_invariants || {};
  const latest = backups.latest || {};
  const permanentLedger = database.permanent_lock_ledger || {};
  const backupInventory = Array.isArray(backups.inventory) ? backups.inventory : [];

  const cards = [
    {
      icon: "API",
      title: "New API 连接",
      state: service.connection_ok ? "正常" : "异常",
      tone: service.connection_ok ? "" : "error",
      detail: remote.error || `${formatNumber(remote.user_total)} 名当前用户`,
    },
    {
      icon: "DB",
      title: "SQLite 完整性",
      state: database.quick_check === "ok" ? "通过" : "异常",
      tone: database.quick_check === "ok" ? "" : "error",
      detail: `${String(database.journal_mode || "unknown").toUpperCase()} · ${formatBytes(database.size_bytes)}`,
    },
    {
      icon: "GM",
      title: "群成员基线",
      state: groupSecurity.ready ? "已激活" : "等待群激活",
      tone: groupSecurity.ready ? "" : "error",
      detail: `${formatNumber(groupSecurity.initialized_groups)} / ${formatNumber(groupSecurity.configured_groups)} 个群 · 仅记录激活后的入群事件`,
    },
    {
      icon: "LK",
      title: "唯一约束与不变量",
      state: database.constraints_ok ? "通过" : "异常",
      tone: database.constraints_ok ? "" : "error",
      detail: database.constraints_ok
        ? "QQ 全局锁与站点内 New API ID 锁正常"
        : "发现重复、缺失锁或历史安全重叠",
    },
    {
      icon: "BK",
      title: "本地备份",
      state: backups.local?.state === "healthy" ? "可写" : "待检查",
      tone: backups.local?.state === "healthy" ? "" : "warning",
      detail: backups.local?.path || "备份目录尚未建立",
    },
    {
      icon: "EX",
      title: "外部备份",
      state:
        backups.external?.state === "healthy"
          ? "可写"
          : backups.external?.configured
            ? "异常"
            : "未配置",
      tone:
        backups.external?.state === "healthy"
          ? ""
          : backups.external?.configured
            ? "error"
            : "warning",
      detail: backups.external?.path || "建议配置另一磁盘或挂载目录",
    },
  ];
  clearElement(elements.healthSummary);
  cards.forEach((card) => {
    const article = document.createElement("article");
    article.className = "health-card";
    const top = document.createElement("div");
    top.className = "health-card-top";
    const icon = document.createElement("span");
    icon.className = "health-card-icon";
    icon.textContent = card.icon;
    const pill = document.createElement("span");
    pill.className = `health-pill ${card.tone}`.trim();
    pill.textContent = card.state;
    top.append(icon, pill);
    const title = document.createElement("strong");
    title.textContent = card.title;
    const detail = document.createElement("p");
    detail.textContent = card.detail;
    detail.title = card.detail;
    article.append(top, title, detail);
    elements.healthSummary.appendChild(article);
  });

  renderLedger(elements.configurationDetails, [
    ["配置有效", formatBoolean(configuration.valid)],
    ["站点地址", configuration.base_url || "—"],
    ["管理员用户 ID", configuration.admin_user_id || "未配置（最新版通常不需要）"],
    ["新人礼金额", formatAmount(configuration.gift_amount)],
    ["换算 Quota", formatNumber(configuration.gift_quota)],
    ["启用群白名单", (configuration.enabled_group_ids || []).join("、") || "—"],
    ["领取关键词", configuration.claim_keyword || "—"],
    ["领取期限", `${configuration.claim_window_days || 0} 天`],
    ["欢迎模板", configuration.welcome_template || "—"],
    ["每日备份时间", configuration.backup_time || "—"],
    ["下次自动备份", formatTimestamp(configuration.next_backup_at)],
    ["TLS 证书校验", formatBoolean(configuration.tls_verify, "开启", "关闭")],
    ["外部备份目录", configuration.external_backup_dir || "未配置"],
    ["安全字段", "管理员 PAT 未返回页面"],
  ]);

  renderLedger(elements.databaseDetails, [
    ["数据库路径", database.path || "—"],
    ["主库文件", database.exists ? "存在" : "不存在"],
    ["主库大小", formatBytes(database.size_bytes)],
    ["WAL 大小", formatBytes(database.wal_size_bytes)],
    ["SHM 大小", formatBytes(database.shm_size_bytes)],
    ["Quick Check", database.quick_check || "unknown"],
    ["Schema Version", formatNumber(database.schema_version)],
    ["Journal Mode", String(database.journal_mode || "unknown").toUpperCase()],
    ["外键约束", formatBoolean(database.foreign_keys, "开启", "关闭")],
    ["安全约束总状态", formatBoolean(database.constraints_ok, "正常", "异常")],
    ["永久锁账本路径", permanentLedger.path || "—"],
    ["永久锁账本 Quick Check", permanentLedger.quick_check || "unknown"],
    ["永久锁账本记录", formatNumber(permanentLedger.locks)],
    ["永久锁外部副本", formatBoolean(permanentLedger.external_exists)],
    ["永久锁外部校验文件", formatBoolean(permanentLedger.external_checksum_exists)],
    ["永久锁外部同步错误", permanentLedger.external_error || "无"],
    [
      "全局唯一索引",
      Object.entries(database.required_unique_indexes || {})
        .map(([name, ready]) => `${name}:${ready ? "OK" : "MISSING"}`)
        .join(" · ") || "—",
    ],
    ["数据库页数", formatNumber(database.page_count)],
    ["每页字节", formatBytes(database.page_size)],
    ["空闲页数", formatNumber(database.freelist_count)],
  ]);

  renderLedger(elements.groupSecurityDetails, [
    ["当前配置已激活", formatBoolean(groupSecurity.ready, "是", "否")],
    ["平台实例", groupSecurity.platform_id || "—"],
    ["机器人 AppID", groupSecurity.bot_self_id || "—"],
    ["群激活策略", groupSecurity.fingerprint || "—"],
    ["配置群数", formatNumber(groupSecurity.configured_groups)],
    ["完成群数", formatNumber(groupSecurity.initialized_groups)],
    ["缺失群", (groupSecurity.missing_groups || []).join("、") || "无"],
    ["最近群状态", groupSecurity.error || "无"],
    ["已发现群总数", formatNumber(groupSecurity.activation_total)],
    ["已停用群数", formatNumber(groupSecurity.activation_inactive)],
    ["重复成功 QQ", formatNumber(invariants.duplicate_granted_qq)],
    ["重复成功站点+ID", formatNumber(invariants.duplicate_granted_newapi_id)],
    ["初始成员成功发放", formatNumber(invariants.baseline_member_grants)],
    ["有效新人/初始成员重叠", formatNumber(invariants.active_join_baseline_overlap)],
    ["领取锁缺少尝试明细", formatNumber(invariants.locks_without_attempt)],
    ["锁定尝试缺少领取锁", formatNumber(invariants.attempts_without_lock)],
    ["锁与尝试字段不一致", formatNumber(invariants.lock_attempt_mismatch)],
    ["群快照人数记录缺失", formatNumber(invariants.baseline_snapshot_underflow)],
    ["空永久锁标识", formatNumber(invariants.empty_lock_tokens)],
  ]);

  renderLedger(elements.backupDetails, [
    ["本地目录状态", backups.local?.state || "unknown"],
    ["本地目录", backups.local?.path || "—"],
    ["外部目录状态", backups.external?.state || "not_configured"],
    ["外部目录", backups.external?.path || "—"],
    ["最近备份时间", formatTimestamp(latest.created_at)],
    ["最近备份类型", latest.kind || "—"],
    ["记录结果", latest.success === undefined ? "—" : formatBoolean(latest.success, "成功", "失败")],
    ["本地文件实存", formatBoolean(latest.local_exists)],
    ["外部文件实存", formatBoolean(latest.external_exists)],
    ["SHA-256 文件实存", formatBoolean(latest.checksum_file_exists)],
    ["SHA-256", latest.checksum || "—"],
    ["最近结果说明", latest.message || "—"],
    ["本地备份路径", latest.local_path || "—"],
    ["外部备份路径", latest.external_path || "—"],
    ["校验健康文件", `${formatNumber(backupInventory.filter((item) => item.healthy).length)} / ${formatNumber(backupInventory.length)}`],
  ]);

  renderBackupInventory(backupInventory);
  renderSiteHistory(overview.sites || []);
}

function renderLedger(element, entries) {
  clearElement(element);
  entries.forEach(([label, value]) => {
    const row = document.createElement("div");
    const term = document.createElement("dt");
    term.textContent = label;
    const detail = document.createElement("dd");
    detail.textContent = String(value ?? "—");
    detail.title = String(value ?? "—");
    row.append(term, detail);
    element.appendChild(row);
  });
}

function renderSiteHistory(sites) {
  clearElement(elements.siteHistory);
  if (!sites.length) {
    elements.siteHistory.appendChild(emptyState("暂无站点档案", true));
    return;
  }
  sites.forEach((site) => {
    const row = document.createElement("div");
    row.className = "site-history-row";
    const title = document.createElement("strong");
    title.textContent = `${site.active ? "● " : ""}${site.base_url || "未知站点"}`;
    title.title = site.base_url || "";
    row.appendChild(title);
    [
      ["基线", formatNumber(site.baseline_count)],
      ["成功", formatNumber(site.granted)],
      ["待核对", formatNumber(site.uncertain)],
      ["累计金额", formatAmount(site.amount_display)],
    ].forEach(([label, value]) => {
      const stat = document.createElement("div");
      stat.className = "site-stat";
      const statLabel = document.createElement("span");
      statLabel.textContent = label;
      const statValue = document.createElement("b");
      statValue.textContent = value;
      stat.append(statLabel, statValue);
      row.appendChild(stat);
    });
    elements.siteHistory.appendChild(row);
  });
}

function renderBackupInventory(items) {
  clearElement(elements.backupInventory);
  if (!items.length) {
    elements.backupInventory.appendChild(emptyState("暂无可校验备份文件", true));
    return;
  }
  items.forEach((item) => {
    const row = document.createElement("article");
    row.className = `backup-file-row ${item.healthy ? "is-healthy" : "is-broken"}`;
    const title = document.createElement("strong");
    title.textContent = item.name || item.path || "未知备份";
    title.title = item.path || "";
    const meta = document.createElement("span");
    meta.textContent = `${item.scope || "—"} / ${item.category || "root"} · ${formatBytes(item.size_bytes)} · ${formatTimestamp(item.modified_at)}`;
    const checks = document.createElement("code");
    checks.textContent = [
      `SHA:${item.checksum_matches ? "OK" : "FAIL"}`,
      `SQLite:${String(item.integrity_check || "unknown").toUpperCase()}`,
      `FK:${item.foreign_key_violations === 0 ? "OK" : item.foreign_key_violations ?? "?"}`,
    ].join(" · ");
    row.append(title, meta, checks);
    elements.backupInventory.appendChild(row);
  });
}

function showView(view, dataset = "") {
  state.currentView = view;
  if (dataset) state.dataset = dataset;
  elements.overviewView.hidden = view !== "overview";
  elements.healthView.hidden = view !== "health";
  elements.tableView.hidden = view !== "table";

  document.querySelectorAll(".nav-item").forEach((button) => {
    const active =
      (view === "overview" && button.dataset.view === "overview") ||
      (view === "health" && button.dataset.view === "health") ||
      (view === "table" && button.dataset.dataset === state.dataset);
    button.classList.toggle("is-active", active);
  });

  if (view === "overview") renderOverview();
  if (view === "health") renderHealth();
  if (view === "table") {
    configureDataset();
    loadTable();
  }
}

function configureDataset() {
  const config = DATASETS[state.dataset];
  elements.datasetKicker.textContent = config.kicker;
  elements.datasetTitle.textContent = config.title;
  elements.datasetDescription.textContent = config.description;
  updateFilterVisibility(config.filters);
  renderTableHeader(config.columns);
}

function prefillUnlockDefaults(overview) {
  const groupSecurity = overview?.group_security || {};
  const configuration = overview?.configuration || {};
  if (elements.unlockPlatform && !elements.unlockPlatform.value) {
    elements.unlockPlatform.value = String(groupSecurity.platform_id || "");
  }
  if (elements.unlockGroup && !elements.unlockGroup.value) {
    const groups = Array.isArray(configuration.enabled_group_ids)
      ? configuration.enabled_group_ids
      : [];
    elements.unlockGroup.value = String(groups[0] || "");
  }
}
function updateUnlockForm() {
  const isNewApi = ["newapi_user", "both"].includes(elements.unlockKind.value);
  elements.unlockNewApiField.hidden = !isNewApi;
  elements.unlockNewApiId.disabled = !isNewApi;
  elements.unlockNewApiId.required = isNewApi;
  if (!isNewApi) elements.unlockNewApiId.value = "";
}

function updateFilterVisibility(activeFilters) {
  const active = new Set(activeFilters);
  document.querySelectorAll("[data-filter]").forEach((label) => {
    const filter = label.dataset.filter;
    const visible = active.has(filter);
    label.hidden = !visible;
    label.querySelectorAll("input, select").forEach((input) => {
      input.disabled = !visible;
    });
  });
}

function renderTableHeader(columns) {
  clearElement(elements.dataTableHead);
  const row = document.createElement("tr");
  columns.forEach(([, label]) => {
    const header = document.createElement("th");
    header.textContent = label;
    row.appendChild(header);
  });
  elements.dataTableHead.appendChild(row);
}

function formatCell(value, type) {
  if (type === "date") return formatTimestamp(value);
  if (type === "amount") return formatAmount(value);
  if (type === "number") return formatNumber(value);
  if (type === "boolean") return value ? "存在" : "缺失";
  if (type === "boolean-status") return value ? "是" : "否";
  if (type === "fingerprint") {
    const text = String(value || "");
    return text ? `${text.slice(0, 12)}…${text.slice(-8)}` : "—";
  }
  if (typeof value === "object" && value !== null) {
    return JSON.stringify(value);
  }
  return String(value ?? "—") || "—";
}

function renderTable() {
  const config = DATASETS[state.dataset];
  clearElement(elements.dataTableBody);
  if (!state.rows.length) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = config.columns.length;
    cell.appendChild(emptyState("没有符合条件的记录"));
    row.appendChild(cell);
    elements.dataTableBody.appendChild(row);
  } else {
    state.rows.forEach((record) => {
      const row = document.createElement("tr");
      row.tabIndex = 0;
      row.setAttribute("role", "button");
      row.setAttribute(
        "aria-label",
        `打开${config.title}记录 ${record.id || record.qq_id || record.newapi_user_id || ""}`,
      );
      config.columns.forEach(([key, , type]) => {
        const cell = document.createElement("td");
        const value = record[key];
        if (type === "status") {
          cell.appendChild(createStatusPill(value));
        } else if (type === "boolean-status") {
          cell.appendChild(
            createStatusPill(Boolean(value), value ? "是" : "否"),
          );
        } else {
          const formatted = formatCell(value, type);
          cell.textContent = formatted;
          cell.title = formatted;
          if (["mono", "number", "fingerprint"].includes(type)) {
            cell.classList.add("mono-cell");
          }
        }
        row.appendChild(cell);
      });
      row.addEventListener("click", () => openRowDialog(record));
      row.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          openRowDialog(record);
        }
      });
      elements.dataTableBody.appendChild(row);
    });
  }

  elements.tableTotal.textContent = formatNumber(state.total || 0);
  elements.pageIndicator.textContent = `第 ${state.page} / ${state.pages} 页`;
  elements.previousPage.disabled = state.page <= 1;
  elements.nextPage.disabled = state.page >= state.pages;
  const filterCount = Object.keys(state.filters).length;
  elements.activeFilterCount.textContent = filterCount
    ? `${filterCount} 项筛选`
    : "未筛选";
}

function valueForDialog(key, value) {
  if (key.endsWith("_at") || ["initialized_at", "captured_at", "joined_at", "eligible_until", "expires_at"].includes(key)) {
    return `${formatTimestamp(value)}${value ? `\nUnix: ${value}` : ""}`;
  }
  if (key === "amount_display") return formatAmount(value);
  if (key === "amount_quota") return formatNumber(value);
  if (typeof value === "boolean") return formatBoolean(value);
  if (typeof value === "object" && value !== null) {
    return JSON.stringify(value, null, 2);
  }
  return String(value ?? "—") || "—";
}

function openRowDialog(record) {
  elements.rowDialogTitle.textContent = `${DATASETS[state.dataset].title} · 完整记录`;
  const orderedKeys = DATASETS[state.dataset].columns.map(([key]) => key);
  const allKeys = [...orderedKeys, ...Object.keys(record).filter((key) => !orderedKeys.includes(key))];
  const entries = allKeys.map((key) => [
    FIELD_LABELS[key] || key,
    valueForDialog(key, record[key]),
  ]);
  renderLedger(elements.rowDialogContent, entries);
  if (typeof elements.rowDialog.showModal === "function") {
    elements.rowDialog.showModal();
  } else {
    elements.rowDialog.setAttribute("open", "");
  }
}

function dateStartTimestamp(value) {
  if (!value) return "";
  const timestamp = new Date(`${value}T00:00:00`).getTime();
  return Number.isFinite(timestamp) ? Math.floor(timestamp / 1000) : "";
}

function dateEndTimestamp(value) {
  if (!value) return "";
  const timestamp = new Date(`${value}T23:59:59`).getTime();
  return Number.isFinite(timestamp) ? Math.floor(timestamp / 1000) : "";
}

function collectFilters() {
  const formData = new FormData(elements.filterForm);
  const filters = {};
  for (const [key, value] of formData.entries()) {
    const normalized = String(value || "").trim();
    if (!normalized || key === "start_date" || key === "end_date") continue;
    filters[key] = normalized;
  }
  const start = dateStartTimestamp(formData.get("start_date"));
  const end = dateEndTimestamp(formData.get("end_date"));
  if (start) filters.start = start;
  if (end) filters.end = end;
  return filters;
}

async function loadTable() {
  const requestId = `${state.dataset}:${state.page}:${JSON.stringify(state.filters)}`;
  state.lastTableRequest = requestId;
  setLoading(true);
  try {
    const result = await apiGet("page/table", {
      dataset: state.dataset,
      page: state.page,
      page_size: state.pageSize,
      ...state.filters,
    });
    if (state.lastTableRequest !== requestId) return;
    state.rows = Array.isArray(result.items) ? result.items : [];
    state.total = Number(result.total || 0);
    state.pages = Math.max(1, Number(result.pages || 1));
    if (state.page > state.pages) {
      state.page = state.pages;
      await loadTable();
      return;
    }
    renderTable();
  } catch (error) {
    showToast(error.message || "读取明细失败。", "error");
    state.rows = [];
    state.total = 0;
    state.pages = 1;
    renderTable();
  } finally {
    setLoading(false);
  }
}

async function loadOverview(refreshRemote = false) {
  setLoading(true);
  try {
    state.overview = await apiGet("page/overview", {
      refresh_remote: refreshRemote ? "1" : "0",
    });
    const generatedAt = state.overview.generated_at || Math.floor(Date.now() / 1000);
    elements.lastUpdated.textContent = `更新于 ${formatTimestamp(generatedAt)}`;
    renderOverview();
    renderHealth();
  } catch (error) {
    elements.serviceBadge.className = "service-badge is-error";
    elements.serviceBadgeText.textContent = "读取失败";
    showToast(error.message || "读取数据总览失败。", "error");
    throw error;
  } finally {
    setLoading(false);
  }
}

async function refreshAll() {
  try {
    await loadOverview(true);
    if (state.currentView === "table") {
      await loadTable();
    }
    showToast("全部统计与当前明细已刷新。", "success");
  } catch {
    // Error toast is emitted by the failing request.
  }
}

async function exportCurrent() {
  const originalText = elements.exportButton.textContent;
  elements.exportButton.disabled = true;
  elements.exportButton.textContent = "正在生成完整 CSV…";
  try {
    const result = await apiGet("page/export", {
      dataset: state.dataset,
      ...state.filters,
    });
    const blob = new Blob([result.content || ""], {
      type: result.content_type || "text/csv;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = result.filename || `newapi-gift-${state.dataset}.csv`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(url);
    showToast(`已导出 ${formatNumber(result.rows)} 条记录。`, "success");
  } catch (error) {
    showToast(error.message || "CSV 导出失败。", "error");
  } finally {
    elements.exportButton.disabled = false;
    elements.exportButton.textContent = originalText;
  }
}

async function submitUnlock(event) {
  event.preventDefault();
  const formData = new FormData(elements.unlockForm);
  const payload = Object.fromEntries(formData.entries());
  if (!["newapi_user", "both"].includes(payload.kind)) {
    delete payload.newapi_user_id;
  }
  elements.unlockSubmit.disabled = true;
  try {
    const result = await apiPost("page/admin-unlock", payload);
    showToast(result.message || "解锁完成，指定 QQ 已获得领取资格。", "success");
    elements.unlockForm.reset();
    updateUnlockForm();
    await loadOverview(true);
    if (state.currentView === "table") await loadTable();
  } catch (error) {
    showToast(error.message || "解锁失败，未修改数据库。", "error");
  } finally {
    elements.unlockSubmit.disabled = false;
  }
}

function bindEvents() {
  updateUnlockForm();
  document.querySelectorAll(".nav-item").forEach((button) => {
    button.addEventListener("click", () => {
      if (button.dataset.view) {
        showView(button.dataset.view);
        return;
      }
      if (button.dataset.dataset) {
        state.page = 1;
        state.filters = {};
        elements.filterForm.reset();
        showView("table", button.dataset.dataset);
      }
    });
  });

  document.querySelectorAll("[data-open-dataset]").forEach((button) => {
    button.addEventListener("click", () => {
      state.page = 1;
      state.filters = {};
      elements.filterForm.reset();
      showView("table", button.dataset.openDataset);
    });
  });

  elements.refreshButton.addEventListener("click", refreshAll);
  elements.exportButton.addEventListener("click", exportCurrent);
  elements.unlockKind.addEventListener("change", updateUnlockForm);
  elements.unlockForm.addEventListener("submit", submitUnlock);
  elements.filterForm.addEventListener("submit", (event) => {
    event.preventDefault();
    state.filters = collectFilters();
    state.page = 1;
    loadTable();
  });
  elements.resetFilters.addEventListener("click", () => {
    elements.filterForm.reset();
    state.filters = {};
    state.page = 1;
    loadTable();
  });
  elements.pageSizeSelect.addEventListener("change", () => {
    state.pageSize = Number(elements.pageSizeSelect.value || 25);
    state.page = 1;
    loadTable();
  });
  elements.previousPage.addEventListener("click", () => {
    if (state.page <= 1) return;
    state.page -= 1;
    loadTable();
  });
  elements.nextPage.addEventListener("click", () => {
    if (state.page >= state.pages) return;
    state.page += 1;
    loadTable();
  });
  elements.closeRowDialog.addEventListener("click", () => elements.rowDialog.close());
  elements.rowDialog.addEventListener("click", (event) => {
    if (event.target === elements.rowDialog) elements.rowDialog.close();
  });
}

async function initialize() {
  bindEvents();
  bindThemeSync();
  if (!bridge) {
    elements.loadingOverlay.hidden = true;
    showToast("AstrBot Page 桥接未加载，请从 AstrBot WebUI 打开页面。", "error");
    return;
  }
  try {
    state.context = await withTimeout(
      bridge.ready(),
      BRIDGE_READY_TIMEOUT_MS,
      "AstrBot Page 桥接初始化超时。",
    );
    applyTheme(state.context);
  } catch (error) {
    elements.loadingOverlay.hidden = true;
    showToast(error.message || "AstrBot Page 桥接初始化失败。", "error");
    return;
  }

  try {
    await loadOverview(false);
  } catch {
    return;
  }
  showView("overview");
}

initialize();
