/**
 * 参考图地址解析器（刷新恢复用）。
 *
 * 背景：inputImages 随草稿持久化，但只保证 id 有效——刷新页面后进程内
 * imageCache / metaCache 已清空，dataUrl 也可能为空，此时直接渲染 <img> 会
 * 得到浏览器的「损坏图片」图标。
 *
 * 这里按 id 回服务端要 CDN 地址，并做三件事：
 * 1. 同步缓存命中直接返回，同一张图只解析一次；
 * 2. 40ms 窗口内合并同一批请求，N 张参考图只发 1 次 /assets?ids=；
 * 3. 失败不写缓存（网络抖动可重试），「服务端确认无图」才记 null。
 */
import { getImageMetas } from './db'

type Resolver = (src: string | null) => void

/** id → CDN 地址；null 表示服务端确认该资产没有可用地址 */
const resolvedCache = new Map<string, string | null>()
const waiting = new Map<string, Resolver[]>()
let queue = new Set<string>()
let timer: ReturnType<typeof setTimeout> | null = null

/** 同步读已解析结果（undefined = 还没解析过） */
export function peekResolvedImageSource(id: string): string | null | undefined {
  return resolvedCache.get(id)
}

/** 测试用：清空进程缓存与队列 */
export function resetImageSourceResolver() {
  resolvedCache.clear()
  waiting.clear()
  queue = new Set()
  if (timer) {
    clearTimeout(timer)
    timer = null
  }
}

function settle(id: string, src: string | null) {
  resolvedCache.set(id, src)
  const list = waiting.get(id)
  waiting.delete(id)
  list?.forEach((fn) => fn(src))
}

async function flush() {
  timer = null
  const ids = Array.from(queue)
  queue = new Set()
  if (!ids.length) return
  try {
    const metas = await getImageMetas(ids)
    const byId = new Map(metas.map((meta) => [meta.id, meta]))
    for (const id of ids) {
      const meta = byId.get(id)
      // 地址按「缩略图 → 原图」取；两者都没有说明服务端确实没存成 CDN，记 null
      settle(id, meta?.thumbUrl || meta?.url || null)
    }
  } catch {
    // 整批失败（离线 / 接口异常）：不写缓存，让调用方（onError / 重挂载）再试
    for (const id of ids) {
      const list = waiting.get(id)
      waiting.delete(id)
      list?.forEach((fn) => fn(null))
    }
  }
}

/**
 * 解析参考图展示地址。返回取消订阅函数。
 * 已解析过的图会同步回调，调用方无需额外处理时序。
 */
export function resolveImageSource(id: string, cb: Resolver): () => void {
  if (resolvedCache.has(id)) {
    cb(resolvedCache.get(id) ?? null)
    return () => {}
  }
  const list = waiting.get(id)
  if (list) list.push(cb)
  else waiting.set(id, [cb])
  queue.add(id)
  if (!timer) timer = setTimeout(() => void flush(), 40)
  return () => {
    const current = waiting.get(id)
    if (!current) return
    const next = current.filter((fn) => fn !== cb)
    if (next.length) waiting.set(id, next)
    else waiting.delete(id)
  }
}
