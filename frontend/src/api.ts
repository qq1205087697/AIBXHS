import axios from "axios";
import { clearUserScopedCache } from "./utils/userCache";

const API_BASE = "/api";

// 配置 axios 实例
export const apiClient = axios.create({
  baseURL: API_BASE,
  timeout: 180000,
  headers: {
    "Content-Type": "application/json",
  },
  paramsSerializer: (params) => {
    // 自定义参数序列化，处理数组参数
    const searchParams = new URLSearchParams();
    Object.entries(params).forEach(([key, value]) => {
      if (Array.isArray(value)) {
        // 数组参数用同一个 key 多次传递
        value.forEach((item) => {
          if (item !== undefined && item !== null) {
            searchParams.append(key, item);
          }
        });
      } else if (value !== undefined && value !== null) {
        searchParams.append(key, value);
      }
    });
    return searchParams.toString();
  },
});

// 请求拦截器 - 自动添加 token
apiClient.interceptors.request.use(
  (config) => {
    const token = localStorage.getItem("token");
    if (token) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
  },
  (error) => {
    return Promise.reject(error);
  },
);

// 响应拦截器
// 注意：只对 **401（凭据失效）** 做登出处理。网络错误、5xx、超时都没有
// `error.response`，绝不能被当成「登录失效」——那会让用户在网络抖动或后端重启时被踢出。
//
// 401 二次确认（2026-11-25）：单次 401 不再立即登出——先复核 /api/auth/me，
// 复核通过则静默重放原请求（用户无感）；复核仍 401 才清 token 跳登录。
// 防御：后端瞬时故障的伪 401、上游链路误判、token 刚被续期替换的竞态。
let authRedirecting = false;

// 401 诊断留痕：最近 5 条（时间/URL/复核结果）。用户再报「自动退出」时，
// 在控制台执行 JSON.parse(localStorage.getItem('auth_401_log')) 即可定位触发请求。
const push401Log = (entry: Record<string, unknown>) => {
  try {
    const key = "auth_401_log";
    const list: unknown[] = JSON.parse(localStorage.getItem(key) || "[]");
    list.push({ t: new Date().toISOString(), ...entry });
    localStorage.setItem(key, JSON.stringify(list.slice(-5)));
  } catch {
    /* 诊断日志失败不影响主流程 */
  }
};

apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    // 如果是 401 未授权，清除 token（只有当不是在登录页面时才跳转）
    if (error.response?.status === 401) {
      const url = error.config?.url || "";
      // 登录/注册请求的 401 是「账号密码错」，不是会话失效
      const isAuthEntry = url.includes("/auth/login") || url.includes("/auth/register");
      const pathname = window.location.pathname;
      const isOaArea = pathname === "/oa" || pathname.startsWith("/oa/");
      const isLoginPage = pathname === "/login" || pathname === "/oa/login";
      if (!isAuthEntry && !isLoginPage && !error.config?._retried401) {
        try {
          // 复核：用当前 token 裸 axios 调 me（不走本实例拦截器，避免递归）
          const token = localStorage.getItem("token");
          await axios.get("/auth/me", {
            baseURL: API_BASE,
            headers: token ? { Authorization: `Bearer ${token}` } : undefined,
            timeout: 10000,
          });
          // 复核通过 → token 其实有效（瞬时故障/竞态），静默重放原请求
          push401Log({ url, phase: "recheck-pass", retried: true });
          error.config._retried401 = true;
          return apiClient.request(error.config);
        } catch (reErr: any) {
          const reStatus = reErr?.response?.status;
          push401Log({ url, phase: "recheck-failed", recheckStatus: reStatus ?? "network" });
          if (reStatus === 401 && !authRedirecting) {
            // 复核确认凭据真的失效才登出；并发多个 401 只跳转一次
            authRedirecting = true;
            console.warn("认证过期（复核确认），跳转到登录页");
            localStorage.removeItem("token");
            // 除 token 外还要清页签等用户级缓存，避免换账号后残留上一个账号的痕迹
            clearUserScopedCache();
            // OA 板块内过期回 OA 独立登录页，总系统仍回总系统登录页
            window.location.assign(isOaArea ? "/oa/login?expired=1" : "/login?expired=1");
          }
          // 复核失败但非 401（网络抖动/5xx）：保留登录态，原错误交由调用方兜底
        }
      }
    }
    return Promise.reject(error);
  },
);

// ========== Performance（绩效板块）API ==========
export const perfApi = {
  my: (month: string) => apiClient.get("/performance/my", { params: { month } }),
  all: (month: string) => apiClient.get("/performance/all", { params: { month } }),
  members: () => apiClient.get("/performance/members"),
  addScore: (data: { user_id: number; month: string; category: string; score?: number; items?: { name: string; value: string }[]; remark?: string }) =>
    apiClient.post("/performance/score", data),
  deleteScore: (id: number) => apiClient.delete(`/performance/score/${id}`),
  saveReport: (data: { month: string; rtype?: string; title?: string; content?: string; sections?: { name: string; text: string }[]; status?: string; user_id?: number; attachments?: { name: string; url: string }[] }) =>
    apiClient.post("/performance/report", data),
  deleteReport: (id: number) => apiClient.delete(`/performance/report/${id}`),
  addComment: (id: number, text: string) => apiClient.post(`/performance/report/${id}/comment`, { text }),
  reportTypes: () => apiClient.get("/performance/report-types"),
  addReportType: (name: string, sort = 0, sections?: { name: string }[], allowAttachment?: boolean, richText?: boolean, dueDay?: number | null) =>
    apiClient.post("/performance/report-types", { name, sort, sections, allow_attachment: allowAttachment ?? true, rich_text: richText ?? false, due_day: dueDay ?? undefined }),
  updateReportType: (id: number, data: { name?: string; sections?: { name: string }[]; allow_attachment?: boolean; rich_text?: boolean; due_day?: number | null }) =>
    apiClient.put(`/performance/report-types/${id}`, data),
  deleteReportType: (id: number) => apiClient.delete(`/performance/report-types/${id}`),
  getAttendance: (month: string, userId?: number) =>
    apiClient.get("/performance/attendance", { params: { month, ...(userId ? { user_id: userId } : {}) } }),
  saveAttendance: (data: { user_id: number; date: string; status: string; remark?: string }) =>
    apiClient.post("/performance/attendance", data),
  exportExcel: (month: string, category: string) =>
    apiClient.get("/performance/export", { params: { month, category }, responseType: "blob" }),
};

// ========== Auth API ==========
export const authApi = {
  login: (username: string, password: string) =>
    apiClient.post("/auth/login", { username, password }),

  register: (
    username: string,
    email: string,
    password: string,
    nickname?: string,
    company_name?: string,
    company_code?: string,
  ) =>
    apiClient.post("/auth/register", {
      username,
      email,
      password,
      nickname,
      company_name,
      company_code,
    }),

  getMe: () => apiClient.get("/auth/me"),

  changePassword: (oldPassword: string, newPassword: string) =>
    apiClient.post("/auth/change-password", {
      old_password: oldPassword,
      new_password: newPassword,
    }),
};

// ========== Dashboard API ==========
export const dashboardApi = {
  getStats: () => apiClient.get("/dashboard/stats"),
};

// ========== Inventory API ==========
export const inventoryApi = {
  getAlerts: () => apiClient.get("/inventory/alerts"),
  getList: () => apiClient.get("/inventory/"),
  updateStock: (id: string, data: any) =>
    apiClient.put(`/inventory/${id}`, data),

  // ========== Restock (补货) API ==========
  getOverview: (params?: {
    keyword?: string;
    holiday_filter?: string;
    account?: string[];
    country?: string[];
  }) => apiClient.get("/restock/overview", { params }),
  calculate: (params?: { snapshot_ids?: string }) =>
    apiClient.post("/restock/calculate", params),
  getCalculateStatus: (taskId: string) =>
    apiClient.get(`/restock/calculate/status/${taskId}`),
  import: (file: File) => {
    const formData = new FormData();
    formData.append("file", file);
    return apiClient.post("/restock/import", formData, {
      headers: { "Content-Type": "multipart/form-data" },
    });
  },
  search: (params: any) => apiClient.get("/restock/search", { params }),
  getStockoutTop10: () => apiClient.get("/restock/stockout-top10"),
  getOverstockTop10: () => apiClient.get("/restock/overstock-top10"),
  getInboundDetails: (asin: string, account?: string) =>
    apiClient.get("/restock/inbound-details", { params: { asin, account } }),
  getLatestDate: () => apiClient.get("/restock/latest-date"),
  getFilterOptions: () => apiClient.get("/restock/filter-options"),
  exportInventory: (params?: {
    keyword?: string;
    risk_level?: string[];
    account?: string[];
    country?: string[];
    /** 节日/产品状态筛选（必须与列表同口径转发，否则导出与页面不一致） */
    holiday_filter?: string;
    fields?: string[];
    product_lib_filter?: "all" | "missing";
    sales_window?: number;
    min_sales?: number;
    exclude_summary?: boolean;
  }) => {
    const searchParams = new URLSearchParams();
    if (params?.keyword) searchParams.append("keyword", params.keyword);
    if (params?.risk_level)
      params.risk_level.forEach((r) => searchParams.append("risk_level", r));
    if (params?.account)
      params.account.forEach((a) => searchParams.append("account", a));
    if (params?.country)
      params.country.forEach((c) => searchParams.append("country", c));
    if (params?.holiday_filter)
      searchParams.append("holiday_filter", params.holiday_filter);
    if (params?.fields)
      params.fields.forEach((f) => searchParams.append("fields", f));
    if (params?.product_lib_filter)
      searchParams.append("product_lib_filter", params.product_lib_filter);
    if (params?.sales_window !== undefined)
      searchParams.append("sales_window", String(params.sales_window));
    if (params?.min_sales !== undefined)
      searchParams.append("min_sales", String(params.min_sales));
    if (params?.exclude_summary !== undefined)
      searchParams.append("exclude_summary", String(params.exclude_summary));
    return apiClient.get(`/restock/export?${searchParams.toString()}`, {
      responseType: "blob",
    });
  },
  syncFeishuInbound: () => apiClient.post("/restock/sync-feishu-inbound"),
  getSyncFeishuStatus: () => apiClient.get("/restock/sync-feishu-status"),
  // 海外仓：飞书多维表 → 数据库（按 SKU+品名 去重覆盖，回写主行）
  syncOverseasInventory: () => apiClient.post("/restock/sync-overseas"),
  getSyncOverseasStatus: () => apiClient.get("/restock/sync-overseas-status"),
  getOverseasSummary: () => apiClient.get("/restock/overseas-summary"),
  updateInspectionQuantity: (snapshotId: number, quantity: number) =>
    apiClient.put("/restock/inspection-quantity", null, {
      params: { snapshot_id: snapshotId, inspection_quantity: quantity },
    }),
  // libParams：产品库收录判定的销量口径（与列表「未收录」视图一致），展开父行时透传
  getSummaryChildren: (
    asin: string,
    account?: string,
    libParams?: { sales_window?: number; min_sales?: number },
  ) =>
    apiClient.get("/restock/summary-children", {
      params: { asin, account, ...libParams },
    }),
  autoReplenishment: (data: { force?: boolean; group_ids?: number[] | null; skip_existing?: boolean }) =>
    apiClient.post("/restock/auto-replenishment", data),
  // 自动补货预检（只读）：可见分组/行数/跳过数/预计单数（网络抖动时 60s 内失败可重试）
  autoReplenishmentPreview: (data: { group_ids?: number[] | null; skip_existing?: boolean }) =>
    apiClient.post("/restock/auto-replenishment/preview", data, { timeout: 60000 }),
  markHoliday: (snapshotIds: number[], isHoliday: boolean) =>
    apiClient.post("/restock/mark-holiday", {
      snapshot_ids: snapshotIds,
      is_holiday: isHoliday,
    }),
  markProductStatus: (
    snapshotIds: number[],
    action: string,
    holidayType?: string,
  ) =>
    apiClient.post("/restock/mark-product-status", {
      snapshot_ids: snapshotIds,
      action: action,
      holiday_type: holidayType,
    }),
  allocateShipment: (
    items: {
      asin?: string;
      sku?: string;
      country: string;
      purchase_qty: number;
    }[],
  ) => apiClient.post("/restock/allocate-shipment", { items }),
};

// ========== Local Inventory API ==========
export const localInventoryApi = {
  import: (file: File) => {
    const formData = new FormData();
    formData.append("file", file);
    return apiClient.post("/local-inventory/import", formData, {
      headers: { "Content-Type": "multipart/form-data" },
    });
  },
  getSummary: () => apiClient.get("/local-inventory/summary"),
  getList: (params?: { keyword?: string; page?: number; page_size?: number }) =>
    apiClient.get("/local-inventory/list", { params }),
  clear: () => apiClient.delete("/local-inventory/clear"),
  importReduction: (country: string, file: File) => {
    const formData = new FormData();
    formData.append("file", file);
    return apiClient.post(
      `/local-inventory/import-reduction?country=${encodeURIComponent(country)}`,
      formData,
      {
        headers: { "Content-Type": "multipart/form-data" },
      },
    );
  },
  downloadReductionResult: (fileId: string) =>
    apiClient.get(`/local-inventory/import-reduction/result/${fileId}`, {
      responseType: "blob",
    }),
};

// ========== Reviews API ==========
export const reviewsApi = {
  getList: (params?: {
    page?: number;
    page_size?: number;
    search?: string;
    sort_by?: string;
    sort_order?: string;
    start_date?: string;
    end_date?: string;
    status?: string;
    importance_level?: string;
    department?: string;
  }) => {
    // 过滤掉undefined、null和空字符串的参数
    const filteredParams: any = {};
    if (params) {
      Object.entries(params).forEach(([key, value]) => {
        if (value !== undefined && value !== null && value !== "") {
          filteredParams[key] = value;
        }
      });
    }
    return apiClient.get("/reviews/", { params: filteredParams });
  },
  getById: (id: string) => apiClient.get(`/reviews/${id}`),
  updateStatus: (id: string, status: string) =>
    apiClient.put(`/reviews/${id}/status`, { status }),
  processSuggestion: (id: string, suggestionIndex: number, note: string) =>
    apiClient.post(`/reviews/${id}/suggestions/${suggestionIndex}/process`, { note }),
  updateImportance: (id: string, importance_level: string | undefined) =>
    apiClient.put(`/reviews/${id}/importance`, { importance_level }),
  batchAnalyze: (ids: string[]) =>
    apiClient.post("/reviews/analyze/batch", ids),
  getNewCount: () => apiClient.get("/reviews/new/count"),
  getStats: () => apiClient.get("/reviews/stats"),
  getNegativeRanking: (months?: number) =>
    apiClient.get("/reviews/negative-ranking", {
      params: months ? { months } : {},
    }),
  // 差评板块订阅（推送对象配置）
  getSectionSubscribers: () => apiClient.get("/reviews/sections/subscribers"),
  updateSectionSubscribers: (payload: Record<string, number[]>) =>
    apiClient.put("/reviews/sections/subscribers", payload),
  // 低分产品统计（全店铺 Listing 评分 ≤ 3 星）
  getLowStarListings: (params?: {
    page?: number;
    page_size?: number;
    sid?: number;
    keyword?: string;
    star_max?: number;
  }) => apiClient.get("/reviews/low-star-listings", { params }),
  // 手动触发低分产品统计（后台执行8~10分钟，与每日3:30定时任务互斥）
  runLowStarStats: () => apiClient.post("/reviews/low-star-stats/run"),
  getLowStarStatsStatus: () => apiClient.get("/reviews/low-star-stats/status"),
};

// ========== Departments API ==========
export const departmentsApi = {
  getList: () => apiClient.get("/departments/"),
  getRegions: () => apiClient.get("/departments/regions/list"),
  create: (data: { name: string; description?: string }) =>
    apiClient.post("/departments/", data),
  update: (id: number, data: { name?: string; description?: string }) =>
    apiClient.put(`/departments/${id}`, data),
  delete: (id: number) => apiClient.delete(`/departments/${id}`),
  getMembers: (id: number) => apiClient.get(`/departments/${id}/members`),
  addMember: (deptId: number, userId: number) =>
    apiClient.post(`/departments/${deptId}/members`, { user_id: userId }),
  removeMember: (deptId: number, userId: number) =>
    apiClient.delete(`/departments/${deptId}/members/${userId}`),
  getAllUsers: () => apiClient.get("/departments/users/all"),
  updateUserDepartments: (userId: number, departmentIds: number[]) =>
    apiClient.put(`/departments/users/${userId}/departments`, departmentIds),
  createUser: (data: {
    username: string;
    email?: string;
    role?: string;
    role_id?: number;
  }) => apiClient.post("/departments/users", data),
  updateUser: (
    userId: number,
    data: {
      username?: string;
      email?: string;
      nickname?: string;
      role?: string;
      role_id?: number;
    },
  ) => apiClient.put(`/departments/users/${userId}`, data),
  deleteUser: (userId: number) =>
    apiClient.delete(`/departments/users/${userId}`),
  toggleUserStatus: (userId: number) =>
    apiClient.put(`/departments/users/${userId}/toggle-status`),
  changeUserPassword: (userId: number, newPassword: string) =>
    apiClient.put(`/departments/users/${userId}/change-password`, {
      new_password: newPassword,
    }),
  batchAssignDepartments: (data: {
    user_ids: number[];
    department_ids: number[];
  }) => apiClient.post("/departments/users/batch-assign", data),
  updateUserStores: (userId: number, storeIds: number[]) =>
    apiClient.put(`/departments/users/${userId}/stores`, { store_ids: storeIds }),
  batchAssignStores: (data: {
    user_ids: number[];
    store_ids: number[];
  }) => apiClient.post("/departments/users/batch-assign-stores", data),
  batchEnableUsers: (userIds: number[]) =>
    apiClient.post("/departments/users/batch-enable", { user_ids: userIds }),
  batchDisableUsers: (userIds: number[]) =>
    apiClient.post("/departments/users/batch-disable", { user_ids: userIds }),
  batchChangePassword: (userIds: number[], newPassword: string) =>
    apiClient.post("/departments/users/batch-password", {
      user_ids: userIds,
      new_password: newPassword,
    }),
  batchDeleteUsers: (userIds: number[]) =>
    apiClient.post("/departments/users/batch-delete", { user_ids: userIds }),
};

// ========== Notifications API ==========
export const notificationsApi = {
  getList: (params?: {
    page?: number;
    page_size?: number;
    unread_only?: boolean;
  }) => apiClient.get("/notifications/", { params }),
  getUnreadCount: () => apiClient.get("/notifications/unread-count"),
  markAsRead: (id: number) => apiClient.put(`/notifications/${id}/read`),
  markAllAsRead: () => apiClient.put("/notifications/read-all"),
};

// ========== Chat API ==========
export const chatApi = {
  sendMessage: (
    message: string,
    sessionId?: string,
    chatType: string = "review",
  ) =>
    apiClient.post(
      "/chat",
      { message, session_id: sessionId, chat_type: chatType },
      { timeout: 300000 },
    ),
  getSessions: (chatType?: string) =>
    apiClient.get("/chat/sessions", {
      params: chatType ? { chat_type: chatType } : {},
    }),
  getSessionMessages: (sessionId: string) =>
    apiClient.get(`/chat/sessions/${sessionId}/messages`),

  deleteSession: (sessionId: string) =>
    apiClient.delete(`/chat/sessions/${sessionId}`),
};

