/**
 * 前端功能开关（单一来源）
 *
 * AI_IMAGE_STUDIO_ENABLED
 * - false：AI生图（A+套图 / 主副图）页面已由「图片工作台」替代，菜单入口与路由下线；
 *   老地址 /ai-image、/ai-image-aplus、/ai-image-main 一律重定向到 /image-workbench。
 * - 后端 routers/ai_image.py 与 services/ai_image_service.py 未删除，仍在服务
 *   媒体任务中心的「图片类需求」（submit_image_task）与 AI视频的「AI 分析」（_card_to_text）。
 * - 回滚：把本常量改回 true 即可恢复菜单与路由，无需改其他文件。
 */
export const AI_IMAGE_STUDIO_ENABLED = false
