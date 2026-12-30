/**
 * 媒体单据「复用配置」载入（V1.1）。
 *
 * 媒体任务中心资产卡片跳转 ?reuse_task=<task_client_id>&media_request_id=<id>：
 * App.tsx 模块加载时捕获到 sessionStorage，本组件在首页挂载时一次性消费：
 *   拉原任务详情（GET /api/ai-studio/tasks/{client_id}，payload 原文即 TaskRecord 形状）
 *   → 调 store.reuseConfig(task)——与工作台「已生成图片 → 复用配置」按钮完全相同的
 *   填参链路（prompt/参数/API 配置/输入图替换式恢复/隐藏风格参考/pendingTaskCategory）。
 *   单据 id 经 wb_media_request_id 在 submitTask 的 sticky 注入保持归集关联。
 * 不自动编排、不自动提交；读取后清掉 sessionStorage key，刷新不重复触发。
 */
import { useEffect } from 'react'
import { reuseConfig, useStore } from '../store'
import { authorizedFetch } from '../lib/aiStudioAuth'
import type { TaskRecord } from '../types'

export default function ReuseTaskLoader() {
  useEffect(() => {
    const consume = () => {
      let raw: string | null = null
      try {
        raw = window.sessionStorage.getItem('wb_reuse_task_id')
      } catch {
        raw = null
      }
      if (!raw) return
      // 读取后立即消费：刷新页面（URL 无参数）不会重复触发
      try {
        window.sessionStorage.removeItem('wb_reuse_task_id')
      } catch {
        /* ignore */
      }
      const taskId = raw
      // keep-alive 下二次进入时工作台可能停在 editor/tagger 视图：
      // 复用配置填的是首页输入，先切回首页
      try {
        if (window.location.hash && window.location.hash !== '#/' && window.location.hash !== '#') {
          window.location.hash = '#/'
        }
      } catch {
        /* ignore */
      }

      void (async () => {
        try {
          const resp = await authorizedFetch(`/api/ai-studio/tasks/${encodeURIComponent(taskId)}`)
          if (!resp.ok) throw new Error(`拉取原任务配置失败（HTTP ${resp.status}）`)
          const payload = await resp.json() as { data?: Partial<TaskRecord> }
          const detail = payload.data
          if (!detail) throw new Error('原任务数据为空')
          // get_task_detail 返回 payload 原文（TaskRecord 形状）+ input_assets/output_assets 元信息；
          // 补齐必填字段后交给与工作台相同的复用链路
          const task: TaskRecord = {
            id: detail.id || taskId,
            prompt: detail.prompt || '',
            params: detail.params || ({} as TaskRecord['params']),
            apiProvider: detail.apiProvider || 'openai',
            apiProfileId: detail.apiProfileId || '',
            apiProfileName: detail.apiProfileName || '',
            apiMode: detail.apiMode || 'images',
            apiModel: detail.apiModel || '',
            inputImageIds: detail.inputImageIds || [],
            maskTargetImageId: detail.maskTargetImageId ?? null,
            maskImageId: detail.maskImageId ?? null,
            outputImages: detail.outputImages || [],
            status: detail.status || 'done',
            error: detail.error ?? null,
            createdAt: detail.createdAt || Date.now(),
            finishedAt: detail.finishedAt ?? null,
            elapsed: detail.elapsed ?? null,
            category: detail.category ?? undefined,
            imageEditContext: detail.imageEditContext,
          }
          await reuseConfig(task)
        } catch (e) {
          useStore.getState().showToast(`复用配置失败：${e instanceof Error ? e.message : String(e)}`, 'error')
        }
      })()
    }

    // 两条触发路径：
    // 1. 挂载时检查（首次进入工作台：媒体中心已写好 sessionStorage）
    // 2. 'wb:reuse-task' 事件（keep-alive 下二次导航：工作台实例未重挂，由媒体中心派发）
    void consume()
    window.addEventListener('wb:reuse-task', consume)
    return () => window.removeEventListener('wb:reuse-task', consume)
  }, [])

  return null
}
