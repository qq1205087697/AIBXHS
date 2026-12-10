/**
 * 一次性把「本机浏览器里的旧数据」搬到服务器。
 *
 * 背景：改造前工作台把任务/图片/策划会话全存在 IndexedDB，用户已经攒下的
 * 历史不能因为换了数据层就消失。这里在登录态就绪后检查旧库，有数据就问一次，
 * 用户同意后逐张上传，完成后打标记，以后不再打扰。
 *
 * 幂等：图片按 client_key、任务/策划按 client_id 去重，重复导入不会产生副本。
 */
import * as legacy from './legacyIdb'
import { importLegacySnapshot } from './db'
import type { AmazonPlannerSession, StoredImage, TaskRecord } from '../types'

const FLAG = 'ai-studio-server-import-v1'

function makeOverlay() {
  const el = document.createElement('div')
  el.style.cssText = [
    'position:fixed', 'right:16px', 'bottom:16px', 'z-index:99999',
    'background:rgba(17,24,39,.92)', 'color:#fff', 'font-size:12px',
    'padding:10px 14px', 'border-radius:10px', 'box-shadow:0 8px 24px rgba(0,0,0,.25)',
    'max-width:320px', 'line-height:1.5', 'pointer-events:none',
  ].join(';')
  el.textContent = '正在导入本机历史…'
  document.body.appendChild(el)
  return {
    update(text: string) {
      el.textContent = text
    },
    remove() {
      el.remove()
    },
  }
}

export async function maybeImportLegacyData(): Promise<void> {
  try {
    if (window.localStorage.getItem(FLAG) === 'done') return

    const [tasks, sessions, images] = await Promise.all([
      legacy.getAllTasks().catch(() => [] as TaskRecord[]),
      legacy.getAllAmazonPlannerSessions().catch(() => [] as AmazonPlannerSession[]),
      legacy.getAllImages().catch(() => [] as StoredImage[]),
    ])

    if (!tasks.length && !sessions.length && !images.length) {
      window.localStorage.setItem(FLAG, 'done')
      return
    }

    const ok = window.confirm(
      `检测到本机浏览器里有改造前的历史数据：\n` +
        `· 图片 ${images.length} 张\n· 任务 ${tasks.length} 条\n· 策划会话 ${sessions.length} 条\n\n` +
        `是否现在上传到服务器？（只做一次，之后换电脑也能看到）\n` +
        `取消则保留在本机，下次打开会再问一次。`,
    )
    if (!ok) return

    const overlay = makeOverlay()
    try {
      const res = await importLegacySnapshot({
        tasks,
        sessions,
        images,
        onProgress: (done, total, phase) => {
          overlay.update(`正在导入本机历史（${phase}）：${done}/${total}`)
        },
      })
      overlay.update(`导入完成：图片 ${res.images} 张、任务 ${res.tasks} 条、策划 ${res.sessions} 条`)
      window.localStorage.setItem(FLAG, 'done')
      window.setTimeout(() => overlay.remove(), 4000)
    } catch (err) {
      overlay.update(`导入中断：${err instanceof Error ? err.message : String(err)}`)
      window.setTimeout(() => overlay.remove(), 6000)
    }
  } catch {
    /* 导入失败不影响主流程 */
  }
}