// ========== Chat API (Streaming) ==========
export const chatStreamApi = {
  sendMessage: async (
    message: string,
    sessionId?: string,
    chatType: string = "review",
  ): Promise<Response> => {
    return fetch("/api/chat/stream", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${localStorage.getItem("token") || ""}`,
      },
      body: JSON.stringify({
        message,
        session_id: sessionId,
        chat_type: chatType,
      }),
    });
  },

  searchSessions: (query: string, chatType?: string, limit?: number) =>
    apiClient.post("/chat/search", { query, chat_type: chatType, limit }),

  exportSession: (
    sessionId: string,
    format: "markdown" | "json" | "txt" = "markdown",
  ) =>
    apiClient.post(
      "/chat/export",
      { session_id: sessionId, format },
      { responseType: "text" },
    ),
};
// ========== Product Page Info (评分优化) API ==========
export const productPageInfoApi = {
  getList: (params?: {
    page?: number;
    page_size?: number;
    asin_search?: string;
    sku_search?: string;
    store_filter?: string | null;
    rating_status?: number | null;
    low_score?: boolean | null;
    rated_no_video?: boolean | null;
    pending?: boolean | null;
  }) => apiClient.get("/product-page-info/", { params: params }),
  getById: (id: number) => apiClient.get(`/product-page-info/${id}`),
  getStoreOptions: () => apiClient.get("/product-page-info/stores/options"),
  deleteCompetitor: (id: number, competitorLine: string) =>
    apiClient.put(`/product-page-info/${id}/delete-competitor`, {
      competitor_line: competitorLine,
    }),
  addCompetitor: (id: number, asin: string, price: string) =>
    apiClient.post(`/product-page-info/${id}/add-competitor`, {
      asin,
      price,
    }),
  submitRating: (ids: number[]) =>
    apiClient.post("/product-page-info/submit-rating", { ids }),
  removeFromRating: (ids: number[]) =>
    apiClient.post("/product-page-info/remove-from-rating", { ids }),
  removeEliminated: (ids: number[]) =>
    apiClient.post("/product-page-info/remove-eliminated", { ids }),
  deleteRecords: (ids: number[]) =>
    apiClient.post("/product-page-info/delete-records", { ids }),
  getRanking: () => apiClient.get("/product-page-info/ranking"),
  refreshInventory: () => apiClient.post("/product-page-info/refresh-inventory"),
  submitEdit: (data: { item_id: number; store: string; field_type: string; sku: string; content: string; reset_rating: boolean }) =>
    apiClient.post("/product-page-info/submit-edit", data),
  // AI生成+翻译两段调用，慢响应+SDK重试可能远超全局180s超时，单独放宽到600s
  aiWrite: (data: { item_id: number; field_type: string; content: string; suggestion?: string }) =>
    apiClient.post("/product-page-info/ai-write", data, { timeout: 600000 }),
  aiSuggestLog: (itemId: number, suggestions: Record<string, unknown>) =>
    apiClient.post(`/product-page-info/${itemId}/ai-suggest-log`, { suggestions }),
  updateRatingStatus: (id: number, ratingStatus: number) =>
    apiClient.put(`/product-page-info/${id}/rating-status`, { rating_status: ratingStatus }),
  updateTrafficKeywords: (id: number, trafficKeywords: string) =>
    apiClient.put(`/product-page-info/${id}/traffic-keywords`, { traffic_keywords: trafficKeywords }),
  adSubmit: (data: {
    ad_type: string[];
    keyword_asin_source: string;
    bid_strategy: string;
    sku: string;
    site: string;
    manual_exact_bid: string;
    manual_broad_bid: string;
    manual_phrase_bid: string;
    related_exact_bid: string;
    related_expanded_bid: string;
    strongest_related_asin: string;
    key_keyword: string;
    limit_word: string;
    ad_asin: string;
    ad_keyword: string;
    item_id?: number;
  }) => apiClient.post("/product-page-info/ad-submit", data),
};
// ========== Stores API ==========
export const storesApi = {
  getList: (params?: {
    page?: number;
    page_size?: number;
    name_search?: string;
    site_search?: string;
    search?: string;
    platform?: string;
    site?: string;
    assignment_fallback?: boolean;
  }) => apiClient.get("/stores/", { params }),
  getAll: () => apiClient.get("/stores/all"),
  create: (data: {
    name: string;
    platform?: string;
    site?: string;
    inventory_name?: string;
    ziniao_account?: string;
    ziniao_start_name: string;
    platform_store_id?: string;
    shop_abbr?: string;
    group_id?: number;
  }) => apiClient.post("/stores/", data),
  update: (
    id: number,
    data: {
      name?: string;
      platform?: string;
      site?: string;
      inventory_name?: string;
      ziniao_account?: string;
      ziniao_start_name?: string;
      shop_abbr?: string;
      platform_store_id?: string;
      group_id?: number;
      status?: string;
    },
  ) => apiClient.put(`/stores/${id}`, data),
  delete: (id: number) => apiClient.delete(`/stores/${id}`),
  batchUpdateGroup: (data: {
    store_ids: number[];
    group_id?: number | null;
  }) => apiClient.post("/stores/batch-update-group", data),
  // 店铺分配人员
  getMembers: (storeId: number) => apiClient.get(`/stores/${storeId}/members`),
  addMembers: (storeId: number, data: { user_ids: number[] }) =>
    apiClient.post(`/stores/${storeId}/members`, data),
  removeMember: (storeId: number, userId: number) =>
    apiClient.delete(`/stores/${storeId}/members/${userId}`),
  setMembers: (storeId: number, data: { user_ids: number[] }) =>
    apiClient.put(`/stores/${storeId}/members`, data),
};

// ========== Products API ==========
export const productsApi = {
  getList: (params?: {
    page?: number;
    page_size?: number;
    search?: string;
    product_type?: string;
    status?: string;
    hide_zero_stock?: boolean;
    around_product_id?: number;
  }) => apiClient.get("/products/", { params }),
  getById: (id: number) => apiClient.get(`/products/${id}`),
  /** 产品详情「图片资产」：图片工作台绑定到该产品的生成图（Listing / A+ 分组，独立于领星同步的产品图片） */
  getBoundImages: (id: number) =>
    apiClient.get<{
      success: boolean;
      data: {
        listing: { id: number; url: string; thumb_url?: string | null; source_slot?: string | null; task_client_id?: string | null; created_at?: string }[];
        aplus: { id: number; url: string; thumb_url?: string | null; source_slot?: string | null; task_client_id?: string | null; created_at?: string }[];
        total: number;
        has_more?: boolean;
      };
    }>(`/products/${id}/bound-images`),
  create: (data: {
    product_code?: string;
    name: string;
    name_en?: string;
    product_type?: string | string[];
    product_attribute?: string;
    category?: string;
    product_category?: string;
    parent_code?: string;
    parent_title?: string;
    color?: string;
    brand?: string;
    purchase_price?: number;
    sale_price?: number;
    main_image?: string;
    images?: string[];
    video_url?: string;
    /** A+ 图片列表（产品详情页展示/编辑） */
    aplus_images?: string[];
    weight?: number;
    length?: number;
    width?: number;
    height?: number;
    status?: string;
    is_robot_monitored?: boolean;
    local_quantity?: number;
    local_warehouse?: string;
    local_inbound_date?: string;
    local_stock_age?: number;
  }) => apiClient.post("/products/", data),
  // 生成下一个产品编码（成品 BXHS-CP-##### / 配件 BXHS-PJ-#####）
  getNextCode: (productType: string = "finished") =>
    apiClient.get("/products/next-code", { params: { product_type: productType } }),
  /** 下一个可用父体编码 BXHS-FT-000xx（与产品管理编辑弹窗「填入最新」同一接口） */
  getLatestParentCode: () => apiClient.get("/products/latest-parent-code"),
  /** 已有父体编码下拉（按最近使用去重，可按编码/父标题模糊搜索） */
  getParentCodes: (keyword?: string) =>
    apiClient.get("/products/parent-codes", { params: { keyword: keyword || "", limit: 50 } }),
  update: (
    id: number,
    data: {
      product_code?: string;
      name?: string;
      name_en?: string;
      product_type?: string;
      product_attribute?: string;
      category?: string;
      product_category?: string;
      parent_code?: string;
      parent_title?: string;
      color?: string;
      brand?: string;
      purchase_price?: number;
      sale_price?: number;
      main_image?: string;
      images?: string[];
      video_url?: string;
      /** A+ 图片列表（产品详情页展示/编辑） */
      aplus_images?: string[];
      weight?: number;
      length?: number;
      width?: number;
      height?: number;
      status?: string;
      is_robot_monitored?: boolean;
      local_quantity?: number;
      local_warehouse?: string;
      local_inbound_date?: string;
      local_stock_age?: number;
    },
  ) => apiClient.put(`/products/${id}`, data),
  delete: (id: number) => apiClient.delete(`/products/${id}`),
  mergeVariant: (data: {
    items: { product_id: number; platform_product_id: number }[];
    parent_title: string;
  }) => apiClient.post("/products/merge-variant", data),
  getProfitMargins: (productId: number) =>
    apiClient.get(`/products/${productId}/profit-margins`),
  getProfitMarginsBatch: (productIds: number[]) =>
    apiClient.post("/products/profit-margins/batch", {
      product_ids: productIds,
    }),
  getStoreGroupSku: (productId: number, storeGroupId?: number) =>
    apiClient.get(`/products/${productId}/store-group-sku`, {
      params: storeGroupId ? { store_group_id: storeGroupId } : {},
    }),
  getStoreGroupSkusBatch: (productIds: number[], storeGroupId?: number) =>
    apiClient.post(
      "/products/store-group-skus/batch",
      { product_ids: productIds },
      { params: storeGroupId ? { store_group_id: storeGroupId } : {} },
    ),
  getPlatformProducts: (productId: number) =>
    apiClient.get(`/products/${productId}/platform-products`),
  createPlatformProduct: (
    productId: number,
    data: {
      platform: string;
      store_ids: number[];
      platform_product_id?: string;
      asin?: string;
      spu?: string;
      sku?: string;
      title?: string;
      highlight?: string;
      title_en?: string;
      image_url?: string;
      images?: string[];
      description?: string;
      bullet_points?: string;
      keywords?: string;
      currency?: string;
      price?: number;
      cost_price?: number;
      status?: string;
      is_uploaded_to_platform?: boolean;
      is_merged_variant?: boolean;
    },
  ) => apiClient.post(`/products/${productId}/platform-products`, data),
  updatePlatformProduct: (
    productId: number,
    ppId: number,
    data: {
      platform_product_id?: string;
      asin?: string;
      spu?: string;
      sku?: string;
      title?: string;
      highlight?: string;
      title_en?: string;
      image_url?: string;
      images?: string[];
      description?: string;
      bullet_points?: string;
      keywords?: string;
      currency?: string;
      price?: number;
      cost_price?: number;
      status?: string;
      is_uploaded_to_platform?: boolean;
      is_merged_variant?: boolean;
      store_ids?: number[];
    },
  ) => apiClient.put(`/products/${productId}/platform-products/${ppId}`, data),
  deletePlatformProduct: (productId: number, ppId: number) =>
    apiClient.delete(`/products/${productId}/platform-products/${ppId}`),
  /** 按平台信息行的站点语言与英文源快照重新 AI 翻译并覆盖（手动，忽略人工锁定） */
  retranslatePlatformProduct: (productId: number, ppId: number) =>
    apiClient.post(`/products/${productId}/platform-products/${ppId}/retranslate`),
  /** 上品成功回执（上品至平台）：标记「是否已上传平台=是」并立即只同步一次 ASIN */
  listPlatformProductsToPlatform: (productId: number, platform_product_ids: number[]) =>
    apiClient.post(`/products/${productId}/platform-products/list-to-platform`, { platform_product_ids }, { timeout: 180000 }),
  /** 阶段4统一检查函数手动触发（开发/测试用） */
  autoMediaCheck: (productId: number) =>
    apiClient.post(`/products/${productId}/auto-media/check`),
  downloadTemplate: () =>
    apiClient.get("/products/template/download", {
      responseType: "blob",
    }),
  uploadPreview: (file: File) => {
    const formData = new FormData();
    formData.append("file", file);
    return apiClient.post("/products/upload/preview", formData, {
      headers: { "Content-Type": "multipart/form-data" },
    });
  },
  batchImport: (data: any) => apiClient.post("/products/batch-import", data),
  syncLingxingImages: (productId: number) =>
    apiClient.post(`/products/${productId}/sync-lingxing-images`),
  syncLingxingImagesStatus: (productId: number) =>
    apiClient.get(`/products/${productId}/sync-lingxing-images/status`),
  previewLingxingPlatformInfo: () =>
    apiClient.post("/products/sync-platform-info", null, { params: { dry_run: true } }),
  executePlatformSync: (body: {
    create_products: boolean;
    sync_platform: boolean;
    selected_keys?: string[];
  }) => apiClient.post("/products/sync-platform-info/execute", body),
  syncLingxingPlatformInfoStatus: () =>
    apiClient.get("/products/sync-platform-info/status"),
  getPlatformSyncBatches: (limit = 20) =>
    apiClient.get("/products/sync-platform-info/batches", { params: { limit } }),
  rollbackPlatformSyncBatch: (batchId: string) =>
    apiClient.post(`/products/sync-platform-info/batches/${batchId}/rollback`),
  previewLingxingInfoSync: (body: { product_ids: number[] }) =>
    apiClient.post("/products/sync-lingxing-info/preview", body),
  executeLingxingInfoSync: (body: { product_ids: number[]; selected_row_ids: number[] }) =>
    apiClient.post("/products/sync-lingxing-info/execute", body),
  getLingxingInfoSyncStatus: () =>
    apiClient.get("/products/sync-lingxing-info/status"),
  getFullLingxingInfoSyncProgress: () =>
    apiClient.get("/products/sync-lingxing-info/full-progress"),
  batchSyncLingxingImages: (body: { product_ids: number[]; overwrite?: boolean }) =>
    apiClient.post("/products/sync-product-images", body),
  batchSyncLingxingImagesStatus: () =>
    apiClient.get("/products/sync-product-images/status"),
  getImportRecordStatus: (recordId: number) =>
    apiClient.get(`/products/import-records/${recordId}/status`),
  getIncompleteList: (params: {
    page?: number;
    page_size?: number;
    issue?: string;
    keyword?: string;
  }) => apiClient.get("/products/incomplete-list", { params }),
  batchUpdateMissing: (items: any[]) =>
    apiClient.post("/products/batch-update-missing", { items }),
  exportProducts: (params?: {
    search?: string;
    product_type?: string[];
    product_attribute?: string;
    status?: string;
  }) =>
    apiClient.get("/products/export", {
      params,
      paramsSerializer: (params) => {
        const items: string[] = [];
        Object.entries(params).forEach(([key, value]) => {
          if (Array.isArray(value)) {
            value.forEach((v) => items.push(`${key}=${encodeURIComponent(v)}`));
          } else if (value !== undefined && value !== null) {
            items.push(`${key}=${encodeURIComponent(String(value))}`);
          }
        });
        return items.join("&");
      },
      responseType: "blob",
    }),
  batchDelete: (ids: number[]) =>
    apiClient.post("/products/batch-delete", { ids }),
  batchBindAccessory: (data: {
    finished_product_ids: number[];
    accessory_ids: number[];
    quantity?: number;
  }) => apiClient.post("/products/batch-bind-accessory", data),
  getImportRecords: (params?: {
    status?: string;
    created_by?: string;
    start_date?: string;
    end_date?: string;
    page?: number;
    page_size?: number;
  }) => apiClient.get("/products/import-records", { params }),
  getImportRecordPreviewData: (id: number) =>
    apiClient.get(`/products/import-records/${id}/preview-data`),
  getImportRecordDetail: (id: number) =>
    apiClient.get(`/products/import-records/${id}`),
};

// ========== Upload API (火山引擎 TOS) ==========
type OnUploadProgress = (percent: number) => void;

const progressHandler =
  (onProgress?: OnUploadProgress) =>
  (e: { loaded: number; total?: number }): void => {
    if (onProgress && e.total) {
      onProgress(Math.min(100, Math.round((e.loaded / e.total) * 100)));
    }
  };

export const uploadApi = {
  uploadImage: (
    file: File,
    customName?: string,
    subdir?: string,
    onProgress?: OnUploadProgress,
  ) => {
    const formData = new FormData();
    formData.append("file", file);
    if (customName) formData.append("custom_name", customName);
    if (subdir) formData.append("subdir", subdir);
    return apiClient.post("/upload/image", formData, {
      headers: { "Content-Type": "multipart/form-data" },
      timeout: 60000,
      onUploadProgress: progressHandler(onProgress),
    });
  },
  uploadVideo: (file: File, customName?: string, onProgress?: OnUploadProgress) => {
    const formData = new FormData();
    formData.append("file", file);
    if (customName) formData.append("custom_name", customName);
    return apiClient.post("/upload/video", formData, {
      headers: { "Content-Type": "multipart/form-data" },
      timeout: 300000,
      onUploadProgress: progressHandler(onProgress),
    });
  },
  deleteFile: (fileUrl: string) =>
    apiClient.post("/upload/delete", { file_url: fileUrl }),
};

// ========== Inventory Count API ==========
export const inventoryCountApi = {
  downloadTemplate: () =>
    apiClient.get("/inventory-count/template", { responseType: "blob" }),
  upload: (file: File) => {
    const formData = new FormData();
    formData.append("file", file);
    return apiClient.post("/inventory-count/upload", formData, {
      headers: { "Content-Type": "multipart/form-data" },
    });
  },
  confirm: (data: { items: any[] }) =>
    apiClient.post("/inventory-count/confirm", data),
  getUnallocated: () => apiClient.get("/inventory-count/unallocated"),
  getRelatedProducts: (name: string) =>
    apiClient.get("/inventory-count/related-products", { params: { name } }),
  allocate: (itemId: number, allocations: { product_id: number; quantity: number }[]) =>
    apiClient.post(`/inventory-count/unallocated/${itemId}/allocate`, { allocations }),
  deleteUnallocated: (itemId: number) =>
    apiClient.delete(`/inventory-count/unallocated/${itemId}`),
};

// ========== Admin Robot API（行政机器人） ==========
export const adminRobotApi = {
  getTree: () => apiClient.get("/admin-robot/tree"),
  createItem: (data: { category: string; item_group?: string; title: string; note?: string; assignee?: string }) =>
    apiClient.post("/admin-robot/items", data),
  updateItem: (id: number, data: { title?: string; note?: string; assignee?: string; status?: string }) =>
    apiClient.patch(`/admin-robot/items/${id}`, data),
  deleteItem: (id: number) => apiClient.delete(`/admin-robot/items/${id}`),
};

// ========== 通知中心机器人 API ==========
export const notifyApi = {
  listBots: () => apiClient.get("/notify-bots/bots"),
  createBot: (data: { name: string; platform: string; webhook_url: string; secret?: string; remark?: string; enabled?: boolean }) =>
    apiClient.post("/notify-bots/bots", data),
  updateBot: (id: number, data: { name: string; platform: string; webhook_url: string; secret?: string; remark?: string; enabled?: boolean }) =>
    apiClient.put(`/notify-bots/bots/${id}`, data),
  deleteBot: (id: number) => apiClient.delete(`/notify-bots/bots/${id}`),
  testBot: (id: number) => apiClient.post(`/notify-bots/bots/${id}/test`),
  listTemplates: () => apiClient.get("/notify-bots/templates"),
  createTemplate: (data: { name: string; content: string }) => apiClient.post("/notify-bots/templates", data),
  updateTemplate: (id: number, data: { name: string; content: string }) => apiClient.put(`/notify-bots/templates/${id}`, data),
  deleteTemplate: (id: number) => apiClient.delete(`/notify-bots/templates/${id}`),
  listNodes: () => apiClient.get("/notify-bots/nodes"),
  createNode: (data: { name: string; start_date: string; end_date: string; template_id?: number | null; overrides?: Record<string, string>; enabled?: boolean; send_day?: string | null; send_time?: string }) =>
    apiClient.post("/notify-bots/nodes", data),
  updateNode: (id: number, data: { name: string; start_date: string; end_date: string; template_id?: number | null; overrides?: Record<string, string>; enabled?: boolean; send_day?: string | null; send_time?: string }) =>
    apiClient.put(`/notify-bots/nodes/${id}`, data),
  deleteNode: (id: number) => apiClient.delete(`/notify-bots/nodes/${id}`),
  confirmNode: (id: number) => apiClient.post(`/notify-bots/nodes/${id}/confirm`),
  preview: () => apiClient.get("/notify-bots/preview"),
  sendNodeNow: (id: number) => apiClient.post(`/notify-bots/nodes/${id}/send`),
  customSend: (data: { bot_ids: number[]; title?: string; content: string; content_type?: "text" | "html"; at_all?: Record<string, boolean> }) => apiClient.post("/notify-bots/custom-send", data),
  listLogs: () => apiClient.get("/notify-bots/logs"),
  // 机器人飞书通知中心（应用私聊）
  dmConfig: () => apiClient.get("/notify-bots/feishu-dm/config"),
  dmTest: (appConfigId?: number) =>
    apiClient.post("/notify-bots/feishu-dm/test", null, { params: appConfigId ? { app_config_id: appConfigId } : {} }),
  // 页面可配置的飞书自建应用（类似放假通知的群机器人配置）
  dmApps: () => apiClient.get("/notify-bots/feishu-dm/apps"),
  dmCreateApp: (data: DmAppInput) => apiClient.post("/notify-bots/feishu-dm/apps", data),
  dmUpdateApp: (id: number, data: DmAppInput) => apiClient.put(`/notify-bots/feishu-dm/apps/${id}`, data),
  dmDeleteApp: (id: number) => apiClient.delete(`/notify-bots/feishu-dm/apps/${id}`),
  dmTestApp: (id: number) => apiClient.post(`/notify-bots/feishu-dm/apps/${id}/test`),
  dmImportEnvApp: () => apiClient.post("/notify-bots/feishu-dm/apps/import-env"),
  dmOaUsers: () => apiClient.get("/notify-bots/feishu-dm/oa-users"),
  dmContacts: () => apiClient.get("/notify-bots/feishu-dm/contacts"),
  dmCreateContact: (data: DmContactInput) => apiClient.post("/notify-bots/feishu-dm/contacts", data),
  dmUpdateContact: (id: number, data: DmContactInput) => apiClient.put(`/notify-bots/feishu-dm/contacts/${id}`, data),
  dmDeleteContact: (id: number) => apiClient.delete(`/notify-bots/feishu-dm/contacts/${id}`),
  dmResolve: (data: { mobile?: string; email?: string }) => apiClient.post("/notify-bots/feishu-dm/resolve", data),
  dmSend: (data: { contact_ids?: number[]; oa_user_ids?: number[]; text: string; title?: string; scene?: string; app_config_id?: number }) =>
    apiClient.post("/notify-bots/feishu-dm/send", data),
  dmLogs: (scene?: string) => apiClient.get("/notify-bots/feishu-dm/logs", { params: scene ? { scene } : {} }),
};

/** 机器人飞书通知中心 - 飞书应用编辑入参（secret 编辑时留空表示不修改） */
export interface DmAppInput {
  name: string;
  app_id: string;
  app_secret?: string;
  enabled?: boolean;
  is_default?: boolean;
  remark?: string;
}

/** 机器人飞书通知中心 - 联系人编辑入参 */
export interface DmContactInput {
  name: string;
  oa_user_id?: number | null;
  receive_id_type?: "open_id" | "user_id" | "union_id" | "email";
  receive_id?: string;
  open_id?: string;
  email?: string;
  mobile?: string;
  remark?: string;
  enabled?: boolean;
}

// ========== OA 独立系统 API ==========
export const oaApi = {
  getSummary: () => apiClient.get("/oa/summary"),
  // 员工档案：导入员工信息表 / 全员档案 / 我的档案
  staffImport: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return apiClient.post("/oa-extra/staff/import", fd, { headers: { "Content-Type": "multipart/form-data" } });
  },
  staffProfiles: () => apiClient.get("/oa-extra/staff/list"),
  // 从紫鸟终端/账号花名册多维表「填写人」同步飞书 ID 回填花名册
  staffSyncFeishuId: (data?: { user_id_type?: "open_id" | "union_id" | "user_id"; dry_run?: boolean }) =>
    apiClient.post("/oa-extra/staff/sync-feishu-id", data || {}),
  staffExport: () => apiClient.get("/oa-extra/staff/export", { responseType: "blob" }),
  staffProfileUpdate: (data: Record<string, string>) =>
    apiClient.post("/oa-extra/staff/profile-update", data),
  myStaffProfile: () => apiClient.get("/oa-extra/staff/me"),
  // 工作台模块可见性配置（部门×角色）
  getModulePerms: () => apiClient.get("/oa-extra/module-perms"),
  saveModulePerms: (items: { department_id: number; role_id: number; modules: string[] }[]) =>
    apiClient.post("/oa-extra/module-perms", { items }),
  // 招聘简历：按候选人ID/姓名取简历URL；我的简历（个人中心）
  getResume: (params: { candidate_id?: number; name?: string }) =>
    apiClient.get("/oa-extra/staff/resume", { params }),
  myResume: () => apiClient.get("/oa-extra/staff/resume-me"),
  // 公告
  listAnnouncements: () => apiClient.get("/oa/announcements"),
  createAnnouncement: (data: { title: string; content?: string; level?: string }) =>
    apiClient.post("/oa/announcements", data),
  deleteAnnouncement: (id: number) => apiClient.delete(`/oa/announcements/${id}`),
  // 请假
  listLeaves: (scope: "mine" | "all" = "mine") =>
    apiClient.get("/oa/leaves", { params: { scope } }),
  createLeave: (data: {
    leave_type: string; start_date: string; end_date: string; reason?: string;
    duration?: number; unit?: string; start_at?: string; end_at?: string;
  }) => apiClient.post("/oa/leaves", data),
  reviewLeave: (id: number, data: { status: "已通过" | "已驳回"; approve_note?: string }) =>
    apiClient.patch(`/oa/leaves/${id}`, data),
  deleteLeave: (id: number) => apiClient.delete(`/oa/leaves/${id}`),
  // 耗材领用
  listSupplies: () => apiClient.get("/oa/supplies"),
  createSupply: (data: { item_name: string; quantity: number; note?: string; is_borrow?: boolean; expected_return_date?: string }) =>
    apiClient.post("/oa/supplies", data),
  deleteSupply: (id: number) => apiClient.delete(`/oa/supplies/${id}`),
  reviewSupply: (id: number, data: { status: string; note?: string }) => apiClient.patch(`/oa/supplies/${id}/review`, data),
  listSupplyBorrowings: (scope: "mine" | "all" = "mine") =>
    apiClient.get("/oa/supplies/borrowings", { params: { scope } }),
  createSupplyBorrowing: (data: { item_name: string; quantity: number; borrower_username: string; note?: string; expected_return_date?: string }) =>
    apiClient.post("/oa/supplies/borrowings", data),
  returnSupply: (id: number, return_note?: string) =>
    apiClient.post(`/oa/supplies/${id}/return`, { return_note: return_note || "" }),
  // 行政资料库
  listAdminDocs: () => apiClient.get("/oa/admin/docs"),
  uploadAdminDoc: (file: File | null, data: { category: string; title: string; note?: string; sourceDocId?: number }) => {
    const fd = new FormData();
    if (file) fd.append("file", file);
    if (data.sourceDocId) fd.append("source_doc_id", String(data.sourceDocId));
    fd.append("category", data.category);
    fd.append("title", data.title);
    fd.append("note", data.note || "");
    return apiClient.post("/oa/admin/docs", fd, { headers: { "Content-Type": "multipart/form-data" } });
  },
  setAdminDocStatus: (id: number, status: string) => apiClient.patch(`/oa/admin/docs/${id}/status`, { status }),
  deleteAdminDoc: (id: number) => apiClient.delete(`/oa/admin/docs/${id}`),
  listDocCategories: () => apiClient.get("/oa/admin/docs/categories"),
  createDocCategory: (name: string) => apiClient.post("/oa/admin/docs/categories", { name }),
  deleteDocCategory: (id: number) => apiClient.delete(`/oa/admin/docs/categories/${id}`),
  // 验证码中心
  listSms: (params?: { keyword?: string; only_unread?: boolean }) =>
    apiClient.get("/oa/sms", { params }),
  markSmsRead: (id: number) => apiClient.patch(`/oa/sms/${id}/read`),
  confirmSms: (id: number) => apiClient.patch(`/oa/sms/${id}/confirm`),
  markAllSmsRead: () => apiClient.post("/oa/sms/read-all"),
  deleteSms: (id: number) => apiClient.delete(`/oa/sms/${id}`),
  // 短信转发器配置（多手机号，URL 前端自定义）
  listSmsForwarders: () => apiClient.get("/oa/sms/forwarders"),
  createSmsForwarder: (data: { name: string; phone?: string; token?: string; remark?: string; enabled?: boolean }) =>
    apiClient.post("/oa/sms/forwarders", data),
  updateSmsForwarder: (id: number, data: { name: string; phone?: string; token?: string; remark?: string; enabled?: boolean }) =>
    apiClient.patch(`/oa/sms/forwarders/${id}`, data),
  deleteSmsForwarder: (id: number) => apiClient.delete(`/oa/sms/forwarders/${id}`),
  // 会议室预约
  listMeetingRooms: () => apiClient.get("/oa/meeting/rooms"),
  createMeetingRoom: (data: { name: string; capacity?: number; location?: string; equipment?: string; owner?: string; owner_name?: string; remark?: string; enabled?: boolean }) =>
    apiClient.post("/oa/meeting/rooms", data),
  updateMeetingRoom: (id: number, data: { name: string; capacity?: number; location?: string; equipment?: string; owner?: string; owner_name?: string; remark?: string; enabled?: boolean }) =>
    apiClient.patch(`/oa/meeting/rooms/${id}`, data),
  deleteMeetingRoom: (id: number) => apiClient.delete(`/oa/meeting/rooms/${id}`),
  listMeetingBookings: (date: string) => apiClient.get("/oa/meeting/bookings", { params: { date } }),
  createMeetingBooking: (data: { room_id: number; title: string; start_time: string; end_time: string; participants?: string; note?: string; force?: boolean }) =>
    apiClient.post("/oa/meeting/bookings", data),
  cancelMeetingBooking: (id: number) => apiClient.patch(`/oa/meeting/bookings/${id}/cancel`),
  // 客人接待
  listGuestVisits: () => apiClient.get("/oa/guest/visits"),
  createGuestVisit: (data: {
    guest_name: string; guest_company?: string; arrive_time: string; place?: string;
    receptionist?: string; receptionist_name?: string; note?: string;
    tasks?: { assignee?: string; assignee_name?: string; content: string }[];
  }) => apiClient.post("/oa/guest/visits", data),
  updateGuestVisit: (id: number, data: {
    guest_name: string; guest_company?: string; arrive_time: string; place?: string;
    receptionist?: string; receptionist_name?: string; note?: string;
    tasks?: { assignee?: string; assignee_name?: string; content: string }[];
  }) => apiClient.patch(`/oa/guest/visits/${id}`, data),
  setGuestVisitStatus: (id: number, status: string) => apiClient.patch(`/oa/guest/visits/${id}/status`, { status }),
  deleteGuestVisit: (id: number) => apiClient.delete(`/oa/guest/visits/${id}`),
  doneGuestTask: (id: number) => apiClient.patch(`/oa/guest/tasks/${id}/done`),
  addGuestTask: (visitId: number, data: { assignee?: string; assignee_name?: string; content: string }) =>
    apiClient.post(`/oa/guest/visits/${visitId}/tasks`, data),
  listSmsBindings: () => apiClient.get("/oa/sms/bindings"),
  bindPhone: (data: { phone: string; username?: string }) =>
    apiClient.post("/oa/sms/bindings", data),
  unbindPhone: (id: number) => apiClient.delete(`/oa/sms/bindings/${id}`),
  // OA 招聘（招聘岗位 + 面试）
  listRecruit: () => apiClient.get("/oa/recruit"),
  createPosition: (data: {
    position_name: string;
    requirement?: string;
    salary?: string;
    department?: string | null;
    status?: string;
    candidates?: { name: string; resume_url?: string | null }[];
  }) => apiClient.post("/oa/recruit", data),
  updatePosition: (id: number, data: Record<string, any>) => apiClient.patch(`/oa/recruit/${id}`, data),
  replaceCandidates: (positionId: number, candidates: { name: string; resume_url?: string | null }[]) =>
    apiClient.put(`/oa/recruit/${positionId}/candidates`, { candidates }),
  deletePosition: (id: number) => apiClient.delete(`/oa/recruit/${id}`),
  createInterview: (positionId: number, data: { round: number; result?: string; situation?: string }) =>
    apiClient.post(`/oa/recruit/${positionId}/interviews`, data),
  updateInterview: (id: number, data: { result?: string; situation?: string; interview_time?: string; interviewer?: string }) =>
    apiClient.patch(`/oa/recruit/interviews/${id}`, data),
  deleteInterview: (id: number) => apiClient.delete(`/oa/recruit/interviews/${id}`),
  uploadResume: (file: File, onProgress?: (percent: number) => void) => {
    const fd = new FormData();
    fd.append("file", file);
    return apiClient.post("/oa/recruit/resume", fd, {
      headers: { "Content-Type": "multipart/form-data" },
      timeout: 180000,
      onUploadProgress: (e: any) => {
        if (onProgress && e?.total) {
          onProgress(Math.min(99, Math.round((e.loaded / e.total) * 100)));
        }
      },
    });
  },
  // OA 背景调查 / 入职
  listBackgroundChecks: () => apiClient.get("/oa/background-checks"),
  updateBackgroundCheck: (id: number, data: { job_performance?: string; resignation_match?: string; resignation_remark?: string; previous_salary?: string }) =>
    apiClient.patch(`/oa/background-checks/${id}`, data),
  passBackgroundCheck: (id: number) => apiClient.post(`/oa/background-checks/${id}/pass`),
  deleteBackgroundCheck: (id: number) => apiClient.delete(`/oa/background-checks/${id}`),
  listOnboardings: () => apiClient.get("/oa/onboardings"),
  updateOnboarding: (id: number, data: Record<string, string>) =>
    apiClient.patch(`/oa/onboardings/${id}`, data),
  deleteOnboarding: (id: number) => apiClient.delete(`/oa/onboardings/${id}`),
  // 离职通知链路（主管申请 → 管理员；基层 → 主管）
  offboardNotices: () => apiClient.get("/oa/offboard/notices"),
  offboardApply: (data: { reason: string; assignee?: string; note?: string; attachment_url?: string; attachment_name?: string }) =>
    apiClient.post("/oa/offboard/apply", data),
  offboardRetain: (id: number) => apiClient.post(`/oa/offboard/retain/${id}`),
  offboardIgnore: (id: number) => apiClient.post(`/oa/offboard/ignore/${id}`),
  offboardConfirm: (data: { username: string }) => apiClient.post("/oa/offboard/confirm", data),
  // 请假时长扩展与年假额度
  listLeaveExt: () => apiClient.get("/oa/leave-ext/list"),
  saveLeaveExt: (data: { leave_id: number; duration: number; unit?: string; start_at?: string; end_at?: string }) =>
    apiClient.post("/oa/leave-ext", data),
  getLeaveQuota: () => apiClient.get("/oa/leave-quota"),
  setLeaveQuota: (data: { username: string; annual_days: number }) => apiClient.post("/oa/leave-quota", data),
  // 请假扩展：事假附件 / 主管代请
  saveLeaveAttachments: (data: { leave_id: number; attachments: string[] }) =>
    apiClient.post("/oa-extra/leave/attachments", data),
  leaveAttachmentsMap: (ids: number[]) =>
    apiClient.get("/oa-extra/leave/attachments-map", { params: { ids: ids.join(",") } }),
  proxyCreateLeave: (data: { items: { username: string; nickname?: string; leave_type?: string; reason?: string; start_at: string; end_at: string }[] }) =>
    apiClient.post("/oa-extra/leave/proxy", data),
  // 调休日期（休息日/放假节点上班自动累计，与年假额度对应展示）
  compDays: (username?: string) => apiClient.get("/oa-extra/leave/comp-days", { params: username ? { username } : {} }),
  // 调休请假联动：审批通过扣调休、驳回/删除恢复
  syncCompLeave: (data: { leave_id: number; status: string; days?: number }) =>
    apiClient.post("/oa-extra/leave/comp-leave-sync", data),
  // 考勤 Excel 导入（飞书考勤结果统计-考勤详情表）
  attendanceImport: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return apiClient.post("/oa-extra/leave/attendance/import", fd, {
      headers: { "Content-Type": "multipart/form-data" },
    });
  },
  // 加班计算与角色加班费设置（考勤签退派生）
  getOvertimeSettings: () =>
    apiClient.get("/oa-extra/leave/overtime-settings"),
  saveOvertimeSettings: (data: {
    off_work_time: string;
    grace_minutes: number;
    rounding: string;
    count_rest_day: boolean;
    ot_offset_leave: boolean;
    ot_offset_leave_types: string[];
    rules: { role_id: number; eligible: boolean; hourly_rate: number | null }[];
  }) => apiClient.put("/oa-extra/leave/overtime-settings", data),
  exportOvertimeAttendance: (params: {
    month?: string;
    start_date?: string;
    end_date?: string;
    user_id?: number;
  }) =>
    apiClient.get("/oa-extra/leave/attendance/export-overtime", {
      params,
      responseType: "blob",
    }),
  // 加班
  listOvertimes: (scope: "mine" | "all" = "mine") =>
    apiClient.get("/oa/overtimes", { params: { scope } }),
  createOvertime: (data: Record<string, any>) => apiClient.post("/oa/overtimes", data),
  reviewOvertime: (id: number, data: { status: "已通过" | "已驳回"; approve_note?: string }) =>
    apiClient.post(`/oa/overtimes/${id}/review`, data),
  // 报销
  listReimbursements: (scope: "mine" | "all" = "mine") =>
    apiClient.get("/oa/reimbursements", { params: { scope } }),
  createReimbursement: (data: Record<string, any>) => apiClient.post("/oa/reimbursements", data),
  updateReimbursement: (id: number, data: Record<string, any>) => apiClient.put(`/oa/reimbursements/${id}`, data),
  reviewReimbursement: (id: number, data: { status: "已通过" | "已驳回"; approve_note?: string }) =>
    apiClient.post(`/oa/reimbursements/${id}/review`, data),
  // 岗位招新申请
  listHiringRequests: (scope: "mine" | "all" = "mine") =>
    apiClient.get("/oa/hiring-requests", { params: { scope } }),
  createHiringRequest: (data: Record<string, any>) => apiClient.post("/oa/hiring-requests", data),
  updateHiringRequest: (id: number, data: Record<string, any>) => apiClient.put(`/oa/hiring-requests/${id}`, data),
  reviewHiringRequest: (id: number, data: { status: "已通过" | "已驳回"; approve_note?: string }) =>
    apiClient.post(`/oa/hiring-requests/${id}/review`, data),
  hiringNotices: () => apiClient.get("/oa/hiring-requests/notices"),
  readHiringNotice: (id: number) => apiClient.post(`/oa/hiring-requests/notices/${id}/read`),
  // 下午茶：菜单与点单
  loadTeaMenus: () => apiClient.get("/oa/tea-menus"),
  refreshTeaMenus: () => apiClient.post("/oa/tea-menus/refresh"),
  syncMeituanTeaMenu: (data: Record<string, any>) => apiClient.post("/oa/tea-menus/sync-meituan", data),
  discoverTeaBrandShop: (data: Record<string, any>) => apiClient.post("/oa/tea-menus/shops/discover", data),
  listTeaBrandShops: () => apiClient.get("/oa/tea-menus/shops"),
  importTeaMenu: (data: { brand: string; url?: string; raw?: string; items?: { name: string; price: number; description?: string }[] }) =>
    apiClient.post("/oa/tea-menus/import", data),
  importTeaMenuSmart: (data: { brand: string; url_list: string }) =>
    apiClient.post("/oa/tea-menus/import-smart", data),
  listTeaOrders: (scope: "mine" | "all" = "mine", date?: string) =>
    apiClient.get("/oa/tea-orders", { params: { scope, date: date || undefined } }),
  getTeaOverview: (date: string, includeSystem = false) =>
    apiClient.get("/oa/tea-orders/overview", {
      params: { date, include_system: includeSystem ? 1 : 0 },
    }),
  submitTeaOrder: (data: Record<string, any>) => apiClient.post("/oa/tea-orders", data),
  cancelTeaOrder: (id: number) => apiClient.post(`/oa/tea-orders/${id}/cancel`),
  finishTeaOrder: (id: number) => apiClient.post(`/oa/tea-orders/${id}/finish`),
  // 下午茶统一下单批次（财务审批后推送美团）
  listTeaOrderBatches: (date: string) => apiClient.get("/oa/tea-order-batches", { params: { date } }),
  previewTeaOrderBatch: (data: { date: string; brand: string }) => apiClient.post("/oa/tea-order-batches/preview", data),
  submitTeaBatchApproval: (id: number) => apiClient.post(`/oa/tea-order-batches/${id}/submit-approval`),
  withdrawTeaBatchApproval: (id: number) => apiClient.post(`/oa/tea-order-batches/${id}/withdraw-approval`, {}),
  reviewTeaBatch: (id: number, data: { status: "已通过" | "已驳回"; note?: string }) => apiClient.post(`/oa/tea-order-batches/${id}/review`, data),
  pushTeaBatchMeituan: (id: number) => apiClient.post(`/oa/tea-order-batches/${id}/push-meituan`),
  getTeaBatchPayLink: (id: number) => apiClient.post(`/oa/tea-order-batches/${id}/pay-link`),
  confirmTeaBatchPaid: (id: number, data?: { paid_amount?: number }) => apiClient.post(`/oa/tea-order-batches/${id}/confirm-paid`, data || {}),
  cancelTeaBatch: (id: number) => apiClient.post(`/oa/tea-order-batches/${id}/cancel`),
  // 美团账号设置与自动登录
  getMeituanAccount: () => apiClient.get("/oa/tea-menus/meituan-account"),
  saveMeituanAccount: (data: Record<string, any>) => apiClient.put("/oa/tea-menus/meituan-account", data),
  loginMeituanAccount: () => apiClient.post("/oa/tea-menus/meituan-account/login", {}, { timeout: 240000 }),
};

// ========== OA 候选人池 / 社保 ==========
export const candidateApi = {
  pool: () => apiClient.get("/oa/candidates/pool"),
  setResult: (id: number, result: string) => apiClient.patch(`/oa/candidates/${id}/result`, { result }),
  registerOnboarding: (id: number) => apiClient.post(`/oa/onboardings/${id}/register`),
  deleteCandidates: (ids: number[]) => apiClient.post("/oa/recruit/candidates/delete", { ids }),
};

export const socialSecurityApi = {
  list: (month?: string) => apiClient.get("/oa/social-security", { params: month ? { month } : undefined }),
  save: (data: { month: string; items: any[]; submit_approval?: boolean }) => apiClient.post("/oa/social-security", data),
};

export const socialPriceApi = {
  get: () => apiClient.get("/oa/social-price"),
  readChanges: () => apiClient.post("/oa/social-price/changes/read"),
};

// ========== 团建活动报名 ==========
export const teamBuildingApi = {
  list: () => apiClient.get("/oa/team-building"),
  create: (data: Record<string, unknown>) => apiClient.post("/oa/team-building", data),
  update: (id: number, data: Record<string, unknown>) => apiClient.put(`/oa/team-building/${id}`, data),
  saveExpense: (id: number, data: { items: { name: string; amount: number }[]; attachments: { name: string; url: string }[] }) =>
    apiClient.post(`/oa/team-building/${id}/expense`, data),
  createBill: (id: number) => apiClient.post(`/oa/team-building/${id}/bill`),
  review: (id: number, data: { status: string; note?: string }) => apiClient.post(`/oa/team-building/${id}/review`, data),
  signup: (id: number) => apiClient.post(`/oa/team-building/${id}/signup`),
  setStatus: (id: number, data: { status: string; actual_cost?: number; photo_url?: string }) =>
    apiClient.post(`/oa/team-building/${id}/status`, data),
  remove: (id: number) => apiClient.delete(`/oa/team-building/${id}`),
};

// ========== 公司聚餐申请审批 ==========
export const dinnerApi = {
  list: (scope?: string) => apiClient.get("/oa/dinner", { params: scope ? { scope } : undefined }),
  create: (data: Record<string, unknown>) => apiClient.post("/oa/dinner", data),
  review: (id: number, data: { status: string; note?: string }) => apiClient.post(`/oa/dinner/${id}/review`, data),
  withdraw: (id: number) => apiClient.post(`/oa/dinner/${id}/withdraw`),
  reimburse: (id: number, data?: Record<string, unknown>) => apiClient.post(`/oa/dinner/${id}/reimburse`, data || {}),
};

// ========== Store Groups API ==========
export const storeGroupsApi = {
  getList: () => apiClient.get("/store-groups/"),
  getTree: () => apiClient.get("/store-groups/tree"),
  getMyGroup: () => apiClient.get("/store-groups/my-group"),
  getGroupStores: (groupId: number) =>
    apiClient.get(`/store-groups/${groupId}/stores`),
  create: (data: { name: string; description?: string }) =>
    apiClient.post("/store-groups/", data),
  update: (id: number, data: { name?: string; description?: string }) =>
    apiClient.put(`/store-groups/${id}`, data),
  delete: (id: number) => apiClient.delete(`/store-groups/${id}`),
  batchAddStores: (groupId: number, storeIds: number[]) =>
    apiClient.post(`/store-groups/${groupId}/stores`, { store_ids: storeIds }),
  removeStore: (groupId: number, storeId: number) =>
    apiClient.delete(`/store-groups/${groupId}/stores/${storeId}`),
  // 店铺分组人员管理
  getMembers: (groupId: number) =>
    apiClient.get(`/store-groups/${groupId}/members`),
  setMembers: (groupId: number, data: { user_ids: number[] }) =>
    apiClient.put(`/store-groups/${groupId}/members`, data),
  getPlatformOwners: () => apiClient.get("/store-groups/platform-owners"),
};

// ========== Tenants API ==========
export const tenantsApi = {
  getList: () => apiClient.get("/tenants/"),
  getById: (id: number) => apiClient.get(`/tenants/${id}`),
  create: (data: { name: string; code: string; status?: string }) =>
    apiClient.post("/tenants/", data),
  update: (
    id: number,
    data: {
      name?: string;
      code?: string;
      status?: string;
    },
  ) => apiClient.put(`/tenants/${id}`, data),
  delete: (id: number) => apiClient.delete(`/tenants/${id}`),
  generateBindingCode: (id: number) =>
    apiClient.put(`/tenants/${id}/generate-binding-code`),
  bind: (binding_code: string) =>
    apiClient.post("/tenants/bind", { binding_code }),
};

// ========== Inbound Orders API ==========
export const inboundOrdersApi = {
  getList: (params?: {
    page?: number;
    page_size?: number;
    status?: string;
    inbound_type?: string;
    search?: string;
  }) => apiClient.get("/inbound-orders/", { params }),
  getPendingPurchaseItems: (productId: number) =>
    apiClient.get(`/inbound-orders/pending-purchase-items/${productId}`),
  create: (data: {
    order_number: string;
    inbound_type: string;
    purchase_order_id?: number;
    warehouse?: string;
    handler?: string;
    inbound_date?: string;
    notes?: string;
    items: {
      product_id: number;
      quantity: number;
      unit_price?: number;
      batch_number?: string;
      production_date?: string;
      expiry_date?: string;
      warehouse?: string;
      shelf_number?: string;
      notes?: string;
      purchase_order_item_id?: number;
    }[];
  }) => apiClient.post("/inbound-orders/", data),
  update: (
    id: number,
    data: {
      order_number?: string;
      inbound_type?: string;
      purchase_order_id?: number;
      warehouse?: string;
      handler?: string;
      inbound_date?: string;
      notes?: string;
    },
  ) => apiClient.put(`/inbound-orders/${id}`, data),
  confirm: (id: number) => apiClient.put(`/inbound-orders/${id}/confirm`),
  checkPurchaseDiff: (
    items: Array<{
      product_id: number;
      quantity: number;
      purchase_order_item_id?: number | null;
    }>,
  ) => apiClient.post("/inbound-orders/check-purchase-diff", items),
  notifyInboundDiff: (order_number: string, warnings: any[]) =>
    apiClient.post("/inbound-orders/notify-inbound-diff", {
      order_number,
      warnings,
    }),
  getPendingDiffItems: () =>
    apiClient.get("/inbound-orders/pending-diff-items"),
  resolveDiffs: (
    resolutions: Array<{ inbound_item_id: number; resolution: string }>,
  ) => apiClient.post("/inbound-orders/resolve-diffs", resolutions),
  delete: (id: number) => apiClient.delete(`/inbound-orders/${id}`),
  downloadTemplate: () =>
    apiClient.get(`/inbound-orders/template/download`, {
      responseType: "blob",
    }),
  uploadPreview: (file: File) => {
    const formData = new FormData();
    formData.append("file", file);
    return apiClient.post("/inbound-orders/upload/preview", formData, {
      headers: { "Content-Type": "multipart/form-data" },
    });
  },
};

// ========== Outbound Orders API ==========
export const outboundOrdersApi = {
  getList: (params?: {
    page?: number;
    page_size?: number;
    status?: string;
    outbound_type?: string;
    search?: string;
  }) => apiClient.get("/outbound-orders/", { params }),
  create: (data: {
    order_number: string;
    outbound_type: string;
    warehouse?: string;
    handler?: string;
    outbound_date?: string;
    notes?: string;
    logistics_company?: string;
    shipping_channel?: string;
    weight_kg?: number;
    box_count?: number;
    goods_location?: string;
    goods_images?: string[];
    items: {
      product_id: number;
      quantity: number;
      unit_price?: number;
      notes?: string;
    }[];
  }) => apiClient.post("/outbound-orders/", data),
  update: (
    id: number,
    data: {
      order_number?: string;
      outbound_type?: string;
      warehouse?: string;
      handler?: string;
      outbound_date?: string;
      notes?: string;
      logistics_company?: string;
      shipping_channel?: string;
      weight_kg?: number;
      box_count?: number;
      goods_location?: string;
      goods_images?: string[];
    },
  ) => apiClient.put(`/outbound-orders/${id}`, data),
  confirm: (id: number) => apiClient.put(`/outbound-orders/${id}/confirm`),
  delete: (id: number) => apiClient.delete(`/outbound-orders/${id}`),
  updateGoods: (
    id: number,
    data: { goods_location?: string; append_urls?: string[]; replace_urls?: string[] },
  ) => apiClient.put(`/outbound-orders/${id}/goods`, data),
  uploadAttachment: (id: number, taskType: "invoice" | "box_label", file: File) => {
    const formData = new FormData();
    formData.append("task_type", taskType);
    formData.append("file", file);
    return apiClient.post(`/outbound-orders/${id}/upload-attachment`, formData, {
      headers: { "Content-Type": "multipart/form-data" },
      timeout: 120000,
    });
  },
  deleteAttachment: (
    id: number,
    taskType: "invoice" | "box_label",
    url?: string,
  ) =>
    apiClient.post(`/outbound-orders/${id}/delete-attachment`, {
      task_type: taskType,
      url: url || null,
    }),
  triggerRpa: (id: number) => apiClient.post(`/outbound-orders/${id}/trigger-rpa`),
  downloadTemplate: () =>
    apiClient.get(`/outbound-orders/template/download`, {
      responseType: "blob",
    }),
  uploadPreview: (file: File) => {
    const formData = new FormData();
    formData.append("file", file);
    return apiClient.post("/outbound-orders/upload/preview", formData, {
      headers: { "Content-Type": "multipart/form-data" },
    });
  },
};

// ========== Purchase Orders API ==========
export const purchaseOrdersApi = {
  getList: (params?: {
    page?: number;
    page_size?: number;
    status?: string;
    supplier?: string;
    search?: string;
  }) => apiClient.get("/purchase-orders/", { params }),
  create: (data: {
    order_number: string;
    supplier?: string;
    contact_person?: string;
    contact_phone?: string;
    warehouse?: string;
    expected_date?: string;
    notes?: string;
    items: {
      product_id: number;
      quantity: number;
      unit_price?: number;
      notes?: string;
      store_group_id?: number | null;
    }[];
  }) => apiClient.post("/purchase-orders/", data),
  update: (
    id: number,
    data: {
      order_number?: string;
      supplier?: string;
      contact_person?: string;
      contact_phone?: string;
      warehouse?: string;
      expected_date?: string;
      notes?: string;
      status?: string;
      items?: {
        product_id: number;
        quantity: number;
        unit_price?: number;
        supplier?: string;
        notes?: string;
        store_group_id?: number | null;
      }[];
    },
  ) => apiClient.put(`/purchase-orders/${id}`, data),
  delete: (id: number) => apiClient.delete(`/purchase-orders/${id}`),
  cancelApproval: (id: number) =>
    apiClient.post(`/purchase-orders/${id}/cancel-approval`),
  downloadTemplate: () =>
    apiClient.get(`/purchase-orders/template/download`, {
      responseType: "blob",
    }),
  uploadPreview: (file: File) => {
    const formData = new FormData();
    formData.append("file", file);
    return apiClient.post("/purchase-orders/upload/preview", formData, {
      headers: { "Content-Type": "multipart/form-data" },
    });
  },
  exportOrders: (ids: number[]) =>
    apiClient.post(
      "/purchase-orders/export",
      { ids },
      { responseType: "blob" },
    ),
};

// ========== Inventory Batches API ==========
export const inventoryBatchesApi = {
  getProductBatches: (productId: number) =>
    apiClient.get(`/inventory-batches/product/${productId}`),
  getProductHistory: (productId: number) =>
    apiClient.get(`/inventory-batches/product/${productId}/history`),
  getReport: (params?: { page?: number; page_size?: number }) =>
    apiClient.get("/inventory-batches/report", { params }),
  updateShelfNumber: (batchId: number, shelfNumber: string) =>
    apiClient.put(`/inventory-batches/${batchId}/shelf-number`, {
      shelf_number: shelfNumber,
    }),
};

// ========== Operation Logs API ==========
export const operationLogsApi = {
  getList: (params?: {
    page?: number;
    page_size?: number;
    module?: string;
    action?: string;
    user_id?: number;
    target_id?: number;
    target_type?: string;
    start_date?: string;
    end_date?: string;
    search?: string;
  }) => apiClient.get("/operation-logs/", { params }),
  getUsers: () => apiClient.get("/operation-logs/users"),
  exportLogs: (params?: {
    module?: string;
    action?: string;
    user_id?: number;
    target_id?: number;
    target_type?: string;
    start_date?: string;
    end_date?: string;
    search?: string;
  }) => apiClient.get("/operation-logs/export", { params, responseType: "blob" }),
  getModules: () => apiClient.get("/operation-logs/modules"),
  getActions: (module?: string) =>
    apiClient.get("/operation-logs/actions", { params: module ? { module } : {} }),
};

// ========== Permissions API ==========
export const permissionsApi = {
  // 角色管理
  getRoles: () => apiClient.get("/permissions/roles"),
  createRole: (data: {
    name: string;
    code: string;
    description?: string;
    sort_order?: number;
  }) => apiClient.post("/permissions/roles", data),
  updateRole: (
    id: number,
    data: { name?: string; description?: string; sort_order?: number },
  ) => apiClient.put(`/permissions/roles/${id}`, data),
  deleteRole: (id: number) => apiClient.delete(`/permissions/roles/${id}`),
  copyRole: (roleId: number, data: { name: string; code: string; description?: string }) =>
    apiClient.post(`/permissions/roles/${roleId}/copy`, data),

  // 权限管理
  getPermissions: (type?: string) =>
    apiClient.get("/permissions/permissions", { params: { type } }),

  // 角色权限
  getRolePermissions: (roleId: number) =>
    apiClient.get(`/permissions/roles/${roleId}/permissions`),
  updateRolePermissions: (roleId: number, permissionIds: number[]) =>
    apiClient.put(`/permissions/roles/${roleId}/permissions`, {
      permission_ids: permissionIds,
    }),

  // 角色用户
  getRoleUsers: (roleId: number) =>
    apiClient.get(`/permissions/roles/${roleId}/users`),
  updateRoleUsers: (roleId: number, userIds: number[]) =>
    apiClient.put(`/permissions/roles/${roleId}/users`, { user_ids: userIds }),

  // 用户管理
  getAllUsers: () => apiClient.get("/permissions/users"),

  // 当前用户权限
  getMyPermissions: () => apiClient.get("/permissions/my-permissions"),

  // 初始化默认权限
  initDefaultPermissions: () =>
    apiClient.post("/permissions/init-default-permissions"),

  // 补充缺失权限
  addMissingPermissions: () =>
    apiClient.post("/permissions/add-missing-permissions"),
};

// ========== Stock Transfer API ==========
export const stockTransfersApi = {
  getList: (params?: {
    page?: number;
    page_size?: number;
    status?: string;
    source_warehouse?: string;
    search?: string;
    start_date?: string;
    end_date?: string;
  }) => apiClient.get("/stock-transfers/", { params }),
  getDetail: (id: number) => apiClient.get(`/stock-transfers/${id}`),
  create: (data: {
    order_number: string;
    source_warehouse: string;
    target_warehouse: string;
    notes?: string;
    items: {
      product_id: number;
      batch_id?: number;
      batch_number?: string;
      shelf_number?: string;
      target_shelf_number?: string;
      quantity: number;
      unit_price?: number;
      notes?: string;
    }[];
  }) => apiClient.post("/stock-transfers/", data),
  update: (
    id: number,
    data: {
      order_number?: string;
      source_warehouse?: string;
      target_warehouse?: string;
      notes?: string;
    },
  ) => apiClient.put(`/stock-transfers/${id}`, data),
  confirm: (id: number) => apiClient.put(`/stock-transfers/${id}/confirm`),
  delete: (id: number) => apiClient.delete(`/stock-transfers/${id}`),
  getWarehouses: () => apiClient.get("/stock-transfers/warehouses/list"),
  getProductsByWarehouse: (warehouse: string) =>
    apiClient.get("/stock-transfers/products/by-warehouse", {
      params: { warehouse },
    }),
};

export const warehousesApi = {
  getList: (params?: {
    search?: string;
    status?: string;
    page?: number;
    page_size?: number;
  }) => apiClient.get("/warehouses/", { params }),
  create: (data: {
    name: string;
    code?: string;
    address?: string;
    contact_person?: string;
    contact_phone?: string;
    notes?: string;
  }) => apiClient.post("/warehouses/", data),
  update: (
    id: number,
    data: {
      name?: string;
      code?: string;
      address?: string;
      contact_person?: string;
      contact_phone?: string;
      status?: string;
      notes?: string;
    },
  ) => apiClient.put(`/warehouses/${id}`, data),
  delete: (id: number) => apiClient.delete(`/warehouses/${id}`),
};

// ========== Emails API ==========
export const emailsApi = {
  getList: (params?: {
    page?: number;
    page_size?: number;
    buyer_mail_number_search?: string;
    store_name_search?: string;
    sort_by?: string;
    sort_order?: string;
  }) => {
    const filteredParams: any = {};
    if (params) {
      Object.entries(params).forEach(([key, value]) => {
        if (value !== undefined && value !== null && value !== "") {
          filteredParams[key] = value;
        }
      });
    }
    return apiClient.get("/emails/", { params: filteredParams });
  },
  getById: (id: string) => apiClient.get(`/emails/${id}`),
  updateFollowUp: (id: string, follow_up_status: number) =>
    apiClient.put(`/emails/${id}/follow-up`, { follow_up_status }),
  updateNeedReply: (id: string, need_reply: number, reply_text?: string) =>
    apiClient.put(`/emails/${id}/need-reply`, { need_reply, reply_text }),
  getStoreNames: () => apiClient.get("/emails/store-names"),
  getUnfollowedCount: () => apiClient.get("/emails/unfollowed-count"),
  aiReply: (id: string, requirements: string) =>
    apiClient.post(
      `/emails/${id}/ai-reply`,
      { requirements },
      { timeout: 180000 },
    ),
  batchUpdateFollowUp: (email_ids: string[], follow_up_status: number) =>
    apiClient.put("/emails/batch/follow-up", { email_ids, follow_up_status }),
  getDepartmentTodos: () => apiClient.get("/emails/department-todos"),
  reRunRobot: (id: string) => apiClient.post(`/emails/${id}/re-run`),
  translateText: (text: string, direction: "to_zh" | "to_en") =>
    apiClient.post("/emails/translate", { text, direction }, { timeout: 120000 }),
};

// ========== Business Settings API ==========
export interface FormulaWeight {
  period: string;
  label: string;
  weight: number;
}

export interface DailySalesConfig {
  type: string;
  weights: FormulaWeight[];
}

export interface BusinessSetting {
  id: number;
  setting_type: string;
  setting_name: string;
  formula_config: DailySalesConfig;
  is_active: number;
}

export const businessSettingsApi = {
  getSetting: (settingType: string) =>
    apiClient.get<BusinessSetting>(`/business-settings/${settingType}`),

  listSettings: () => apiClient.get<BusinessSetting[]>("/business-settings/"),

  updateSetting: (
    settingType: string,
    data: { formula_config: DailySalesConfig; is_active?: number },
  ) =>
    apiClient.put<BusinessSetting>(`/business-settings/${settingType}`, data),

  resetSetting: (settingType: string) =>
    apiClient.post<BusinessSetting>(`/business-settings/reset/${settingType}`),
};

// ========== Forbidden Words API（违禁词库） ==========
export interface ForbiddenWordItem {
  id: number;
  main_word: string;
  applicable_sites: string[];
  applicable_positions: string[];
  recommended_action: string;
  replacement_suggestion: string;
  status: string;
  effective_time: string;
  expiration_time: string;
  created_by: string;
  updated_by: string;
  updated_at: string;
}

export interface ForbiddenWordPayload {
  main_word: string;
  applicable_sites: string[];
  applicable_positions: string[];
  recommended_action: string;
  replacement_suggestion?: string;
  status: string;
  effective_time?: string;
  expiration_time?: string;
}

export const forbiddenWordsApi = {
  getList: () => apiClient.get<{ success: boolean; data: ForbiddenWordItem[] }>("/forbidden-words"),
  create: (data: ForbiddenWordPayload) =>
    apiClient.post("/forbidden-words", data),
  update: (id: number, data: ForbiddenWordPayload) =>
    apiClient.put(`/forbidden-words/${id}`, data),
  setStatus: (id: number, status: string) =>
    apiClient.put(`/forbidden-words/${id}/status`, { status }),
  remove: (id: number) => apiClient.delete(`/forbidden-words/${id}`),
};

// ========== Listing Generation API ==========
export interface ListingGenerationRecord {
  id: number;
  product_asin: string;
  competitor_asins: string[];
  marketplace: string;
  mode: number; // 1=参考竞品写Listing 2=创建新品Listing
  prompt: string;
  images: string[];
  title: string;
  item_highlights: string;
  bullet_points: string;
  product_description: string;
  search_terms: string;
  subject_matter: string;
  translation: string;
  status: 'generating' | 'done' | 'failed';
  error_message: string;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface ListingGenerationPayload {
  product_asin: string;
  competitor_asins: string[];
  marketplace: string;
  product_details?: string;
  competitor_details?: string;
  extra_requirements?: string;
  mode?: number;
  prompt?: string;
  images?: string[];
  // 产品选择模式（mode=2 且 info_title/info_keywords 齐备时走信息生成链路）：
  // 标题既定不重写，关键词直接作为后台搜索词，AI只生成其余部分
  info_title?: string;
  info_keywords?: string;
  info_category?: string;
  info_seasonality?: string;
}

export const listingGenerationApi = {
  fetchAsins: (data: { asins: string[]; marketplace: string }) =>
    apiClient.post<{
      success: boolean;
      message?: string;
      data: Array<{
        asin: string;
        success: boolean;
        message: string;
        info: Record<string, any> | null;
        text: string;
      }>;
    }>("/listing-generation/fetch-asins", data),
  generateFromInfo: (data: { title: string; keywords: string; category: string; seasonality: string; competitors?: string; site?: string }) =>
    // 产品选择模式（不落库，同步返回）：供开发机器人添加新品 Listing 区域自动生成/刷新调用
    apiClient.post<{
      success: boolean;
      message?: string;
      data?: {
        item_highlights: string;
        bullet_points: string[];
        product_description: string;
        search_terms: string;
        subject_matter: string;
        forbidden_hits: string[];
      };
    }>("/listing-generation/generate-from-info", data, { timeout: 180000 }),
  generate: (data: ListingGenerationPayload) =>
    // 异步生成：后端立即返回生成中记录，AI生成由后台任务执行；超时放宽仅作兜底
    apiClient.post<{
      success: boolean;
      message?: string;
      data: {
        record: ListingGenerationRecord;
        bullet_list?: string[];
        forbidden_hits?: string[];
        translation?: string;
      };
    }>("/listing-generation/generate", data, { timeout: 600000 }),
  getList: (params?: { mode?: number; page?: number; page_size?: number }) =>
    // 分页可选：传page/page_size服务端分页并返回total；不传返回全量
    apiClient.get<{
      success: boolean;
      data: ListingGenerationRecord[];
      total?: number;
    }>("/listing-generation", { params }),
  getProductOptions: (params?: { keyword?: string; page?: number; page_size?: number }) =>
    // 产品选择弹窗：ad_product_info中英文标题与关键词均不为空的记录，支持产品中文名模糊搜索
    apiClient.get<{
      success: boolean;
      message?: string;
      data: {
        items: Array<{
          id: number;
          record_id: string;
          product_name_zh: string;
          title_en: string;
          keywords_en: string;
          category: string;
          seasonality: string;
          competitors: string;
        }>;
        total: number;
        page: number;
        page_size: number;
      };
    }>("/listing-generation/product-options", { params }),
  getDetail: (id: number) =>
    apiClient.get<{ success: boolean; data: ListingGenerationRecord }>(
      `/listing-generation/${id}`,
    ),
  remove: (id: number) => apiClient.delete(`/listing-generation/${id}`),
  optimizePrompt: (prompt: string, images?: string[]) =>
    // AI提示词优化（有图时结合图片识别分析，单次AI调用），放宽到3分钟
    apiClient.post<{
      success: boolean;
      message?: string;
      data: { prompt: string };
    }>(
      "/listing-generation/optimize-prompt",
      { prompt, images: images || [] },
      { timeout: 180000 },
    ),
  translate: (id: number) =>
    // 历史记录无翻译时后端调用AI生成（耗时较长），单独放宽到5分钟
    apiClient.post<{ success: boolean; message?: string; data: { translation: string } }>(
      `/listing-generation/${id}/translate`,
      {},
      { timeout: 300000 },
    ),
};

// ========== Product Bindings API ==========
export const productBindingsApi = {
  getByFinished: (productId: number) =>
    apiClient.get(`/product-bindings/by-finished/${productId}`),
  getByAccessory: (productId: number) =>
    apiClient.get(`/product-bindings/by-accessory/${productId}`),
  create: (data: {
    finished_product_id: number;
    accessory_product_id: number;
    quantity: number;
  }) => apiClient.post("/product-bindings/", data),
  update: (
    bindingId: number,
    data: {
      finished_product_id: number;
      accessory_product_id: number;
      quantity: number;
    },
  ) => apiClient.put(`/product-bindings/${bindingId}`, data),
  delete: (bindingId: number) =>
    apiClient.delete(`/product-bindings/${bindingId}`),
};

// ========== Product Selection API ==========
export const productSelectionApi = {
  getTypes: (site?: string) => apiClient.get("/product-selection/types", { params: site ? { site } : {} }),
  getDates: (site?: string) => apiClient.get("/product-selection/dates", { params: site ? { site } : {} }),
  getSites: () => apiClient.get("/product-selection/sites"),
  getList: (params?: {
    page?: number;
    page_size?: number;
    search?: string;
    product_type?: string;
    site?: string;
    date_filter?: string;
    start_date?: string;
    end_date?: string;
    status?: string[];
    sort_by?: string;
    sort_order?: string;
    rate_mode?: string;
  }) => apiClient.get("/product-selection/", { params }),
  getById: (id: number) => apiClient.get(`/product-selection/${id}`),
  submitForApproval: (id: number, data?: {
    ali_1688_url?: string;
    ali_1688_urls?: string[];
    purchase_price?: number;
    purchase_quantity?: number;
    store_group_id?: number;
    store_group_ids?: number[];
    store_group_quantities?: { store_group_id: number; quantity: number }[];
    apply_remark?: string;
    apply_images?: string[];
    moq?: number;
  }) =>
    apiClient.post(`/product-selection/${id}/submit-for-approval`, data || {}),
  groupBuy: (id: number, quantity: number) =>
    apiClient.post(`/product-selection/${id}/group-buy`, { quantity }),
  getProfitSettings: () => apiClient.get("/product-selection/profit-settings"),
  saveProfitSettings: (data: {
    site: string;
    ad_fee_rate: number;
    storage_fee_rate: number;
    tax_rate: number;
    return_rate: number;
  }) => apiClient.put("/product-selection/profit-settings", data),
  resetProfitSettings: () => apiClient.post("/product-selection/profit-settings/reset"),
  approve: (id: number, data?: { product_name?: string }) =>
    apiClient.post(`/product-selection/${id}/approve`, data || {}),
  batchApprove: (data: { items: { selection_id: number; product_name?: string }[] }) =>
    apiClient.post(`/product-selection/batch-approve`, data),
  cancelApprovalApplication: (id: number) =>
    apiClient.post(`/product-selection/${id}/cancel-approval-application`, {}),
  batchCancelApproval: (ids: number[]) =>
    apiClient.post(`/product-selection/batch-cancel-approval`, ids),
  revokeApproval: (id: number) =>
    apiClient.post(`/product-selection/${id}/revoke-approval`, {}),
  batchRevokeApproval: (ids: number[]) =>
    apiClient.post(`/product-selection/batch-revoke-approval`, ids),
  reject: (data: { ids: number[]; reason?: string }) =>
    apiClient.post(`/product-selection/reject`, data),
  create: (data: {
    product_title: string;
    url?: string;
    asin?: string;
    image_url?: string;
    rating?: number;
    review_count?: number;
    keywords?: string;
    price?: number;
    commission?: number;
    first_leg_cost?: number;
    last_mile_cost?: number;
    weight_kg?: number;
    cost_at_15_profit?: number;
    product_type?: string;
    monthly_sales?: number;
    traffic_trend?: string;
    category?: string[];
  }) => apiClient.post("/product-selection/", data),
  importFromAmazon: (data: { site: string; asins: string[] }) =>
    apiClient.post("/product-selection/import-from-amazon", data, { timeout: 300000 }),
  update: (
    id: number,
    data: {
      product_title?: string;
      url?: string;
      asin?: string;
      image_url?: string;
      rating?: number;
      review_count?: number;
      keywords?: string;
      price?: number;
      commission?: number;
      first_leg_cost?: number;
      last_mile_cost?: number;
      weight_kg?: number;
      cost_at_15_profit?: number;
      product_type?: string;
      monthly_sales?: number;
      traffic_trend?: string;
      category?: string[];
    },
  ) => apiClient.put(`/product-selection/${id}`, data),
  delete: (id: number) => apiClient.delete(`/product-selection/${id}`),
  analyze: (id: number) =>
    apiClient.post(`/product-selection/${id}/analyze`, {}, { timeout: 180000 }),
  batchAnalyze: (ids: number[]) =>
    apiClient.post("/product-selection/batch-analyze", ids, { timeout: 30000 }),
  batchAnalyzeProgress: (batchId: string) =>
    apiClient.get(`/product-selection/batch-analyze/progress/${batchId}`),
  recalcScores: (ids?: number[]) =>
    apiClient.post("/product-selection/recalc-scores", ids && ids.length > 0 ? { ids } : {}, { timeout: 60000 }),
  rescrapeFbaFees: (ids?: number[]) =>
    apiClient.post("/product-selection/rescrape-fba-fees", ids && ids.length > 0 ? { ids } : {}, { timeout: 30000 }),
  rescrapeFbaProgress: () =>
    apiClient.get("/product-selection/rescrape-fba-fees/progress", { timeout: 10000 }),
  switchRate: (useRealtime: boolean) =>
    apiClient.post(
      "/product-selection/switch-rate",
      { use_realtime: useRealtime },
      { timeout: 60000 },
    ),
  // ===== 个人收藏夹 =====
  getFavorites: (params?: {
    page?: number;
    page_size?: number;
    search?: string;
  }) => apiClient.get("/product-selection/favorites/", { params }),
  getFavoriteIds: () => apiClient.get("/product-selection/favorites/ids"),
  addFavorites: (selectionIds: number[]) =>
    apiClient.post("/product-selection/favorites/", {
      selection_ids: selectionIds,
    }),
  removeFavorite: (selectionId: number) =>
    apiClient.delete(`/product-selection/favorites/${selectionId}`),
  removeFavorites: (selectionIds: number[]) =>
    apiClient.post("/product-selection/favorites/batch-remove", {
      selection_ids: selectionIds,
    }),
  updateFavorite: (
    selectionId: number,
    data: {
      note?: string;
      notify_enabled?: boolean;
      notify_frequency?: "daily" | "weekly" | "once";
      notify_time?: string;
      notify_weekday?: number;
      notify_once_at?: string;
    },
  ) => apiClient.put(`/product-selection/favorites/${selectionId}`, data),
  batchUpdateFavoriteSettings: (data: {
    selection_ids: number[];
    note?: string;
    notify_enabled?: boolean;
    notify_frequency?: "daily" | "weekly" | "once";
    notify_time?: string;
    notify_weekday?: number;
    notify_once_at?: string;
  }) => apiClient.post("/product-selection/favorites/batch-settings", data),
};
// ========== Ads API ==========
export const adsApi = {
  import: (file: File) => {
    const formData = new FormData();
    formData.append("file", file);
    return apiClient.post("/ads/import", formData, {
      headers: { "Content-Type": "multipart/form-data" },
    });
  },
  getImportStatus: () => apiClient.get("/ads/import-status"),
  getOverview: (params?: {
    account?: string[];
    country?: string[];
    date_from?: string;
    date_to?: string;
    report_type?: string;
  }) => apiClient.get("/ads/overview", { params }),
  search: (params: any) => apiClient.get("/ads/search", { params }),
  getPerformance: (params?: any) =>
    apiClient.get("/ads/performance", { params }),
  getKeywordAnalysis: (params?: any) =>
    apiClient.get("/ads/keyword-analysis", { params }),
  getSearchTermAnalysis: (params?: any) =>
    apiClient.get("/ads/search-term-analysis", { params }),
  export: (params?: any) =>
    apiClient.get("/ads/export", {
      params,
      responseType: "blob",
    }),
  getFilterOptions: (country?: string) =>
    apiClient.get("/ads/filter-options", {
      params: country ? { country } : {},
    }),
  getAiSuggestions: (params?: any) =>
    apiClient.get("/ads/ai-suggestions", { params }),
  getHealthScore: (params?: {
    campaign_id?: string;
    date_from?: string;
    date_to?: string;
  }) => apiClient.get("/ads/health-score", { params }),
  syncRpa: (data: { report_type: string; date: string; records: any[] }) =>
    apiClient.post("/ads/sync/rpa", data),
};

// ========== Ad Rules API ==========
export const adRulesApi = {
  getList: () => apiClient.get("/ad-rules/list"),
  create: (data: {
    name: string;
    rule_type: string;
    conditions: any;
    actions: any;
  }) => apiClient.post("/ad-rules/create", data),
  update: (id: number, data: any) => apiClient.put(`/ad-rules/${id}`, data),
  delete: (id: number) => apiClient.delete(`/ad-rules/${id}`),
  execute: (ruleIds?: number[]) => {
    const params = new URLSearchParams();
    if (ruleIds) ruleIds.forEach((id) => params.append("rule_ids", String(id)));
    return apiClient.post(`/ad-rules/execute?${params.toString()}`);
  },
  getPredefined: () => apiClient.get("/ad-rules/predefined"),
};

// ========== Ad Suggestions API ==========
export const adSuggestionsApi = {
  list: (params?: {
    status?: string;
    priority?: string;
    target_type?: string;
    page?: number;
    page_size?: number;
  }) => apiClient.get("/ad-suggestions/list", { params }),
  getById: (id: number) => apiClient.get(`/ad-suggestions/${id}`),
  updateStatus: (id: number, status: string) =>
    apiClient.put(`/ad-suggestions/${id}/status`, { status }),
  runRules: (date: string) =>
    apiClient.post("/ad-suggestions/run-rules", { date }),
  delete: (id: number) => apiClient.delete(`/ad-suggestions/${id}`),
};

// ========== Ad Execution Logs API ==========
export const adExecutionLogsApi = {
  list: (params?: {
    rule_name?: string;
    status?: string;
    page?: number;
    page_size?: number;
  }) => apiClient.get("/ad-execution-logs/list", { params }),
  getById: (id: number) => apiClient.get(`/ad-execution-logs/${id}`),
};

// ========== Replenishment Orders API ==========
export const replenishmentOrdersApi = {
  getList: (params?: {
    page?: number;
    page_size?: number;
    status?: string;
    store_group_id?: number;
    search?: string;
  }) => apiClient.get("/replenishment-orders/", { params }),
  getDetail: (id: number) => apiClient.get(`/replenishment-orders/${id}`),
  create: (data: any) => apiClient.post("/replenishment-orders/", data),
  update: (id: number, data: any) =>
    apiClient.put(`/replenishment-orders/${id}`, data),
  delete: (id: number) => apiClient.delete(`/replenishment-orders/${id}`),
  batchDelete: (ids: number[]) =>
    apiClient.post("/replenishment-orders/batch-delete", { ids }),
  batchConvert: (data: {
    ids: number[];
    supplier?: string;
    contact_person?: string;
    contact_phone?: string;
    notes?: string;
  }) => apiClient.post("/replenishment-orders/batch-convert", data),
  batchApprove: (ids: number[]) =>
    apiClient.post("/replenishment-orders/batch-approve", { ids }),
  batchImport: (groups: any[]) =>
    apiClient.post("/replenishment-orders/batch-import", { groups }),
  approve: (id: number) =>
    apiClient.post(`/replenishment-orders/${id}/approve`),
  cancelApproval: (id: number) =>
    apiClient.post(`/replenishment-orders/${id}/cancel-approval`),
  downloadTemplate: () =>
    apiClient.get("/replenishment-orders/template/download", {
      responseType: "blob",
    }),
  // nameOverrides: {行号: 品名}，缺失信息弹窗创建产品后重新解析时传入编辑后的品名
  uploadPreview: (file: File, nameOverrides?: Record<string, string>) => {
    const formData = new FormData();
    formData.append("file", file);
    if (nameOverrides && Object.keys(nameOverrides).length > 0) {
      formData.append("name_overrides", JSON.stringify(nameOverrides));
    }
    return apiClient.post("/replenishment-orders/upload/preview", formData, {
      headers: { "Content-Type": "multipart/form-data" },
    });
  },
};

// ========== Shipments API ==========
export const shipmentsApi = {
  getList: (params?: {
    page?: number;
    page_size?: number;
    status?: string;
    search?: string;
    start_date?: string;
    end_date?: string;
    store_group_id?: number;
  }) => apiClient.get("/shipments/", { params }),
  getDetail: (id: number) => apiClient.get(`/shipments/${id}`),
  create: (data: {
    order_number: string;
    store_group_id?: number;
    store_group_name?: string;
    notes?: string;
    items: {
      product_id: number;
      product_code?: string;
      product_name?: string;
      stock_quantity?: number;
    }[];
  }) => apiClient.post("/shipments/", data),
  update: (id: number, data: any) => apiClient.put(`/shipments/${id}`, data),
  confirm: (id: number) => apiClient.put(`/shipments/${id}/confirm`),
  delete: (id: number) => apiClient.delete(`/shipments/${id}`),
  getKpiCount: () => apiClient.get("/shipments/kpi-count"),
  batchConfirm: (ids: number[]) =>
    apiClient.post("/shipments/batch-confirm", { ids }),
  batchDelete: (ids: number[]) =>
    apiClient.post("/shipments/batch-delete", { ids }),
  batchConvertOutbound: (ids: number[], notes?: string) =>
    apiClient.post("/shipments/batch-convert-outbound", { ids, notes }),
  exportDetail: (id: number) =>
    apiClient.get(`/shipments/${id}/export`, { responseType: "blob" }),
  importDetail: (id: number, file: File) => {
    const formData = new FormData();
    formData.append("file", file);
    return apiClient.post(`/shipments/${id}/import`, formData, {
      headers: { "Content-Type": "multipart/form-data" },
    });
  },
};

// ========== Base Table (底表管理) API ==========
export const baseTableApi = {
  getSummary: (params?: {
    page?: number;
    page_size?: number;
    issue?: string;
    keyword?: string;
    group_id?: number;
    sort_by?: string;
    sort_order?: string;
  }) =>
    apiClient.get("/base-table/summary", {
      params,
    }),
  getMyGroups: () => apiClient.get("/base-table/my-groups"),
  getProductWarehouses: (productId: number) =>
    apiClient.get(`/base-table/${productId}/warehouses`),
  getProductPurchaseOrders: (productId: number) =>
    apiClient.get(`/base-table/${productId}/purchase-orders`),
  getProductReplenishmentOrders: (productId: number) =>
    apiClient.get(`/base-table/${productId}/replenishment-orders`),
  updateRemark: (productId: number, remark: string) =>
    apiClient.put(`/base-table/${productId}/remark`, { remark }),
};

// ========== Suppliers API ==========
export const suppliersApi = {
  getList: (params?: { page?: number; page_size?: number; search?: string }) =>
    apiClient.get("/suppliers/", { params }),
  listAll: () => apiClient.get("/suppliers/list-all"),
  create: (data: {
    name: string;
    contact_person?: string;
    contact_phone?: string;
    address?: string;
    notes?: string;
  }) => apiClient.post("/suppliers/", data),
  update: (
    id: number,
    data: {
      name?: string;
      contact_person?: string;
      contact_phone?: string;
      address?: string;
      notes?: string;
    },
  ) => apiClient.put(`/suppliers/${id}`, data),
  delete: (id: number) => apiClient.delete(`/suppliers/${id}`),
};

// ========== Supplier Documents API（供应商资料：价格表/轨迹表/税金单/签收证明）==========
export const supplierDocumentsApi = {
  getList: (params?: {
    supplier_id?: number;
    doc_type?: string;
    search?: string;
    page?: number;
    page_size?: number;
  }) => apiClient.get("/supplier-documents/", { params }),
  getTypeOptions: () => apiClient.get("/supplier-documents/type-options"),
  upload: (
    supplierId: number,
    docType: string,
    file: File,
    notes?: string,
  ) => {
    const formData = new FormData();
    formData.append("supplier_id", String(supplierId));
    formData.append("doc_type", docType);
    formData.append("file", file);
    formData.append("notes", notes || "");
    return apiClient.post("/supplier-documents/", formData, {
      headers: { "Content-Type": "multipart/form-data" },
      timeout: 120000,
    });
  },
  delete: (id: number) => apiClient.delete(`/supplier-documents/${id}`),
};

// ========== Product Development Bot API ==========
// 后端表 ad_product_info 字段映射：
//   title            -> 标题（只填英文）
//   product_title + keywords（合并） -> 关键词（只填英文）
//   product_name_zh  -> 产品名提取
//   reference_images -> 采购图片（逗号分隔URL/文件名）
//   category/developer/urgency/seasonality/competitors/purchase_price
//   de_title/de_keywords/development_date 对应表中的同名中文列
export interface ProductDevelopmentPayload {
  title?: string;
  product_title?: string;
  keywords?: string;
  product_name_zh?: string;
  category?: string;
  developer?: string;
  urgency?: string;
  /** 颜色（同卡变体重复颜色自动加序号，如 红色/红色1/红色2） */
  color?: string;
  /** 是否有变体：有变体/无变体（默认无变体） */
  has_variant?: string;
  seasonality?: string;
  competitors?: string;
  purchase_price?: number;
  /** 售价（含价格符号，如 $14.99；添加新品页为 ¥xx.xx） */
  selling_price?: number | string;
  de_keywords?: string;
  en_keywords?: string;
  au_keywords?: string;
  development_date?: string;
  reference_images?: string[];
  warehouse_note?: string;
  site_owners?: string;
  related_store?: string;
  purchase_links?: string[];
  purchase_info?: string;
  // 采购分组对应：[{link, images[], info}]
  purchase_items?: { link?: string; images?: string[]; info?: string }[];
  // 关联店铺采购数量对应：[{store, quantity, sku?}]，sku 为按分组自动生成/手填的店铺 SKU
  store_quantities?: { store: string; quantity: number; sku?: string }[];
  /** 卡级父标题（同卡变体共享），保存同步 products.parent_title */
  parent_title?: string;
  /** 卡级父体编码：前端下拉可传已有/手输编码；留空时后端按 parent_group_key 分配最新 BXHS-FT 序号 */
  parent_code?: string;
  /** 同一张新品卡展开的多条记录共享的临时归组键，用于后端分配同一父体编码 */
  parent_group_key?: string;
  /** 选品审批联动：关联的选品申请 ID（保存后自动审批并创建补货单） */
  selection_id?: number;
  /** 新品 Listing 创作内容（添加新品时自动生成、可修改、刷新重生成） */
  listing_title?: string;
  listing_highlights?: string;
  listing_bullets?: string;
  listing_description?: string;
  listing_search_terms?: string;
  listing_updated_at?: string;
}

export interface DevelopmentProject
  extends Omit<ProductDevelopmentPayload, "warehouse_note" | "site_owners"> {
  record_id: string;
  purchase_images: string[];
  // 产品库平台商品对应（店铺/SKU/ASIN 列表）
  platform_items?: { store?: string; sku?: string; asin?: string }[];
  purchased?: string;
  purchase_note?: string | null;
  product_code?: string | null;
  site_owners?: string | null;
  warehouse_note?: string | null;
  six_face_images?: string[];
  size_images?: string[];
  flat_images?: string[];
  designer_images?: string[];
  designer_complete_date?: string | null;
  image_review?: string | null;
  doc_name?: string | null;
  doc_link?: string | null;
}

export interface DevPendingCounts {
  purchase: number;
  six_face: number;
  designer: number;
  review: number;
}

export interface DevMyRoles {
  departments: string[];
  is_admin: boolean;
  can_view_all: boolean;
  can_purchase: boolean;
  can_warehouse: boolean;
  can_design: boolean;
  can_review: boolean;
  can_replenish: boolean;
  can_sync?: boolean;
}

export interface ProjectDocElement {
  type: "text" | "image";
  content?: string;
  file_token?: string;
}

export interface ProjectDocInfo {
  doc_name?: string | null;
  doc_link?: string | null;
  elements?: ProjectDocElement[];
  content?: string | null;
  message?: string;
  /** 被屏蔽的采购链接数量（非采购部用户） */
  links_hidden?: number;
}

export interface LingxingImportPreview {
  tenant_id: number;
  on_sale_offers: number;
  empty_name_offers: number;
  distinct_names: number;
  skipped_existing_names: number;
  skipped_existing_offers: number;
  new_names: number;
  new_offers: number;
  product_exact_match: number;
  product_like_fallback_match: number;
  product_would_create: number;
  would_create_names_sample?: string[];
  new_names_sample?: string[];
}

export interface LingxingImportResult {
  tenant_id: number;
  distinct_names: number;
  skipped_existing_names: number;
  candidate_new_names: number;
  inserted: number;
  product_linked: number;
  product_created: number;
  failed: number;
  failed_names: string[];
}

export interface LingxingImportJob {
  status: "running" | "done" | "error";
  stage?: string;
  processed?: number;
  total?: number;
  inserted?: number;
  product_linked?: number;
  product_created?: number;
  failed?: number;
  result?: LingxingImportResult;
  error?: string;
}

export const developmentBotApi = {
  list: (params?: {
    page?: number;
    page_size?: number;
    search?: string;
    category?: string;
    urgency?: string;
    seasonality?: string;
    developer?: string;
    date?: string;
    date_start?: string;
    date_end?: string;
    status?: string;
    missing?: string;
  }) => apiClient.get("/product-development/projects", { params }),
  getFilters: () => apiClient.get("/product-development/projects/filters"),
  getDetail: (record_id: string) =>
    apiClient.get(`/product-development/projects/${record_id}`),
  create: (data: ProductDevelopmentPayload) =>
    apiClient.post("/product-development/projects", data),
  createBatch: (data: ProductDevelopmentPayload[]) =>
    apiClient.post("/product-development/projects/batch", { projects: data }),
  update: (record_id: string, data: Partial<ProductDevelopmentPayload>) =>
    apiClient.put(`/product-development/projects/${record_id}`, data),
  remove: (record_id: string) =>
    apiClient.delete(`/product-development/projects/${record_id}`),
  getDoc: (record_id: string) =>
    apiClient.get(`/product-development/projects/${record_id}/doc`),
  getCategories: () => apiClient.get("/product-development/categories"),
  addCategory: (name: string) =>
    apiClient.post("/product-development/categories", { name }),
  downloadImportTemplate: () =>
    apiClient.get("/product-development/import-template", { responseType: "blob" }),
  importProjects: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return apiClient.post("/product-development/import-projects", form, {
      headers: { "Content-Type": "multipart/form-data" },
    });
  },
  parseImportProjects: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return apiClient.post("/product-development/import-projects/parse", form, {
      headers: { "Content-Type": "multipart/form-data" },
    });
  },
  getPendingCounts: () =>
    apiClient.get("/product-development/pending-counts"),
  getMyRoles: () => apiClient.get("/product-development/my-roles"),
  updatePurchase: (record_id: string, data: { purchase_price: number; purchased?: string; purchase_note?: string }) =>
    apiClient.put(`/product-development/projects/${record_id}/purchase`, data),
  updateWarehouse: (record_id: string, data: { six_face_images?: string[]; size_images?: string[]; flat_images?: string[]; warehouse_note?: string }) =>
    apiClient.put(`/product-development/projects/${record_id}/warehouse`, data),
  uploadDesignerImage: (record_id: string, images: string[]) =>
    apiClient.put(`/product-development/projects/${record_id}/designer-image`, { images }),
  reviewImage: (record_id: string, approved: boolean) =>
    apiClient.put(`/product-development/projects/${record_id}/review`, { approved }),
  createReplenishment: (data: {
    store_group_id?: number;
    notes?: string;
    items: { record_id: string; quantity?: number; notes?: string }[];
  }) => apiClient.post("/product-development/projects/replenishment", data),
  // 按店铺分组采购数量生成进销存采购单
  createPurchaseOrder: (record_id: string) =>
    apiClient.post(`/product-development/projects/${record_id}/purchase-order`),
  // 回传飞书多维表（存在则修改，不存在则新增并回传记录ID）
  pushToFeishu: (record_id: string) =>
    apiClient.post(`/product-development/projects/${record_id}/push-to-feishu`, undefined, { timeout: 300000 }),
  // 飞书多维表双向同步：分步接口（便于前端展示进度，离开页面可中断）
  // 整表拉取/申报附件转存耗时较长，单独放宽超时（默认 180s 不够）
  feishuSyncPull: () =>
    apiClient.post("/product-development/projects/feishu-sync/pull", undefined, { timeout: 600000 }),
  // 后台拉取任务（避免 nginx 60s 超时）：启动 + 轮询状态
  feishuSyncPullStart: () =>
    apiClient.post("/product-development/projects/feishu-sync/pull/async", undefined, { timeout: 60000 }),
  feishuSyncPullStatus: (job_id: string) =>
    apiClient.get(`/product-development/projects/feishu-sync/pull/jobs/${job_id}`, { timeout: 30000 }),
  feishuSyncPush: (record_ids: string[]) =>
    apiClient.post("/product-development/projects/feishu-sync/push", { record_ids }, { timeout: 600000 }),
  // 一键版（脚本用）：拉取 + 全部回传
  syncFeishu: () =>
    apiClient.post("/product-development/projects/feishu-sync", undefined, { timeout: 600000 }),
  // 领星在售 Listing -> 开发机器人：预览、异步执行、任务轮询
  lingxingImportPreview: (countLikeFallback = true) =>
    apiClient.get("/product-development/projects/lingxing-import/preview", {
      params: { count_like_fallback: countLikeFallback },
      timeout: 120000,
    }),
  lingxingImportRunStart: (createProducts = true) =>
    apiClient.post("/product-development/projects/lingxing-import/run/async", {
      create_products: createProducts,
    }, { timeout: 60000 }),
  lingxingImportRunStatus: (jobId: string) =>
    apiClient.get(`/product-development/projects/lingxing-import/jobs/${jobId}`, { timeout: 30000 }),
  // 美工图片批量迁移到 TOS（管理员，分批执行）
  migrateDesignerImages: (batch = 100) =>
    apiClient.post(`/product-development/designer-images/migrate-to-tos?batch=${batch}`),
};

// ========== AI 创作中心 API ==========
export interface AmazonProductAnalysisResult {
  product_name_cn: string;
  product_name_en: string;
  product_type: string;
  product_size?: string;
  target_audience: string[];
  selling_points: string[];
  material: string[];
  usage_scenarios: string[];
  usage_methods: string[];
  product_components: string[];
  colors: string[];
  amazon_category: string;
  keywords: string[];
  visible_text: string[];
  confidence: number;
  uncertain_information: string[];
}

export interface VideoStoryboardShot {
  timestamp: string;
  shot_purpose: string;
  description?: string;
  shot_type: string;
  camera_movement: string;
  character_action: string;
  character_expression: string;
  product_action: string;
  product_position: string;
  composition: string;
  environment: string;
  voiceover: string;
  voiceover_cn: string;
  sound: string;
}

export interface CreativeStrategy {
  persona_identity: string;
  persona_role: string;
  age: string;
  relationship_to_product: string;
  story_background: string;
  consumption_scene: string;
  core_pain_point: string;
  core_selling_point: string;
  emotion: string;
  video_style: string;
  camera_language: string;
}

export interface VideoConcept {
  concept_title: string;
  marketing_goal: string;
  creative_strategy: CreativeStrategy;
  story: string;
  character: string;
  environment: string;
  music: string;
  storyboard: VideoStoryboardShot[];
}

export interface VideoPrompt {
  concept_title: string;
  final_prompt: string;
}

export type VideoMarket =
  | 'US' | 'CA' | 'AU' | 'UK'
  | 'DE' | 'AT' | 'CH'
  | 'FR' | 'ES' | 'MX' | 'IT'
  | 'JP' | 'KR' | 'BR'
  | 'ME' | 'SEA' | 'CN';
export type VideoDuration = 5 | 10 | 15;
export type VideoRatio = '9:16' | '16:9' | '1:1' | '4:3' | '3:4' | '21:9';
export type VideoModel = 'minimax-h3' | 'minimax-h3-lite';
/** 视频分辨率档位：0.3 / 0.5 为 megapixels 档位，768P 即 0.98 满画幅 */
export type VideoResolution = '0.3' | '0.5' | '768P';

/** 口播语言：'auto' 表示跟随目标市场自动决定 */
export type VoiceoverLanguage =
  | 'auto' | 'English' | 'German' | 'French' | 'Spanish' | 'Italian'
  | 'Japanese' | 'Korean' | 'Portuguese' | 'Arabic';

/** 视频类型：口播带货（含口播台词）/ 产品展示（纯画面展示，无台词） */
export type VideoType = '口播带货' | '产品展示';

export interface VoiceoverPlanParams {
  /** 视频时长（10~30 秒） */
  duration: VideoDuration;
  /** 目标市场（中文名，如“美国”） */
  target_market: string;
  /** 口播语言 */
  voiceover_language: VoiceoverLanguage;
  /** 视频类型（默认口播带货） */
  video_type?: VideoType;
  /** 画面比例 */
  aspect_ratio: VideoRatio;
  /** 产品名称（可空，模型会从图片识别） */
  product_name?: string;
  /** 指定的方案类型（可不填） */
  specified_types?: string[];
  /** 风格偏好 */
  style_preference?: string;
  /** 换一换时需避免重复的已生成类型 */
  avoid_types?: string[];
  /** 用户已确认的产品信息卡文本（编辑后重新生成时使用） */
  confirmed_card?: string;
}

export interface VoiceoverPlanResult {
  product: AmazonProductAnalysisResult;
  concepts: VideoConcept[];
  raw_text: string;
}

/** 视频生成任务（MiniMax H3） */
export interface AIVideoTask {
  id: number;
  title: string;
  /** 排队中 / 生成中 / 已完成 / 失败 */
  status: string;
  /** 生成者用户名 */
  creator_name: string;
  prompt: string;
  /** 二次优化后的 H3 结构化提示词（Ref2VA 六段式英文，实际提交给模型） */
  h3_prompt?: string;
  market: VideoMarket;
  /** 口播语言，「自动」表示跟随目标市场 */
  voiceover_language: string;
  /** 视频类型：口播带货/产品展示 */
  video_type?: string;
  model: VideoModel;
  resolution: VideoResolution;
  duration: VideoDuration;
  ratio: VideoRatio;
  /** 本次生成使用的参考图地址 */
  images: string[];
  video_url: string | null;
  /** 从产品管理选图提交时记录的产品编码/品名 */
  product_code?: string;
  product_name?: string;
  /** 已完成的超分结果（后端按源视频地址匹配附加），用于并排对比展示 */
  upscale_video_url?: string;
  /** 绑定状态：成片已通过审核绑定至产品（后端附加） */
  bound?: boolean;
  /** ComfyUI 任务 ID */
  h3_prompt_id: string;
  /** 生成总耗时（秒），未完成为 null */
  cost_seconds: number | null;
  error_message: string | null;
  created_at: string;
}

export interface GenerateVideoParams {
  prompt: string;
  duration: VideoDuration;
  resolution: VideoResolution;
  ratio: VideoRatio;
  model: VideoModel;
  /** 目标市场代码，如 US / DE */
  market: VideoMarket;
  /** 口播语言，'auto' 表示跟随目标市场 */
  voiceover_language: VoiceoverLanguage;
  /** 视频类型（默认口播带货） */
  video_type?: VideoType;
  title: string;
  /** 从产品管理选图提交时记录的产品编码/品名 */
  product_code?: string;
  product_name?: string;
}

/** 视频超分（Topaz 星光 2.6）任务 */
export interface VideoUpscaleTask {
  id: number;
  /** 提交人 ID（用于判断是否本人申请，仅本人可撤销） */
  user_id?: number | null;
  title: string;
  /** 申请备注（申请人填写的满足月销量门槛的 SKU 等说明） */
  remark?: string;
  creator_name: string;
  source_video_url: string;
  source_width?: number | null;
  source_height?: number | null;
  scale?: number | null;
  status: string;
  error_message?: string;
  video_url?: string;
  /** 审批状态：pending=待审批 / approved=已通过 / rejected=已驳回（历史记录按已通过） */
  approval_status?: "pending" | "approved" | "rejected";
  approval_status_label?: string;
  /** 驳回原因 */
  reject_reason?: string;
  reviewer_name?: string;
  reviewed_at?: string;
  /** 绑定状态：成片或源视频已通过审核绑定至产品（后端附加） */
  bound?: boolean;
  /** 排队位置：前方还有几条任务（仅排队中任务，后端附加） */
  queue_ahead?: number | null;
  created_at: string;
  cost_seconds?: number | null;
}

/** 视频绑定记录（AI视频 / 高清处理「绑定至产品」，现为直接绑定；历史审核申请数据结构保留） */
export interface VideoBindingRequest {
  id: number;
  video_url: string;
  /** 与 video_url 同值，语义化别名（兼容图片） */
  media_url?: string;
  /** 附加图片地址（图片多版式批量绑定） */
  media_urls?: string[];
  /** video=视频（写 products.videos）/ image=图片（写 products.images） */
  media_type?: "video" | "image";
  media_type_label?: string;
  product_id: number;
  product_code?: string;
  product_name?: string;
  source: "ai_video" | "upscale";
  source_label?: string;
  task_title?: string;
  status: "pending" | "approved" | "rejected";
  requester_name?: string;
  reject_reason?: string;
  reviewer_name?: string;
  reviewed_at?: string;
  created_at?: string;
}

/** AMAZON 平台 SKU×店铺组合（首条视频绑定弹窗数据源） */
export interface AmazonSkuEntry {
  pp_id: number;
  store_id: number;
  sku: string;
  asin: string;
  has_asin: boolean;
  store_name: string;
  site: string;
  ziniao_account: string;
  ziniao_start_name: string;
}

/** 统一上传用的平台 SKU 条目（Amazon 含 ASIN/紫鸟，Ozon 含凭证可用性标记） */
export interface PlatformSkuEntry {
  pp_id: number;
  store_id: number;
  platform: "amazon" | "ozon" | string;
  sku: string;
  store_name: string;
  site: string;
  // amazon 专属
  asin?: string;
  has_asin?: boolean;
  ziniao_account?: string;
  ziniao_start_name?: string;
  // ozon 专属
  has_offer_id?: boolean;
  has_credentials?: boolean;
  ozon_product_id?: string;
}

/** Ozon 上传结果（每个店铺一条） */
export interface OzonUploadResult {
  store_id: number;
  store_name: string;
  task_id?: number;
  offer_ids: string[];
  ok: boolean;
  error?: string;
}

/** Ozon 任务状态查询结果（每店铺一条） */
export interface OzonTaskStatusResult {
  store_id: number;
  task_id: number;
  status?: string;
  error_text?: string;
  items?: { offer_id?: string; product_id?: number; status?: string; errors?: unknown[] }[];
  error?: string;
}

/** ==================== 媒体创作中心 · 视频需求流转 ==================== */
export type MediaStage =
  | "待提交" | "待生成" | "待确认"
  | "待上传" | "已上传";

/** 提报时选中的目标平台 SKU（后端落库的展示字段） */
export interface MediaPlatformItem {
  pp_id: number;
  store_id: number;
  platform: string;
  sku: string;
  store_name: string;
  site: string;
  asin?: string;
  offer_id?: string;
  has_asin?: boolean;
  has_credentials?: boolean;
  /** 未绑定产品（媒体检测对未在产品管理中的 ASIN 建单） */
  unbound?: boolean;
}

export interface MediaPlanShot {
  timestamp: string;
  shot_purpose?: string;
  description?: string;
  voiceover?: string;
}

export interface MediaPlan {
  concept_title: string;
  marketing_goal?: string;
  story?: string;
  character?: string;
  environment?: string;
  music?: string;
  storyboard: MediaPlanShot[];
  video_type?: string;
  duration?: number;
  ratio?: string;
  language?: string;
  generated_at?: string;
}

export interface MediaRequestItem {
  id: number;
  no: number;
  seq: string;
  parent_id?: number | null;
  product_id: number | null;
  product_code: string;
  product_name: string;
  product_image?: string | null;
  platform?: string | null;
  platform_items: MediaPlatformItem[];
  demand_types: string[];
  demand_type?: string | null;
  description?: string | null;
  prompt?: string | null;
  plan?: MediaPlan | null;
  ref_images: string[];
  ratio: string;
  resolution: string;
  duration: number;
  video_type?: string | null;
  /** 图片类需求生图参数（A+）：版式 / 张数 / 无文字模式；
   *  新版图片业务线（Listing/普通A+）另存：策划文案与工作台同步的生成参数 */
  gen_options?: {
    aplus_layout_ids?: string[];
    aplus_image_count?: number;
    aplus_text_mode?: string;
    /** 标题/五点描述文案（图片业务线智能策划输入） */
    title_bullets?: string;
    /** 品牌说明（普通 A+ 选填） */
    brand_note?: string;
    /** 品牌名（普通 A+ 生成时必填） */
    brand_name?: string;
    /** 生图分辨率：2K / 4K（与工作台一致） */
    resolution?: string;
    /** 视觉风格预设 id（workbench STYLE_PRESETS：clean-tech/natural-warm/premium-contrast/bright-retail） */
    style?: string;
    /** 图片张数（Listing，默认 7） */
    image_count?: number;
  } | null;
  /** 待生成阶段该单据是否有本业务可用的图片资产（Listing 图资产 / A+ 图片资产）——决定「跳过生成」按钮显隐 */
  has_image_assets?: boolean;
  stage: MediaStage;
  gen_status?: string | null;
  gen_task_id?: number | null;
  gen_time?: string | null;
  media_url?: string | null;
  /** 成片地址列表（图片类多版式/多张生成时含全部图片） */
  media_urls?: string[];
  /** 成片类型：video=视频 / image=图片（已有素材提报时标记） */
  media_type?: string | null;
  /** 图片素材用途：主图 / 附图 / A+ */
  media_style?: string | null;
  /** 新版图片业务线：listing=Amazon Listing 图片 / aplus_standard=Amazon 普通 A+ 图片（空=旧流程） */
  image_business_type?: string | null;
  /** 新版图片流程版本标识（如 v1） */
  image_workflow_version?: string | null;
  /** 最终图片确认时间（新版图片业务线） */
  image_final_confirmed_at?: string | null;
  /** 最终确认人姓名（列表展示用） */
  image_final_confirmed_by?: number | null;
  hd_status?: string | null;
  hd_task_id?: number | null;
  hd_url?: string | null;
  hd_time?: string | null;
  bind_status?: string | null;
  binding_request_id?: number | null;
  upload_status?: string | null;
  upload_time?: string | null;
  upload_result?: Record<string, unknown> | null;
  submitter_name?: string | null;
  submit_time?: string | null;
  reviewer_name?: string | null;
  reviewer_at?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  logs?: MediaRequestLog[];
}

export interface MediaRequestLog {
  id: number;
  actor_name: string;
  action: string;
  note: string;
  created_at: string;
}

/** 提报单图片资产（V1.1 P3：生成/编辑/上传全部历史，含版本与父子关系） */
export interface MediaRequestAssetItem {
  /** media_request_assets.id（父子版本关系引用它） */
  id: number;
  asset_id: number;
  client_key: string;
  source_task_id?: number | null;
  /** 来源工作台任务 client_id（本地上传为空） */
  task_client_id?: string | null;
  task_status?: string | null;
  /** generated=AI生成 / edited=AI编辑 / uploaded=本地上传 */
  source_type: string;
  /** 原始槽位：MAIN / PT01… / A+ 模块标识 */
  source_slot?: string | null;
  /** 编辑/替换来源的 media_request_assets.id（首版为空） */
  parent_asset_id?: number | null;
  /** 版本号：初次归集/首次上传为 1，替换来源时递增 */
  version_no: number;
  created_by?: number | null;
  created_at?: string | null;
  url?: string | null;
  thumb_url?: string | null;
  width?: number | null;
  height?: number | null;
  mime?: string | null;
  /** 资产本体被软删时 false（显示占位，不删归集行） */
  available: boolean;
}

/** 提报单最终图片角色选择（V1.1 P4：Listing MAIN/SIZE；A+ BRAND_BANNER） */
export interface MediaRequestFinalImageItem {
  id: number;
  role_code: string;
  asset_id: number;
  source_slot?: string | null;
  /** 是否当前有效选择（替换后旧记录置 false 保留） */
  is_current: boolean;
  selected_by?: number | null;
  selected_at?: string | null;
  url?: string | null;
  thumb_url?: string | null;
}

/** 提报弹窗：跨产品的平台 SKU×店铺条目 */
export interface ProductSkuEntry {
  pp_id: number;
  store_id: number;
  product_id: number;
  platform: string;
  sku: string;
  asin: string;
  store_name: string;
  site: string;
  usable: boolean;
  unusable_reason?: string | null;
}

/** 提报弹窗：按产品分组（可展开选择具体店铺/SKU） */
export interface ProductSkuGroup {
  product_id: number;
  product_code: string;
  product_name: string;
  product_image?: string | null;
  entries: ProductSkuEntry[];
}

export const mediaRequestApi = {
  /** 按阶段查询单据（顺带同步 AI 生成状态） */
  list: (params: {
    stage: MediaStage;
    op?: string;
    platform?: string;
    keyword?: string;
    page?: number;
    page_size?: number;
  }) =>
    apiClient.get<{
      success: boolean;
      data: { items: MediaRequestItem[]; total: number; counts: Record<string, number> };
    }>("/media-requests", { params }),
  /** 单据详情（含操作日志时间线） */
  get: (id: number) =>
    apiClient.get<{ success: boolean; data: MediaRequestItem }>(`/media-requests/${id}`),
  /** 各阶段数量 */
  counts: () =>
    apiClient.get<{ success: boolean; data: Record<string, number> }>("/media-requests/counts"),
  /** 各流程待处理数（KPI 用：不含已完成、已提交上传等待 RPA/平台执行的单据） */
  pendingCounts: () =>
    apiClient.get<{ success: boolean; data: Record<string, number> }>("/media-requests/pending-counts"),
  /** 提报弹窗数据源：按产品分组的平台 SKU×店铺条目（含可上传性标记） */
  listProductSkus: (params: { keyword?: string; platform?: string; page?: number; page_size?: number }) =>
    apiClient.get<{ success: boolean; data: { items: ProductSkuGroup[]; total: number } }>(
      "/media-requests/product-skus",
      { params },
    ),
  /** 待生成页 A+ 参数：版式库（官方推荐 / 我的上传 / 收藏） */
  getAplusLayouts: () =>
    apiClient.get<{
      success: boolean;
      data: {
        presets: AIImageLayout[];
        mine: AIImageLayout[];
        favorites: AIImageLayout[];
        limit?: number;
      };
    }>("/media-requests/aplus-layouts"),
  /** 运营提报（待提交页签）；可传 media_url+media_kind 直接上传已有素材（视频自动绑定产品后落待上传）。
   *  传 image_business_type（listing/aplus_standard）走新版图片业务线：按站点拆单、不写视频参数；
   *  已有素材图片传 media_kind='image' + media_urls（多选本地图片 URL），创建后直接进入待确认选择角色 */
  create: (data: {
    product_id: number;
    demand_types: string[];
    description?: string;
    prompt?: string;
    ref_images?: string[];
    platform_items: { pp_id: number; store_id: number }[];
    media_url?: string;
    media_kind?: 'video' | 'image';
    /** 已有素材图片：多选本地图片上传后的 URL 列表（配合 image_business_type） */
    media_urls?: string[];
    /** 旧版图片素材用途（存量兼容）：主图 / 附图 / A+（写 Amazon 图片表「类型」字段） */
    media_style?: string;
    /** 新版图片业务线：listing=Amazon Listing 图片 / aplus_standard=Amazon 普通 A+ 图片 */
    image_business_type?: 'listing' | 'aplus_standard';
  }) =>
    apiClient.post<{
      success: boolean;
      message: string;
      data: MediaRequestItem;
      /** 站点拆单时返回全部新建单据 ID（含首张） */
      created_ids?: number[];
    }>("/media-requests", data),
  /** 待提交改需求描述/类型；待生成改提示词/参考图/参数 */
  update: (
    id: number,
    data: {
      description?: string;
      demand_types?: string[];
      prompt?: string;
      ref_images?: string[];
      ratio?: string;
      resolution?: string;
      duration?: number;
      /** 图片类需求生图参数（A+）：版式 / 张数 / 无文字模式；
       *  新版图片业务线（Listing/普通A+）：策划文案与工作台同步的生成参数 */
      gen_options?: {
        aplus_layout_ids?: string[];
        aplus_image_count?: number;
        aplus_text_mode?: string;
        title_bullets?: string;
        brand_note?: string;
        brand_name?: string;
        resolution?: string;
        style?: string;
        image_count?: number;
      };
    },
  ) => apiClient.patch<{ success: boolean; data: MediaRequestItem }>(`/media-requests/${id}`, data),
  /** 待提交提交生成：直接进入待生成，多需求类型自动拆单（主管审核已取消） */
  submit: (id: number) =>
    apiClient.post<{ success: boolean; message: string; data: MediaRequestItem }>(`/media-requests/${id}/submit`),
  /** 删除单据（软删，不可恢复）：待提交页签=「取消」，其余页签=「删除」，任意阶段可用 */
  remove: (id: number) =>
    apiClient.delete<{ success: boolean; message: string }>(`/media-requests/${id}`),
  /** 美工点击生成：提交真实 AI 视频任务 */
  generate: (id: number) =>
    apiClient.post<{ success: boolean; message: string; data: MediaRequestItem }>(`/media-requests/${id}/generate`),
  /** 图片类需求：待生成页直接提交 AI 生图（复用 AI生图 服务），完成后自动进入待确认 */
  generateImage: (id: number) =>
    apiClient.post<{ success: boolean; message: string; data: MediaRequestItem }>(`/media-requests/${id}/generate-image`),
  /** 待生成页「AI 生成方案」：只生成 1 套方案并回填提示词（大模型耗时较长，单独放宽超时） */
  generatePlan: (id: number) =>
    apiClient.post<{ success: boolean; message: string; data: { prompt: string; plan: MediaPlan } }>(
      `/media-requests/${id}/generate-plan`,
      undefined,
      { timeout: 600000 },
    ),
  /** 待生成已有图片资产 → 跳过生成直接进入「待确认」审核（仅 Listing/普通A+） */
  skipGenerate: (id: number) =>
    apiClient.post<{ success: boolean; message: string }>(`/media-requests/${id}/skip-generate`),
  /** 待确认一次审核 → 自动绑定产品进入待上传 / 退回待生成 */
  confirm: (id: number, data: { passed: boolean; reason?: string }) =>
    apiClient.post<{ success: boolean; message: string }>(`/media-requests/${id}/confirm`, data),
  /** 图片工作台自动编排状态回写（新版图片业务线）：start=开始生成 / complete=全部完成（带成片地址） / fail=失败 */
  workbenchCallback: (id: number, event: 'start' | 'complete' | 'fail', media_urls?: string[], assets?: { task_client_id: string; asset_client_key: string; source_type?: string }[]) =>
    apiClient.post<{ success: boolean; data: MediaRequestItem }>(
      `/media-requests/${id}/workbench-callback`,
      { event, ...(media_urls ? { media_urls } : {}), ...(assets?.length ? { assets } : {}) },
    ),
  /** 提报单图片资产列表（生成/编辑/上传全部历史，含版本与父子关系） */
  assets: (id: number) =>
    apiClient.get<{ items: MediaRequestAssetItem[]; count: number }>(`/media-requests/${id}/assets`),
  /** 从单据资产中移除本地上传的图片（仅 uploaded；待生成/待确认阶段） */
  removeAsset: (id: number, rowId: number) =>
    apiClient.delete<{ success: boolean; message: string }>(`/media-requests/${id}/assets/${rowId}`),
  /** 本地上传图片进入提报单资产（source_type=uploaded；parentAssetId 指定替换来源时版本递增） */
  uploadAsset: (id: number, file: File, opts: { sourceSlot?: string; parentAssetId?: number } = {}) => {
    const formData = new FormData();
    formData.append('file', file);
    if (opts.sourceSlot) formData.append('source_slot', opts.sourceSlot);
    if (opts.parentAssetId != null) formData.append('parent_asset_id', String(opts.parentAssetId));
    return apiClient.post<{ success: boolean; data: MediaRequestAssetItem }>(
      `/media-requests/${id}/assets/upload`,
      formData,
      { headers: { 'Content-Type': 'multipart/form-data' }, timeout: 120000 },
    );
  },
  /** 最终图片角色选择历史（is_current=1 在前，替换历史保留） */
  finalImages: (id: number) =>
    apiClient.get<{ items: MediaRequestFinalImageItem[]; count: number }>(
      `/media-requests/${id}/final-images`,
    ),
  /** 保存最终图片角色选择（Listing MAIN/SIZE；A+ BRAND_BANNER；同角色旧选择保留历史） */
  saveFinalImage: (id: number, role_code: string, asset_id: number) =>
    apiClient.post<{ success: boolean; data: MediaRequestFinalImageItem }>(
      `/media-requests/${id}/final-images`,
      { role_code, asset_id },
    ),
  /** 待上传 → 真实调用 Amazon（飞书 RPA）/ Ozon（Seller API）上传；
   * confirm_language_mismatch=true 表示已确认「视频语言与目标站点语言不匹配」警告；
   * confirm_language_unknown=true 表示已确认「无法识别视频语言」提醒 */
  upload: (id: number, confirmLanguageMismatch = false, confirmLanguageUnknown = false, storeId?: number) =>
    apiClient.post<{ success: boolean; message: string; data?: Record<string, unknown>; item?: MediaRequestItem }>(
      `/media-requests/${id}/upload`,
      {
        confirm_language_mismatch: confirmLanguageMismatch,
        confirm_language_unknown: confirmLanguageUnknown,
        ...(storeId ? { store_id: storeId } : {}),
      },
    ),
  /** 未绑定产品单据上传时可选店铺（按任务站点匹配 Amazon 店铺） */
  uploadStores: (id: number) =>
    apiClient.get<{
      success: boolean;
      data: {
        asin: string;
        site: string;
        stores: { id: number; name: string; site: string; ziniao_account: string; ziniao_start_name?: string; has_ziniao: boolean }[];
      };
    }>(`/media-requests/${id}/upload-stores`),
  /** 标记已完成：RPA 置为「已有图片需人工处理」后，人工确认完成收尾 */
  markCompleted: (id: number) =>
    apiClient.post<{ success: boolean; message: string; item?: MediaRequestItem }>(
      `/media-requests/${id}/mark-completed`,
    ),
};

/** 媒体检测中心：检测结果 / 手动与文件检测 / 一键申请建单 */
export interface MediaCheckResultItem {
  id: number
  product_code: string
  asin: string
  site: string
  status: string
  has_video: boolean
  image_count: number
  has_aplus: boolean
  aplus_modules: number
  video_state: string
  image_state: string
  aplus_state: string
  /** 店铺名（多个用、连接，按 ASIN 反查） */
  stores?: string
  detail: string
  checked_at: string
}

export interface MediaCheckRun {
  id: number
  status: string
  scanned: number
  total_targets: number
  trigger_type: string
  finished_at?: string
  summary?: string | null
}

export const mediaCheckApi = {
  /** 最近一次检测结果（分页） */
  results: (params: { keyword?: string; site?: string; state?: string; page?: number; page_size?: number }) =>
    apiClient.get<{ success: boolean; data: { items: MediaCheckResultItem[]; total: number; run: MediaCheckRun | null } }>(
      "/media-check/results",
      { params },
    ),
  /** 检测批次进度 */
  run: (id: number) =>
    apiClient.get<{ success: boolean; data: MediaCheckRun & { started_at?: string } }>(`/media-check/runs/${id}`),
  /** 手动检测：all / selected / single / undetected（all 时可带店铺/状态筛选） */
  scan: (data: {
    mode: "all" | "selected" | "single" | "undetected";
    targets?: { asin: string; site: string }[];
    stores?: number[];
    sites?: string[];
    statuses?: string[];
    /** 检测完成后自动按缺失项生成「待提交」任务 */
    auto_create?: boolean;
  }) =>
    apiClient.post<{ success: boolean; data: { run_id: number; count: number } }>("/media-check/scan", data),
  /** 上传 Excel（ASIN + 站点）检测 */
  scanUpload: (file: File) => {
    const fd = new FormData()
    fd.append("file", file)
    return apiClient.post<{ success: boolean; data: { run_id: number; count: number; invalid: { row: number; asin: string; reason: string }[] } }>(
      "/media-check/scan-upload",
      fd,
      { headers: { "Content-Type": "multipart/form-data" } },
    )
  },
  /** 下载「上传文件检测」Excel 模板（ASIN + 站点） */
  downloadTemplate: () =>
    apiClient.get("/media-check/template", { responseType: "blob" }),
  /** 一键申请：按缺失项生成「待提交」任务（批量时每行可带各自 types） */
  apply: (data: { rows: { asin: string; site: string; types?: string[] }[]; types?: string[] }) =>
    apiClient.post<{ success: boolean; data: { created: any[]; skipped: any[]; messages: string[] } }>(
      "/media-check/apply",
      data,
    ),
}

/** 系统设置-定时任务设置 */
export interface SchedulerJobParamDef {
  key: string
  label: string
  type: "select" | "number" | "boolean" | "text"
  default?: any
  options?: { value: any; label: string }[]
  min?: number
  max?: number
}

export interface SchedulerJobConfig {
  id: string
  name: string
  group: string
  /** 任务详细描述 */
  desc?: string
  enabled: boolean
  trigger: {
    type: "cron" | "interval"
    hour?: number | string
    minute?: number
    day?: number | string
    day_of_week?: string
    month?: number | string
    hours?: number
    minutes?: number
    seconds?: number
  }
  params: Record<string, any>
  param_defs: SchedulerJobParamDef[]
  next_run_time?: string | null
  /** 自定义任务（用户自建实例，可删除） */
  custom?: boolean
  /** 自定义任务执行的基础任务类型 */
  base?: string
}

export const schedulerSettingsApi = {
  jobs: () => apiClient.get<{ success: boolean; data: SchedulerJobConfig[] }>("/scheduler/jobs"),
  update: (jobId: string, data: { enabled?: boolean; trigger?: SchedulerJobConfig["trigger"]; params?: Record<string, any> }) =>
    apiClient.put<{ success: boolean; data: SchedulerJobConfig }>(`/scheduler/jobs/${jobId}`, data),
};

export const videoBindingApi = {
  /** 直接绑定至产品（ai_video:use）；绑定审核页已取消，提交即写入产品详情 */
  submit: (data: { product_id: number; video_url: string; source?: string; media_type?: "video" | "image"; task_title?: string }) =>
    apiClient.post<{ success: boolean; message: string }>("/video-bindings", data),
  /** 申请列表（media_task:center 媒体任务中心），status 不传查全部；status_counts 为各状态计数（页签括号展示） */
  getList: (params: { status?: string; search?: string; page?: number; page_size?: number }) =>
    apiClient.get<{
      success: boolean;
      data: {
        items: VideoBindingRequest[];
        total: number;
        status_counts?: { pending: number; approved: number; rejected: number; all: number };
      };
    }>(
      "/video-bindings",
      { params },
    ),
  /** 待审核数量（首页视频机器人KPI卡片，media_task:center） */
  getPendingCount: () =>
    apiClient.get<{ success: boolean; pending_count: number }>("/video-bindings/pending-count"),
  /** 通过申请并真正绑定视频 */
  approve: (id: number) =>
    apiClient.post<{ success: boolean; message: string }>(`/video-bindings/${id}/approve`),
  /** 拒绝申请（可带原因） */
  reject: (id: number, reason?: string) =>
    apiClient.post<{ success: boolean; message: string }>(`/video-bindings/${id}/reject`, { reason }),
  getAmazonSkus: (productId: number) =>
    apiClient.get<{ success: boolean; data: { items: AmazonSkuEntry[] } }>(
      "/video-bindings/amazon-skus",
      { params: { product_id: productId } },
    ),
  /** 视频直传飞书多维表 SKU 记录（记录数=视频数×SKU数；video_urls 多视频或 video_url 单视频） */
  uploadSkuToFeishu: (data: {
    product_id: number;
    video_url?: string;
    video_urls?: string[];
    items: { pp_id: number; store_id: number }[];
  }) =>
    apiClient.post<{
      success: boolean;
      message: string;
      data?: { success: number; failed: number; errors: string[] };
    }>("/video-bindings/feishu-sku-upload", data),
  /** 产品 AMAZON+OZON 平台 SKU×店铺列表（视频统一上传数据源，分平台返回） */
  getPlatformSkus: (productId: number) =>
    apiClient.get<{
      success: boolean;
      data: {
        amazon: PlatformSkuEntry[];
        ozon: PlatformSkuEntry[];
        feishu_video_configured: boolean;
        ozon_trace_configured: boolean;
      };
    }>("/video-bindings/platform-skus", { params: { product_id: productId } }),
  /** 视频统一上传：按勾选 SKU 平台自动路由（amazon→飞书RPA，ozon→attributes/update+飞书留痕） */
  uploadSkuVideos: (data: {
    product_id: number;
    video_url?: string;
    video_urls?: string[];
    items: { pp_id: number; store_id: number }[];
    /** 已确认「视频语言与目标站点语言不匹配」警告后重试 */
    confirm_language_mismatch?: boolean;
    /** 已确认「无法识别视频语言」提醒后重试 */
    confirm_language_unknown?: boolean;
  }) =>
    apiClient.post<{
      success: boolean;
      message: string;
      data?: {
        amazon?: { success?: number; failed?: number; errors?: string[]; error?: string } | null;
        ozon?: {
          results?: OzonUploadResult[];
          batch_no?: string;
          feishu_traced?: boolean;
          trace?: { success?: number; failed?: number; errors?: string[] } | null;
        } | null;
      };
    }>("/video-bindings/sku-video-upload", data),
  /** 查询 Ozon 视频任务处理结果（终态时自动回写飞书留痕表） */
  getOzonUploadStatus: (tasks: { store_id: number; task_id: number; batch_no?: string }[]) =>
    apiClient.post<{ success: boolean; data: { results: OzonTaskStatusResult[] } }>(
      "/video-bindings/ozon-upload-status",
      { tasks },
    ),
};

// ========== Finance API（财务机器人） ==========
export interface FinanceRecordItem {
  id: number;
  category: string;
  categoryId: number | null;
  subCategoryId: number | null;
  subCategoryName: string;
  flowType: "收入" | "支出";
  status?: string; // 后端已接入；旧数据为空时前端按收支类型给演示状态
  recordDate: string;
  amount: number;
  description: string;
  createdBy: string;
  createdAt: string | null;
}

export const financeApi = {
  /** 查询财务流水（按板块/日期范围过滤），附带二级分类名 */
  list: (params: { category?: string; start_date?: string; end_date?: string }) =>
    apiClient.get<{ success: boolean; data: FinanceRecordItem[] }>("/finance/records", { params }),
  /** 登记一条财务流水（挂分类 ID，可带状态） */
  create: (data: {
    category_id: number;
    sub_category_id?: number;
    flow_type: string;
    record_date: string;
    amount: number;
    description?: string;
    status?: string;
  }) =>
    apiClient.post<{ success: boolean; data: FinanceRecordItem }>("/finance/records", data),
  /** 编辑财务流水（全量可选字段） */
  update: (id: number, data: {
    record_date?: string;
    amount?: number;
    flow_type?: string;
    category_id?: number | null;
    sub_category_id?: number | null;
    description?: string;
    status?: string;
  }) =>
    apiClient.put<{ success: boolean; data: FinanceRecordItem }>(`/finance/records/${id}`, data),
  /** 更新流水状态（表格状态 Tag 快捷编辑） */
  updateStatus: (id: number, status: string) =>
    apiClient.patch<{ success: boolean; data: { id: number; status: string } }>(`/finance/records/${id}/status`, { status }),
  /** 删除财务流水（软删除） */
  remove: (id: number) =>
    apiClient.delete<{ success: boolean; data: { id: number } }>(`/finance/records/${id}`),
  /** 查询流水附件列表 */
  listAttachments: (recordId: number) =>
    apiClient.get<{ success: boolean; data: FinanceAttachmentItem[] }>(`/finance/records/${recordId}/attachments`),
  /** 上传流水附件（multipart 多文件，图片/PDF） */
  uploadAttachments: (recordId: number, files: File[]) => {
    const fd = new FormData();
    files.forEach(f => fd.append("files", f));
    return apiClient.post<{ success: boolean; data: FinanceAttachmentItem[] }>(
      `/finance/records/${recordId}/attachments`, fd,
      { headers: { "Content-Type": "multipart/form-data" } },
    );
  },
  /** 删除单个附件（软删 + 清理 TOS 文件） */
  removeAttachment: (attId: number) =>
    apiClient.delete<{ success: boolean; data: { id: number } }>(`/finance/attachments/${attId}`),
  /** 收款人常用标签：查询（租户首访自动种子演示标签） */
  listPayeeTags: () =>
    apiClient.get<{ success: boolean; data: FinancePayeeTagItem[] }>("/finance/payee-tags"),
  /** 收款人常用标签：新增（同名幂等） */
  addPayeeTag: (name: string) =>
    apiClient.post<{ success: boolean; data: FinancePayeeTagItem }>("/finance/payee-tags", { name }),
};

// ========== Finance Categories API（财务机器人分类，一级+二级共用一张表） ==========
export interface FinancePayeeTagItem {
  id: number;
  name: string;
}

export interface FinanceAttachmentItem {
  id: number;
  recordId: number;
  fileName: string;
  fileType: 'image' | 'pdf';
  fileUrl: string;
  fileSize: number | null;
}

export interface FinanceCategoryItem {
  id: number;
  parentId: number | null; // null=一级分类
  name: string;
  sort: number;
  isSystem: boolean;
  remark: string;
  icon: string;
  color: string;
}

export const financeCategoryApi = {
  /** 查询分类平铺列表（租户首次访问自动初始化种子数据） */
  list: () =>
    apiClient.get<{ success: boolean; data: FinanceCategoryItem[] }>("/finance/categories"),
  /** 新增分类（parentId 为空=一级分类） */
  create: (data: { name: string; parent_id?: number | null; sort?: number }) =>
    apiClient.post<{ success: boolean; data: FinanceCategoryItem }>("/finance/categories", data),
  /** 编辑分类（重命名/排序；一级改名会同步流水冗余文本） */
  update: (id: number, data: { name?: string; sort?: number; remark?: string }) =>
    apiClient.put<{ success: boolean; data: FinanceCategoryItem }>(`/finance/categories/${id}`, data),
  /** 批量调整排序（ids 按新顺序排列） */
  reorder: (ids: number[]) =>
    apiClient.put<{ success: boolean }>("/finance/categories/reorder", { ids }),
  /** 删除分类（内置分类/有子级/被流水引用会被后端拦截） */
  /** 删除分类；reassign=true 时先把引用流水归入「其他」分类再删除。
   *  未带 reassign 且被引用时返回 409：detail = { code, count, samples } */
  remove: (id: number, reassign?: boolean) =>
    apiClient.delete<{ success: boolean; data: { id: number; reassigned: boolean } }>(
      `/finance/categories/${id}`,
      reassign ? { params: { reassign: true } } : undefined,
    ),
};
export const aiCreationApi = {
  /** 新方案：一次生成产品信息卡 + 3 套口播视频提示词方案。
 * 生成耗时 1~5 分钟以上，走 SSE 流式响应（15 秒心跳）防止网关读超时 504 */
  generateVoiceoverPlans: (files: File[], params: VoiceoverPlanParams) => {
    const formData = new FormData();
    files.forEach((file) => formData.append("files", file));
    formData.append("duration", String(params.duration));
    formData.append("target_market", params.target_market);
    formData.append(
      "voiceover_language",
      params.voiceover_language === "auto" ? "自动" : params.voiceover_language,
    );
    formData.append("video_type", params.video_type || "口播带货");
    formData.append("aspect_ratio", params.aspect_ratio);
    formData.append("product_name", params.product_name || "");
    if (params.specified_types?.length) {
      formData.append("specified_types", params.specified_types.join("、"));
    }
    if (params.avoid_types?.length) {
      formData.append("avoid_types", params.avoid_types.join("、"));
    }
    if (params.style_preference) {
      formData.append("style_preference", params.style_preference);
    }
    if (params.confirmed_card) {
      formData.append("confirmed_card", params.confirmed_card);
    }

    const readSse = async (resp: Response) => {
      const reader = resp.body!.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let result: { success: boolean; data: VoiceoverPlanResult } | null = null;
      const handleFrame = (frame: string) => {
        const dataLine = frame
          .split("\n")
          .find((l) => l.startsWith("data:"));
        if (!dataLine) return; // 心跳帧（: ping）没有 data 行
        const payload = JSON.parse(dataLine.slice(5).trim());
        if (payload.detail) {
          const err: any = new Error(payload.detail);
          err.response = { data: { detail: payload.detail } };
          throw err;
        }
        result = payload;
      };
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const frames = buffer.split("\n\n");
        buffer = frames.pop() || "";
        for (const frame of frames) handleFrame(frame);
      }
      if (buffer.trim()) handleFrame(buffer);
      if (!result) throw new Error("方案生成中断，请重试");
      return result;
    };

    const token = localStorage.getItem("token");
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 960000);
    return fetch(`${API_BASE}/ai-creation/generate-voiceover-plans`, {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : undefined,
      body: formData,
      signal: controller.signal,
    })
      .then(async (resp) => {
        clearTimeout(timer);
        if (!resp.ok || !resp.body) {
          // 非 200（401/400 等校验错误）：保持与 axios 错误结构兼容
          let detail = `请求失败（${resp.status}）`;
          try {
            const j = await resp.json();
            detail = j.detail || detail;
          } catch {
            /* 忽略解析失败 */
          }
          const err: any = new Error(detail);
          err.response = { status: resp.status, data: { detail } };
          throw err;
        }
        return { data: await readSse(resp) };
      })
      .catch((e: any) => {
        if (e?.name === "AbortError") {
          const err: any = new Error("AI 生成超时，请稍后重试");
          err.response = { data: { detail: err.message } };
          throw err;
        }
        throw e;
      })
      .finally(() => clearTimeout(timer));
  },
  /** 代理取图：图片 URL 浏览器直连被 CORS 拦截时（如 TOS 桶未配置跨域），由后端代取图片字节 */
  proxyImage: (url: string) =>
    apiClient.get<Blob>("/ai-creation/proxy-image", {
      params: { url },
      responseType: "blob",
      timeout: 60000,
    }),
  /** 立即生成：提交 MiniMax H3 视频生成任务（长时间生成，立即返回任务记录） */
  generateVideo: (files: File[], params: GenerateVideoParams) => {
    const formData = new FormData();
    files.forEach((file) => formData.append("files", file));
    formData.append("prompt", params.prompt);
    formData.append("duration", String(params.duration));
    formData.append("resolution", params.resolution);
    formData.append("ratio", params.ratio);
    formData.append("model", params.model);
    formData.append("market", params.market);
    formData.append(
      "voiceover_language",
      params.voiceover_language === "auto" ? "自动" : params.voiceover_language,
    );
    formData.append("video_type", params.video_type || "口播带货");
    formData.append("title", params.title);
    formData.append("product_code", params.product_code || "");
    formData.append("product_name", params.product_name || "");
    return apiClient.post<{ success: boolean; data: AIVideoTask }>(
      "/ai-creation/generate-video",
      formData,
      {
        headers: { "Content-Type": "multipart/form-data" },
        timeout: 300000,
      },
    );
  },
  /** 视频生成任务列表（分页 + 关键词搜索 + 绑定状态筛选 + 视频类型筛选，含状态与成片地址） */
  listVideoTasks: (
    page = 1,
    pageSize = 20,
    keyword = "",
    bindStatus: "all" | "bound" | "unbound" = "all",
    videoType: "all" | "口播带货" | "产品展示" = "all",
  ) =>
    apiClient.get<{ success: boolean; data: { items: AIVideoTask[]; total: number } }>(
      "/ai-creation/video-tasks",
      { params: { page, page_size: pageSize, keyword, bind_status: bindStatus, video_type: videoType } },
    ),
  /** 单个视频任务详情（含列表接口不返回的 H3 提示词长文本） */
  getVideoTask: (taskId: number) =>
    apiClient.get<{ success: boolean; data: AIVideoTask }>(
      `/ai-creation/video-tasks/${taskId}`,
    ),
  /** 下载成片（后端代理 TOS，文件名：产品名称_视频类型_站点.mp4） */
  downloadVideoTask: (taskId: number) =>
    apiClient.get(`/ai-creation/video-tasks/${taskId}/download`, {
      responseType: "blob",
    }),
  /** 删除视频生成任务记录 */
  deleteVideoTask: (taskId: number) =>
    apiClient.delete<{ success: boolean }>(`/ai-creation/video-tasks/${taskId}`),
  /** 更新生成历史的品名（任务标题），product_name 有值时同步更新 */
  updateVideoTask: (
    taskId: number,
    data: { title: string; product_name?: string },
  ) =>
    apiClient.put<{ success: boolean; data: AIVideoTask }>(
      `/ai-creation/video-tasks/${taskId}`,
      data,
    ),
  /** 取消排队中/生成中的视频生成任务（同步移除/中断 ComfyUI 任务） */
  cancelVideoTask: (taskId: number) =>
    apiClient.post<{ success: boolean; message: string }>(
      `/ai-creation/video-tasks/${taskId}/cancel`,
    ),
  /** 智能恢复失败的视频任务：先查 ComfyUI history/queue，能接续就不重新提交。
   *  action="resumed" 已接续原任务（后台收片回填）；action="resubmit" 需走重新提交流程 */
  prioritizeVideoTask: (taskId: number, mode: "interrupt" | "wait") =>
    apiClient.post<{ success: boolean; action: string; message: string }>(
      `/ai-creation/video-tasks/${taskId}/prioritize`,
      { mode },
    ),
  /** 智能重试失败的视频任务（原记录重试）：能接续 ComfyUI 就接续收片，
   *  否则服务端直接取历史参考图原位重新提交，无需前端取图 */
  recoverVideoTask: (taskId: number) =>
    apiClient.post<{ success: boolean; action: "resumed" | "resubmit"; message: string }>(
      `/ai-creation/video-tasks/${taskId}/recover`,
    ),
  /** 提交变高清申请（进入待审批，审批通过后才下载/上传/入队/轮询） */
  createUpscaleTask: (params: {
    title: string;
    source_video_url: string;
    source_width?: number;
    source_height?: number;
    scale: number;
    /** 申请备注（选填）：满足月销量门槛的 SKU 或其他说明 */
    remark?: string;
  }) =>
    apiClient.post<{ success: boolean; message?: string; data: VideoUpscaleTask }>(
      "/ai-creation/upscale-tasks",
      params,
      { timeout: 300000 },
    ),
  /** 超分任务/申请列表（分页 + 标题搜索 + 绑定状态/审批状态筛选） */
  listUpscaleTasks: (
    page = 1,
    pageSize = 20,
    keyword = "",
    bindStatus: "all" | "bound" | "unbound" = "all",
    approvalStatus: "all" | "pending" | "approved" | "rejected" = "all",
  ) =>
    apiClient.get<{
      success: boolean;
      data: { items: VideoUpscaleTask[]; total: number; approval_counts?: Record<string, number> };
    }>("/ai-creation/upscale-tasks", {
      params: {
        page,
        page_size: pageSize,
        keyword,
        bind_status: bindStatus,
        approval_status: approvalStatus,
      },
    }),
  /** 审批通过变高清申请（通过后立即进入排队处理） */
  approveUpscaleTask: (taskId: number) =>
    apiClient.post<{ success: boolean; message: string; data: VideoUpscaleTask }>(
      `/ai-creation/upscale-tasks/${taskId}/approve`,
    ),
  /** 批量通过变高清申请（勾选多条一次性审批） */
  batchApproveUpscaleTasks: (ids: number[]) =>
    apiClient.post<{ success: boolean; processed: number; skipped: number; message: string }>(
      "/ai-creation/upscale-tasks/batch-approve",
      { ids },
    ),
  /** 批量驳回变高清申请（统一驳回原因，选填） */
  batchRejectUpscaleTasks: (ids: number[], reason = "") =>
    apiClient.post<{ success: boolean; processed: number; skipped: number; message: string }>(
      "/ai-creation/upscale-tasks/batch-reject",
      { ids, reason },
    ),
  /** 驳回变高清申请 */
  rejectUpscaleTask: (taskId: number, reason = "") =>
    apiClient.post<{ success: boolean; message: string; data: VideoUpscaleTask }>(
      `/ai-creation/upscale-tasks/${taskId}/reject`,
      { reason },
    ),
  /** 申请人撤销待审批的高清申请 */
  withdrawUpscaleTask: (taskId: number) =>
    apiClient.post<{ success: boolean; message: string }>(
      `/ai-creation/upscale-tasks/${taskId}/withdraw`,
    ),
  /** 待审批的高清申请数量 */
  getUpscalePendingCount: () =>
    apiClient.get<{ success: boolean; pending_count: number }>(
      "/ai-creation/upscale-tasks/pending-count",
    ),
  /** 删除超分任务 */
  deleteUpscaleTask: (taskId: number) =>
    apiClient.delete<{ success: boolean }>(`/ai-creation/upscale-tasks/${taskId}`),
  /** 取消排队中/处理中的超分任务（同步移除/中断 ComfyUI 任务） */
  cancelUpscaleTask: (taskId: number) =>
    apiClient.post<{ success: boolean; message: string }>(
      `/ai-creation/upscale-tasks/${taskId}/cancel`,
    ),
  /** 超分排队任务插队（mode: interrupt=取消当前执行中任务立即执行 / wait=当前任务完成后立即执行） */
  prioritizeUpscaleTask: (taskId: number, mode: "interrupt" | "wait") =>
    apiClient.post<{ success: boolean; action: string; message: string }>(
      `/ai-creation/upscale-tasks/${taskId}/prioritize`,
      { mode },
    ),
  /** 重试失败的超分任务：在原记录上重置状态并重新入队 */
  retryUpscaleTask: (taskId: number) =>
    apiClient.post<{ success: boolean; message: string; data: VideoUpscaleTask }>(
      `/ai-creation/upscale-tasks/${taskId}/retry`,
    ),
  /** 下载超分任务视频（target: result=超分结果 / source=源视频），blob 流式下载 */
  downloadUpscaleVideo: (taskId: number, target: "result" | "source") =>
    apiClient.get(`/ai-creation/upscale-tasks/${taskId}/download`, {
      params: { target },
      responseType: "blob",
      timeout: 600000,
    }),
  /** 绑定视频至产品详情（最多 6 个，超出报「产品已达到视频上限」） */
  bindProductVideo: (productId: number, videoUrl: string) =>
    apiClient.post<{ success: boolean; data: { videos: string[] } }>(
      `/products/${productId}/videos`,
      { video_url: videoUrl },
    ),
  /** 旧方案：仅识别商品信息 */
  analyzeProduct: (files: File[]) => {
    const formData = new FormData();
    files.forEach((file) => formData.append("files", file));
    return apiClient.post<{ success: boolean; data: AmazonProductAnalysisResult }>(
      "/ai-creation/analyze-product",
      formData,
      {
        headers: { "Content-Type": "multipart/form-data" },
        timeout: 300000,
      },
    );
  },
  generateVideoConcepts: (
    product_profile: AmazonProductAnalysisResult,
    market: VideoMarket = "US",
    duration: VideoDuration = 15,
    previous_concepts?: VideoConcept[],
    aspect_ratio: VideoRatio = "9:16",
  ) =>
    apiClient.post<{ success: boolean; data: VideoConcept[] }>(
      "/ai-creation/generate-video-concepts",
      { product_profile, market, duration, previous_concepts, aspect_ratio },
      { timeout: 300000 },
    ),
  generateVideoPrompts: (product_profile: AmazonProductAnalysisResult, concepts: VideoConcept[]) =>
    apiClient.post<{ success: boolean; data: VideoPrompt[] }>(
      "/ai-creation/generate-video-prompts",
      { product_profile, concepts },
      { timeout: 300000 },
    ),
};

export const tagsApi = {
  list: (params?: {
    asin?: string;
    account?: string;
    tag_type?: string;
    keyword?: string;
    page?: number;
    page_size?: number;
  }) => apiClient.get("/tags", { params }),
  // 行级作用域：account 指定店铺行（汇总行会展开到其共享库存子行）；空串=该 ASIN 全部店铺
  setForceReplenish: (asin: string, reason: string, sku?: string, account?: string) =>
    apiClient.post("/tags/force-replenish", {
      asin,
      reason,
      sku: sku || "",
      account: account || "",
    }),
  clearForceReplenish: (asin: string, account?: string) =>
    apiClient.delete(`/tags/force-replenish/${encodeURIComponent(asin)}`, {
      params: { account: account || "" },
    }),
  setHoliday: (asin: string, holidayValue: string, sku?: string, account?: string) =>
    apiClient.post("/tags/holiday", {
      asin,
      holiday_value: holidayValue,
      sku: sku || "",
      account: account || "",
    }),
  unlockHoliday: (
    asin: string,
    holidayValue: string,
    clear?: boolean,
    account?: string,
  ) =>
    apiClient.post("/tags/holiday/unlock", {
      asin,
      holiday_value: holidayValue,
      clear: !!clear,
      account: account || "",
    }),
  runAutoTagging: () => apiClient.post("/tags/auto-tagging/run"),
  previewMatch: (asin?: string, keywords?: string[]) =>
    apiClient.post("/tags/preview", { asin, keywords }),
  listLexicon: (params?: {
    holiday_name?: string;
    page?: number;
    page_size?: number;
  }) => apiClient.get("/tags/lexicon", { params }),
  addLexicon: (body: {
    holiday_name: string;
    keyword: string;
    match_type?: string;
    window_start?: string | null;
    window_end?: string | null;
  }) => apiClient.post("/tags/lexicon", body),
  // US-4 AC2：修改词库条目（只传需要改的字段；未传字段保持原值）
  updateLexicon: (
    entryId: number,
    body: {
      holiday_name?: string;
      keyword?: string;
      match_type?: string;
      site?: string;
      window_start?: string | null;
      window_end?: string | null;
      status?: number;
      remark?: string;
    },
  ) => apiClient.put(`/tags/lexicon/${entryId}`, body),
  deleteLexicon: (entryId: number) =>
    apiClient.delete(`/tags/lexicon/${entryId}`),
  listAudit: (params?: {
    asin?: string;
    source?: string;
    tag_type?: string;
    page?: number;
    page_size?: number;
  }) => apiClient.get("/tags/audit", { params }),
  getStartopStatus: () => apiClient.get("/tags/startop/status"),
  pullStartop: (beginDate?: string, endDate?: string) =>
    apiClient.post("/tags/startop/pull", {
      begin_date: beginDate,
      end_date: endDate,
    }),
  // F10 兜底通道：上传星拓定时报告导入词数据（幂等：文件哈希去重；仅 admin）
  importStartopReport: (file: File) => {
    const formData = new FormData();
    formData.append("file", file);
    return apiClient.post("/tags/startop/report-import", formData, {
      headers: { "Content-Type": "multipart/form-data" },
    });
  },
  getFilterConfig: () => apiClient.get("/tags/filter-config"),
  saveFilterConfig: (config: {
    negative_margin_threshold: number;
    tag_window_days: number;
  }) => apiClient.post("/tags/filter-config", config),
};

export interface AIImageLayout {
  /** 标识：preset:<内置id> 或 db:<素材id> */
  key: string;
  id: string | number;
  name: string;
  desc?: string;
  /** horizontal / vertical / square */
  ratio_tag?: string;
  /** 给模型的分区描述（上传版式为空，改走版式图） */
  structure?: string;
  /** 缩略图分区数据（归一化坐标） */
  zones?: { x: number; y: number; w: number; h: number; t: "img" | "txt" | "band" | "gap" }[];
  /** 生成用参考图地址（官方模板 / 上传素材） */
  image_url?: string;
  /** 列表缩略图地址（<=480px，仅展示，避免 240 张原图拖死首屏） */
  cover_url?: string;
  source?: "preset" | "upload" | "official";
  favorited?: boolean;
  favorite?: boolean;
  width?: number | null;
  height?: number | null;
}

/** 任务子项里记录的版式快照 */

export interface AIImageLayoutRef {
  key?: string;
  name?: string;
  source?: string;
  ratio_tag?: string;
  structure?: string;
  image_url?: string;
}

export interface AIImageResultItem {
  type: string;
  label: string;
  seq: number;
  status: "排队中" | "生成中" | "已完成" | "失败" | "已取消";
  url: string | null;
  error: string | null;
  /* A+ 类型的目标尺寸 [宽, 高]（主图类型为 null） */
  target_size?: number[] | null;
  /* 本次提交对应的 ComfyUI 工作流 prompt_id（旧记录可能没有） */
  prompt_id?: string;
  /* 生图时实际提交的完整提示词（落库，ComfyUI /history 过期后仍可查看） */
  final_prompt?: string | null;
  /* 本地 PE 优化后的提示词（生成完成时落库；中转站无此项） */
  enhanced_prompt?: string | null;
  /* 中文对照（中转站：AI 设计时一并产出，仅供阅读） */
  prompt_cn?: string | null;
  /* 提示词是否为 AI 按产品定制（false = 模板回退） */
  prompt_designed?: boolean;
  /* AI 从参考图清点出的件数清单（如 "red-and-white fishing bobbers x2"） */
  inventory?: string[] | null;
  /* A+ 该张使用的版式（内置版式 preset:xxx / 上传版式 db:id） */
  layout?: AIImageLayoutRef | null;
  /* 品牌A+横幅的品牌名（保留大小写） */
  brand_name?: string | null;
}

/** A+ 版式（官方推荐 / 我的 / 收藏） */

export interface AIImageTask {
  id: number;
  title: string;
  status: "排队中" | "生成中" | "处理中" | "已完成" | "部分完成" | "失败" | "已取消";
  creator_name: string;
  generation_types: string[];
  aspect_ratio: string;
  image_count: number;
  product_info: string;
  prompt: string;
  product_code: string;
  product_name: string;
  images: string[];
  result_images: AIImageResultItem[];
  /* 与 result_images 按下标一一对应的 ComfyUI prompt_id（旧记录兜底用） */
  comfy_prompt_ids?: string[];
  /* v2 分组参数 + 品牌设置 */
  aplus_type?: string | null;
  /* v2 为类型数组；v2.1 起为 {类型: 张数} 对象，前端两种形态都要兼容 */
  main_types?: string[] | Record<string, number>;
  main_aspect_ratio?: string | null;
  /** 生成通道：local=本地 Qwen Image 2.1 / relay=中转站 Nano Banana 2 / asset_compose=第四阶段真实素材合成 */
  provider?: "local" | "relay" | "asset_compose";
  provider_label?: string;
  brand_settings?: {
    main_color?: string;
    font_style?: string;
    custom_text?: string;
    country?: string;
    language?: string;
    platform?: string;
    /** A+ 画面文字：no_text=不出现文字（默认）/ with_text=允许 AI 排版文案 */
    text_mode?: string;
    /** 品牌A+横幅的品牌名（保留大小写） */
    brand_name?: string;
  } | null;
  cost_seconds: number | null;
  error_message: string | null;
  created_at: string;
  /** 进行中任务的排队排位（已完成/失败为 null）：排队中到底在等什么 */
  queue?: {
    stage: "comfy" | "relay";
    /** ComfyUI 队列前面还有几个任务 */
    ahead?: number | null;
    /** 本任务在 ComfyUI pending 中的排位（1 基） */
    position?: number | null;
    /** 同账号用户级队列里前面还有几单 */
    user_ahead?: number;
    comfy_running?: number | null;
    comfy_pending?: number | null;
    /** 后端拼好的中文说明，前端直接展示 */
    hint: string;
  } | null;
  /** 素材合成实验任务：当前阶段（抠图/场景设计/场景生成/合成排版/生成式融合） */
  stage?: string;
  /** 素材合成实验任务：阶段进度 0-100 */
  progress?: number | null;
  /** 素材合成实验任务：进行中中间产物预览（场景图/融合草稿），完成态为空 */
  preview_image?: string;
  /** 提示词变体：aplus_structured=板块化 / gpt_direct=GPT final_prompt 直连 */
  prompt_variant?: string | null;
  /** gpt_direct 引用的 A+ 设计方案 */
  concept_id?: string | null;
}

/** A+ 智能设计结果（GPT-5.6-terra 单方案） */
export interface AplusDesignResult {
  success: boolean;
  concept_id: string;
  version_number: number;
  design: {
    concept_name: string;
    strategy: string;
    strategy_score: number;
    strategy_scores?: Record<string, number>;
    marketing_objective: string;
    target_customer_need: string;
    concept_summary: string;
    content_narrative: string[];
    module_plan: {
      module_id: string;
      module_type: string;
      title: string;
      objective?: string;
      content: string;
      text_requirement?: string;
    }[];
    layout_plan: {
      layout_type: string;
      canvas_width: number;
      canvas_height: number;
      canvas_ratio?: string;
      visual_hierarchy: string[];
      regions: {
        region_id: string;
        role: string;
        x_percent: number;
        y_percent: number;
        width_percent: number;
        height_percent: number;
        visual_content?: string;
        text_content?: string;
        background?: string;
      }[];
    };
    product_facts: { fact: string; source: string }[];
    unknown_information?: string[];
    final_prompt: string;
    /** v4 第六阶段：图片类型（banner=高级A+ 单幅横幅 / module=普通A+ 内容组模块） */
    image_type?: 'banner' | 'module';
    /** 普通 A+ 内容组：逐张独立模块提示词（每张 970×600 一个营销任务） */
    sheet_prompts?: string[];
  };
  meta: {
    design_request_id: string;
    model: string;
    attempts: number;
    elapsed_seconds: number;
    final_prompt_sha256: string;
    final_prompt_chars: number;
    canvas: { aplus_type: string; width: number; height: number; ratio: string };
    target_market: string;
  };
}

export interface GradePoolItem {
  snapshot_id: number;
  asin: string;
  sku?: string;
  msku?: string;
  product_name?: string;
  account?: string;
  country?: string;
  summary_flag?: string;
  grade?: string | null;
  monthly_sales?: number | null;
  sales_source?: string | null;
  prev_grade?: string | null;
  computed_at?: string | null;
}

export interface GradePoolResult {
  items: GradePoolItem[];
  total: number;
  page: number;
  page_size: number;
  period?: string | null;
  distribution: Record<string, number>;
  /** 数据完整性提示（product_sales 覆盖率不足时后端下发） */
  integrity_warning?: string | null;
  grade_note?: string | null;
}

export interface GradeSummary {
  period?: string | null;
  distribution: Record<string, number>;
  total: number;
  fallback_ratio: number;
  integrity_warning?: string | null;
}

export const aiImageApi = {
  /** 生成类型与比例选项（比例以 ComfyUI 实时能力为准） */
  getOptions: () =>
    apiClient.get<{
      success?: boolean;
      generation_types: Record<string, string>;
      aspect_ratios: Record<string, string>;
      aspect_ratios_all?: Record<string, string>;
      /** size/desc 由服务端按 target_size 下发，前端不再写死尺寸与文案 */
      aplus_types?: Record<
        string,
        { label: string; gen_ratio: string; target_size: number[]; size?: string; desc?: string }
      >;
      main_types?: Record<string, string>;
      /** 主副图卡片说明（key 与 main_types 对应） */
      main_type_descriptions?: Record<string, string>;
      /** 场景图父项 + 两条子路径（不带人物 / 带人物） */
      scene_group?: {
        key: string;
        label: string;
        hint: string;
        variants: { key: string; label: string; hint: string }[];
      };
      brand_options?: {
        countries: string[];
        languages: string[];
        platforms: string[];
        font_styles: string[];
      };
      /** 品牌默认值（与后端 DEFAULT_BRAND_SETTINGS 同源） */
      brand_defaults?: { country?: string; language?: string; platform?: string };
      max_ref_images?: number;
      max_sheets_per_task?: number;
      /** 可选生成模型（本地 / 中转站） */
      providers?: { value: string; label: string; desc?: string; configured?: string }[];
      h3_base_url?: string;
    }>("/ai-image/options"),
  /** 按 prompt_id 查 ComfyUI 执行历史（原始提示词 + PE 优化后提示词） */
  getComfyHistory: (promptId: string) =>
    apiClient.get<{
      success?: boolean;
      prompt_id: string;
      found: boolean;
      original_prompt: string;
      enhanced_prompt: string;
    }>(`/ai-image/comfy-history/${promptId}`),
  /** 提交商品套图生成任务（后台生成，立即返回任务记录）
   *  idempotencyKey：同一份表单复用同一个 key，重复点击/重试不会产生第二单 */
  createTask: (
    files: File[],
    params: {
      title: string;
      generation_types?: string[];
      aspect_ratio?: string;
      image_count: number;
      product_info: string;
      prompt: string;
      product_code?: string;
      product_name?: string;
      /* v2 分组参数 */
      aplus_type?: string;
      main_types?: string[] | Record<string, number>;
      main_aspect_ratio?: string;
      brand_settings?: Record<string, string>;
      /** 生成通道：local=本地 Qwen Image 2.1 / relay=中转站 Nano Banana 2 */
      provider?: "local" | "relay";
      /** A+ 版式标识（preset:xxx / db:id），空=后端随机官方版式；品牌A+横幅忽略 */
      layout_ids?: string[];
      /** 品牌A+横幅必填的英文品牌名（保留大小写，2–20 字符） */
      brand_name?: string;
      /** 提示词变体：aplus_structured=A+ 板块化构造器 / gpt_direct=GPT final_prompt 原文直传 */
      prompt_variant?: string;
      /** gpt_direct 专用：引用的 A+ 设计方案 concept_id（可选，无方案时可手写提示词直连） */
      concept_id?: string;
      /** gpt_direct 专用：文本框当前提示词（方案回填后可编辑；非空时优先于方案原文） */
      final_prompt_text?: string;
    },
    idempotencyKey?: string,
  ) => {
    const formData = new FormData();
    files.forEach((file) => formData.append("files", file));
    formData.append("title", params.title);
    formData.append("generation_types", JSON.stringify(params.generation_types || []));
    formData.append("aspect_ratio", params.aspect_ratio || "1:1");
    formData.append("image_count", String(params.image_count));
    formData.append("product_info", params.product_info);
    formData.append("prompt", params.prompt);
    formData.append("product_code", params.product_code || "");
    formData.append("product_name", params.product_name || "");
    if (params.aplus_type) formData.append("aplus_type", params.aplus_type);
    if (params.main_types && Object.keys(params.main_types).length > 0)
      formData.append("main_types", JSON.stringify(params.main_types));
    if (params.main_aspect_ratio)
      formData.append("main_aspect_ratio", params.main_aspect_ratio);
    if (params.brand_settings && Object.keys(params.brand_settings).length)
      formData.append("brand_settings", JSON.stringify(params.brand_settings));
    if (params.provider) formData.append("provider", params.provider);
    formData.append("layout_ids", JSON.stringify(params.layout_ids || []));
    if (params.brand_name) formData.append("brand_name", params.brand_name);
    if (params.prompt_variant) formData.append("prompt_variant", params.prompt_variant);
    if (params.concept_id) formData.append("concept_id", params.concept_id);
    if (params.final_prompt_text) formData.append("final_prompt_text", params.final_prompt_text);
    return apiClient.post<AIImageTask>("/ai-image/tasks", formData, {
      headers: {
        "Content-Type": "multipart/form-data",
        ...(idempotencyKey ? { "Idempotency-Key": idempotencyKey } : {}),
      },
      timeout: 300000,
    });
  },
  /** A+ 智能设计（V2.0 后台任务化）：立即返回 design_request_id，
   *  GPT-5.6-terra 设计在服务端后台执行；切页后凭 design_request_id 轮询恢复 */
  designAplus: (
    files: File[],
    params: {
      product_info?: string;
      product_name?: string;
      brand_settings?: Record<string, string>;
      aplus_type?: string;
      /** 普通 A+ 内容组的模块张数（高级 A+ 恒为 1） */
      sheet_count?: number;
      extra?: string;
      no_text?: boolean;
      preferred_strategy?: string;
      exclude_strategies?: string[];
      layout_preference?: string;
      previous_concept_id?: string;
    },
  ): Promise<{ data: { success: boolean; design_request_id: string; concept_id: string; status: string } }> => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    fd.append("product_info", params.product_info || "");
    fd.append("product_name", params.product_name || "");
    if (params.brand_settings && Object.keys(params.brand_settings).length)
      fd.append("brand_settings", JSON.stringify(params.brand_settings));
    fd.append("aplus_type", params.aplus_type || "aplus_advanced");
    fd.append("sheet_count", String(params.sheet_count || 1));
    fd.append("extra", params.extra || "");
    fd.append("no_text", String(params.no_text !== false));
    fd.append("preferred_strategy", params.preferred_strategy || "");
    if (params.exclude_strategies?.length)
      fd.append("exclude_strategies", JSON.stringify(params.exclude_strategies));
    fd.append("layout_preference", params.layout_preference || "");
    fd.append("previous_concept_id", params.previous_concept_id || "");
    return apiClient.post<{
      success: boolean;
      design_request_id: string;
      concept_id: string;
      status: string;
    }>("/ai-image/aplus/design", fd, {
      headers: { "Content-Type": "multipart/form-data" },
      timeout: 120000,
    });
  },
  /** A+ 设计后台任务状态轮询（切页恢复用） */
  getAplusDesignStatus: (designRequestId: string) =>
    apiClient.get<{
      success: boolean;
      status: "designing" | "active" | "failed" | "superseded";
      concept_id: string;
      version_number: number;
      strategy: string | null;
      layout_type: string | null;
      gpt_model: string | null;
      error_message: string | null;
      design?: AplusDesignResult["design"];
      meta?: AplusDesignResult["meta"];
    }>(`/ai-image/aplus/design/status/${designRequestId}`),
  /** 读取已保存的 A+ 设计方案 */
  getAplusDesign: (conceptId: string) =>
    apiClient.get<{ success: boolean; concept_id: string; design: Record<string, unknown> }>(
      `/ai-image/aplus/design/${conceptId}`,
    ),
  // 旧「真实素材合成」独立链路已于 2026-11-30 退役（端点 410）：
  // 入口改走 createTask + prompt_variant，历史记录走主任务列表
  /** 套图生成任务列表（分页 + 关键词 + 状态 + 模式，状态/模式由服务端过滤保证分页自洽） */
  listTasks: (page = 1, pageSize = 20, keyword = "", status = "", mode = "") =>
    apiClient.get<{ items: AIImageTask[]; total: number }>("/ai-image/tasks", {
      params: { page, page_size: pageSize, keyword, status, mode },
    }),
  /** 单任务详情（轮询单条用，避免整页重复传输；mode 用于校验任务属于当前页面） */
  getTask: (taskId: number, mode = "") =>
    apiClient.get<AIImageTask>(`/ai-image/tasks/${taskId}`, { params: { mode } }),
  /** 取消排队中/生成中的任务 */
  cancelTask: (taskId: number) =>
    apiClient.post<{ success: boolean; message?: string }>(`/ai-image/tasks/${taskId}/cancel`),
  /** 排队任务插队：interrupt=取消当前执行中的任务立即执行 / wait=当前任务完成后立即执行 */
  prioritizeTask: (taskId: number, mode: "interrupt" | "wait") =>
    apiClient.post<{ action: string; message: string }>(
      `/ai-image/tasks/${taskId}/prioritize`,
      { mode },
    ),
  /** 重试失败子项（indices 缺省=全部失败项） */
  retryTask: (taskId: number, indices?: number[], mode = "") =>
    apiClient.post<{ retried: number; failed: string[] }>(
      `/ai-image/tasks/${taskId}/retry`,
      indices && indices.length ? { indices } : {},
      { params: { mode } },
    ),
  /** 打包下载全部已生成图片 */
  downloadZip: (taskId: number, mode = "") =>
    apiClient.get<Blob>(`/ai-image/tasks/${taskId}/download.zip`, {
      params: { mode },
      responseType: "blob",
      timeout: 300000,
    }),
  /** 删除套图生成任务记录 */
  deleteTask: (taskId: number) =>
    apiClient.delete<{ success: boolean }>(`/ai-image/tasks/${taskId}`),

  // ===== A+ 版式（选择排版 → 每种排版生成一张）=====
  /** 版式库：官方推荐 / 我的 / 收藏 */
  getLayouts: () =>
    apiClient.get<{
      presets: AIImageLayout[];
      mine: AIImageLayout[];
      favorites: AIImageLayout[];
      counts?: { official?: number; structural?: number; mine?: number };
      limit: number;
      ratio_tags: { value: string; label: string }[];
    }>("/ai-image/layouts"),
  /** 上传自己的版式参考图 */
  uploadLayout: (file: File, name = "") => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("name", name);
    return apiClient.post<AIImageLayout>("/ai-image/layouts/upload", fd, {
      headers: { "Content-Type": "multipart/form-data" },
      timeout: 120000,
    });
  },
  /** 收藏 / 取消收藏 */
  favoriteLayout: (key: string, favorite: boolean) =>
    apiClient.post<{ key: string; favorited: boolean }>("/ai-image/layouts/favorite", {
      key,
      favorite,
    }),
  /** 删除自己上传的版式 */
  deleteLayout: (id: number) =>
    apiClient.delete<{ ok: boolean }>(`/ai-image/layouts/${id}`),
  /** 保存版式结构描述（分区文字约束，留空=只用参考图） */
  saveLayoutStructure: (id: number, structure: string) =>
    apiClient.put<{ id: number; structure: string }>(`/ai-image/layouts/${id}/structure`, {
      structure,
    }),
  /** AI 读版式图生成结构描述草稿（不落库） */
  suggestLayoutStructure: (id: number) =>
    apiClient.post<{ id: number; structure: string; name?: string }>(
      `/ai-image/layouts/${id}/structure/suggest`,
      {},
      { timeout: 120000 },
    ),
};

// ==================== 产品月销量等级池 ====================

export interface GradePoolItem {
  snapshot_id: number;
  asin: string;
  sku?: string;
  msku?: string;
  product_name?: string;
  account?: string;
  country?: string;
  summary_flag?: string;
  grade?: string | null;
  monthly_sales?: number | null;
  sales_source?: string | null;
  prev_grade?: string | null;
  computed_at?: string | null;
  /** 新品保护标记（锚定首单/创建日期在 3 个月内；月销 0~10 时等级为 D 新品保护；合并行按四国最早锚点） */
  is_new?: boolean;
  /** Listing 首单时间（合并行=四国最早） */
  listing_first_order_at?: string | null;
  /** 是否为德/法/意/西 共享库存合并行（销量与等级 = 四国合计） */
  is_group?: boolean;
  /** 合并行覆盖的国家列表（普通行 = 单元素） */
  group_countries?: string[];
  /** 合并行覆盖的店铺列表（普通行 = 单元素） */
  group_accounts?: string[];
}

export interface GradePoolResult {
  items: GradePoolItem[];
  total: number;
  page: number;
  page_size: number;
  period?: string | null;
  distribution: Record<string, number>;
  /** 各档中「新品」的计数（D 档为新品保护等级） */
  distribution_new?: Record<string, number>;
  new_total?: number;
  /** 筛选候选：当前池口径内真实存在的国家（已排除父行与 GRADE_EXCLUDED_COUNTRIES） */
  countries?: string[];
  /** 筛选候选：当前池口径内真实存在的店铺 */
  accounts?: string[];
  /** 数据完整性提示（product_sales 覆盖率不足时后端下发） */
  integrity_warning?: string | null;
  grade_note?: string | null;
}

export interface GradeSummary {
  period?: string | null;
  distribution: Record<string, number>;
  total: number;
  fallback_ratio: number;
  integrity_warning?: string | null;
}

export interface GradeRecomputeStatus {
  is_running: boolean;
  period?: string | null;
  progress?: number;
  step?: string;
  started_at?: string | null;
  finished_at?: string | null;
  started_by?: string | null;
  result?: {
    ok?: boolean;
    rows?: number;
    elapsed_ms?: number;
    error?: string;
    [k: string]: unknown;
  } | null;
  error?: string | null;
}

export interface GradeRecomputeStartResult {
  started: boolean;
  reason?: "running" | "thread_failed" | null;
  message?: string;
  period?: string | null;
  status?: GradeRecomputeStatus;
}

export const gradeApi = {
  /** 等级池列表（可见性=库存页同口径；grade 逗号分隔多选） */
  getPool: (params: {
    keyword?: string;
    grade?: string;
    account?: string[];
    country?: string[];
    holiday_filter?: string;
    sort_field?: string;
    sort_order?: string;
    page?: number;
    page_size?: number;
  }) => apiClient.get<GradePoolResult>("/grades/pool", { params }),
  /** 六档统计 + 完整性提示 */
  getSummary: (params: {
    keyword?: string;
    grade?: string;
    account?: string[];
    country?: string[];
    holiday_filter?: string;
  }) => apiClient.get<GradeSummary>("/grades/summary", { params }),
  /** 启动后台重算（仅 admin，非阻塞；同租户运行中再次调用返回 started=false, reason=running） */
  recompute: (period?: string) =>
    apiClient.post<GradeRecomputeStartResult>("/grades/recompute", period ? { period } : undefined),
  /** 等级池后台重算状态（前端轮询） */
  getRecomputeStatus: () =>
    apiClient.get<GradeRecomputeStatus>("/grades/recompute-status"),
  /** 当前等级期与生成时间 */
  getPeriod: () => apiClient.get<{ period: string | null; computed_at: string | null }>("/grades/period"),
};

export const groupPermissionsApi = {
  // 群列表（含消息数、可见用户及权限）
  getList: () => apiClient.get("/group-permissions/"),
  // 获取指定群的可见用户及权限
  getMembers: (groupId: number) =>
    apiClient.get(`/group-permissions/${groupId}/members`),
  // 设置指定群的可见用户（全量覆盖）
  setMembers: (groupId: number, data: { user_ids: number[] }) =>
    apiClient.put(`/group-permissions/${groupId}/members`, data),
};

export const outingApi = {
  /** 外出申请列表：管理员可传 all 查看全员，普通员工仅本人 */
  list: (scope: "mine" | "all" = "mine") => apiClient.get("/oa/outing/requests", { params: { scope } }),
  create: (data: {
    outing_type: string;
    reason: string;
    start_at?: string;
    end_at?: string;
    address?: string;
    attachments?: string[];
  }) => apiClient.post("/oa/outing/requests", data),
  review: (id: number, data: { status: "已通过" | "已驳回"; approve_note?: string }) =>
    apiClient.patch(`/oa/outing/requests/${id}/review`, data),
  remove: (id: number) => apiClient.delete(`/oa/outing/requests/${id}`),
};

export const approvalApi = {
  getFlows: () => apiClient.get("/oa/approval/flows"),
  saveFlow: (bizType: string, data: { name?: string; steps: any[] }) =>
    apiClient.put(`/oa/approval/flows/${bizType}`, data),
  listInstances: (params: { scope?: string; biz_type?: string; status?: string; keyword?: string }) =>
    apiClient.get("/oa/approval/instances", { params }),
  getInstance: (id: number) => apiClient.get(`/oa/approval/instances/${id}`),
  approve: (id: number, comment = "") => apiClient.post(`/oa/approval/instances/${id}/approve`, { comment }),
  reject: (id: number, comment: string) => apiClient.post(`/oa/approval/instances/${id}/reject`, { comment }),
  withdraw: (id: number, comment = "") => apiClient.post(`/oa/approval/instances/${id}/withdraw`, { comment }),
  transfer: (id: number, to_username: string, comment = "") =>
    apiClient.post(`/oa/approval/instances/${id}/transfer`, { to_username, comment }),
  addSign: (id: number, usernames: string[], comment = "") =>
    apiClient.post(`/oa/approval/instances/${id}/add-sign`, { usernames, comment }),
  addCc: (id: number, usernames: string[], comment = "") =>
    apiClient.post(`/oa/approval/instances/${id}/cc`, { usernames, comment }),
  listCc: (onlyUnread = false) => apiClient.get("/oa/approval/cc", { params: { only_unread: onlyUnread } }),
  readCc: (ccId: number) => apiClient.post(`/oa/approval/cc/${ccId}/read`),
  stats: () => apiClient.get("/oa/approval/stats"),
  dashboard: () => apiClient.get("/oa/approval/dashboard"),
};

export default apiClient;
