/**
 * 与登录态绑定、切换账号必须清理的浏览器缓存。
 *
 * 背景（2026-12-09）：退出登录原先只清了 token / 用户缓存 / 权限缓存，
 * 但页签（sessionStorage: app-page-tabs）等键仍留着，同一个浏览器标签页
 * 换个账号登录后，会看到上一个账号打开过的页签、页面筛选项、上传图片等。
 *
 * 约定：
 * - 只清理「会跟着账号走」的数据；主题、语言等纯偏好设置**不在**清理范围内。
 * - 所有清理都吞异常：隐私模式 / 存储被禁用时不能影响退出登录主流程。
 */

/** localStorage 中随账号变化的键（theme 等偏好刻意不列入） */
const USER_SCOPED_LOCAL_KEYS = [
  'auth_user_cache',
  'auth_permissions_cache',
  'auth_401_log', // 401 诊断留痕，属上一个账号的排障信息
  'custom_platforms', // 自定义平台列表
  'feishuSyncStatus', // 进销存：飞书同步状态
  'overseasSyncStatus', // 进销存：海外仓同步状态
  'calcStatus', // 进销存：计算任务状态
];

/** 带账号/日期前缀的 localStorage 键：首页简报已读标记 briefing_seen_<user>_<date> */
const USER_SCOPED_LOCAL_PREFIXES = ['briefing_seen_'];

/** sessionStorage 中随账号变化的键（页签最典型） */
const USER_SCOPED_SESSION_KEYS = [
  'app-page-tabs', // MainLayout 打开的页签
  'product_management_session_filters_v1', // 商品管理筛选条件
  'ai_creation_plan_cache', // 媒体创作中心：产品信息卡与方案
  'briefing_weather_longgang', // 首页天气缓存
];

/** AI 创作中心上传图片缓存（IndexedDB），存的是 File 对象，换账号不能看到 */
const USER_SCOPED_IDB = 'ai_creation_img_cache';

/** 清理当前账号遗留的所有用户级缓存（不含 token，token 由调用方处理） */
export function clearUserScopedCache(): void {
  try {
    USER_SCOPED_LOCAL_KEYS.forEach((key) => localStorage.removeItem(key));
    if (USER_SCOPED_LOCAL_PREFIXES.length > 0) {
      const keys = Object.keys(localStorage);
      keys.forEach((key) => {
        if (USER_SCOPED_LOCAL_PREFIXES.some((prefix) => key.startsWith(prefix))) {
          localStorage.removeItem(key);
        }
      });
    }
  } catch {
    /* localStorage 不可用（隐私模式 / 存储被禁用）时忽略 */
  }

  try {
    USER_SCOPED_SESSION_KEYS.forEach((key) => sessionStorage.removeItem(key));
  } catch {
    /* 同上 */
  }

  try {
    // 只删库不等待回调：退出登录不阻塞跳转，删除失败也不影响登录流程
    indexedDB.deleteDatabase(USER_SCOPED_IDB);
  } catch {
    /* 不支持 IndexedDB 时忽略 */
  }
}
