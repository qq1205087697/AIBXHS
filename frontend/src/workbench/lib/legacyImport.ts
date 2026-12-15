/**
 * 旧版本地数据（IndexedDB）导入开关。
 *
 * 背景：改造前工作台把任务/图片/策划会话存在浏览器 IndexedDB，改造后改为服务端持久化。
 * 服务端持久化已全面生效，因此**默认不再弹窗询问导入**（旧库数据留在本机不删除）。
 *
 * 仍保留手动通道，供个别用户找回改造前未迁移的本机数据：
 *   打开工作台时在地址后加 `?importLegacy=1`，才会询问并上传。
 *
 * 幂等：图片按 client_key、任务/策划按 client_id 去重，重复导入不会产生副本。
 */
import * as legacy from './legacyIdb'
import { currentIdentity, importLegacySnapshot } from './db'
import type { AmazonPlannerSession, StoredImage, TaskRecord } from '../types'

/** 标记键按账号分桶：一台共用的电脑上，A 处理过不能让 B 跳过，也不能让 B 导入 A 的本机数据 */
function flagKey(): string {
  return `ai-studio-server-import-v1:${currentIdentity()}`
}

/** 仅手动触发：URL 带 ?importLegacy=1 */
function isManualImportRequested(): boolean {
  try {
    return new URLSearchParams(window.location.search).get('importLegacy') === '1'
  } catch {
    return false
  }
}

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
    const FLAG = flagKey()
    if (window.localStorage.getItem(FLAG) === 'done') return
    // 身份还没确定（拿不到 token）时不处理：否则可能把上一个账号的本机数据传到当前账号名下
    if (currentIdentity() === 'anon') return

    // 服务端已全量持久化：默认不询问、不导入，只打标记后静默跳过（本机旧库保留，不删）
    if (!isManualImportRequested()) {
      window.localStorage.setItem(FLAG, 'done')
      return
    }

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
        `取消则不导入，本机数据保留。`,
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
      // 导入成功后清掉本机旧库：数据已经在服务端，留着只会被下一个登录的账号再导一次
      await Promise.all([
        legacy.clearTasks().catch(() => undefined),
        legacy.clearAmazonPlannerSessions().catch(() => undefined),
        legacy.clearImages().catch(() => undefined),
      ])
      window.setTimeout(() => overlay.remove(), 4000)
    } catch (err) {
      overlay.update(`导入中断：${err instanceof Error ? err.message : String(err)}`)
      window.setTimeout(() => overlay.remove(), 6000)
    }
  } catch {
    /* 导入失败不影响主流程 */
  }
}
