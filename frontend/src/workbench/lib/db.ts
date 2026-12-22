/**
 * 图片工作台数据层（服务端持久化版）。
 *
 * 历史背景：本文件原来直接读写浏览器 IndexedDB（见 legacyIdb.ts），
 * 数据只存在当前浏览器里——换电脑即丢、多人不可见。现在改为：
 *
 *   任务 / 策划会话 → MySQL（/api/ai-studio/tasks|projects）
 *   图片字节       → TOS（上传走 /api/ai-studio/assets，读回走 /api/ai-studio/media）
 *
 * 关键约定（改之前务必读）：
 * 1. **函数签名与返回结构保持与旧实现完全一致**。上层 store.ts（4600+ 行）
 *    全通过这里读写数据，签名不变才能做到业务代码零改动。
 * 2. `StoredImage.dataUrl` 仍然返回**真正的 base64 data URL**（先取同源字节再转码），
 *    不是 http 地址。因为 canvas 对跨域图片会标记 tainted，toDataURL 直接抛异常，
 *    遮罩预览、局部编辑、下载打包全都会挂。
 * 3. 图片 id（client_key）仍由 dataUrl 的 sha256 生成，与旧数据天然对齐，
 *    所以「一键导入本机历史」不需要做 id 映射。
 */
import type { AmazonPlannerSession, StoredImage, StoredImageThumbnail, TaskRecord } from '../types'
import { authorizedFetch, decodeTokenOwner, getToken } from './aiStudioAuth'

const API = '/api/ai-studio'
const PAGE_SIZE = 200
/** 内存里缓存的整图数量上限（base64 很占内存，别贪多） */
const IMAGE_CACHE_MAX = 40
const THUMB_WIDTH = 720

export const CURRENT_THUMBNAIL_VERSION = 2

type AssetMeta = {
  client_key: string
  url: string
  thumb_url: string | null
  object_key?: string | null
  width: number | null
  height: number | null
  source?: string
  created_at_ms: number | null
}

// ===== 基础设施 =====

const imageCache = new Map<string, StoredImage>()
const metaCache = new Map<string, AssetMeta>()
const thumbCache = new Map<string, StoredImageThumbnail>()

function cachePut<K, V>(map: Map<K, V>, key: K, value: V, max: number) {
  if (map.has(key)) map.delete(key)
  map.set(key, value)
  while (map.size > max) {
    const first = map.keys().next().value as K | undefined
    if (first === undefined) break
    map.delete(first)
  }
}

async function ensureOk(resp: Response, action: string): Promise<Response> {
  if (resp.ok) return resp
  let detail = ''
  try {
    const body = await resp.json()
    detail = typeof body?.detail === 'string' ? body.detail : JSON.stringify(body)
  } catch {
    detail = await resp.text().catch(() => '')
  }
  throw new Error(`${action}失败（${resp.status}）：${detail || '服务端无响应'}`)
}

async function getJson<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await authorizedFetch(`${API}${path}`, init)
  await ensureOk(resp, '读取数据')
  return (await resp.json()) as T
}

async function postJson<T>(path: string, body: unknown): Promise<T> {
  const resp = await authorizedFetch(`${API}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  await ensureOk(resp, '保存数据')
  return (await resp.json()) as T
}

function arrayBufferToBase64(buf: ArrayBuffer): string {
  const bytes = new Uint8Array(buf)
  let binary = ''
  const chunk = 0x8000
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode.apply(null, Array.from(bytes.subarray(i, i + chunk)) as unknown as number[])
  }
  return window.btoa(binary)
}

async function fetchAsDataUrl(path: string): Promise<string> {
  const resp = await authorizedFetch(`${API}${path}`)
  await ensureOk(resp, '读取图片')
  const mime = resp.headers.get('content-type')?.split(';')[0]?.trim() || 'image/png'
  const buf = await resp.arrayBuffer()
  return `data:${mime};base64,${arrayBufferToBase64(buf)}`
}

function extFromMime(mime: string): string {
  if (mime.includes('jpeg') || mime.includes('jpg')) return 'jpg'
  if (mime.includes('webp')) return 'webp'
  if (mime.includes('gif')) return 'gif'
  return 'png'
}

/** 有限并发地跑一批异步任务（上传/下载整图时用，避免 200 个请求同时打出去） */
async function mapLimit<T, R>(items: T[], limit: number, fn: (item: T) => Promise<R>): Promise<R[]> {
  const out: R[] = new Array(items.length)
  let cursor = 0
  const workers = Array.from({ length: Math.min(limit, items.length || 1) }, async () => {
    while (cursor < items.length) {
      const index = cursor
      cursor += 1
      out[index] = await fn(items[index])
    }
  })
  await Promise.all(workers)
  return out
}

// ===== 图片哈希（沿用旧算法：对 dataUrl 字符串求 sha256） =====

export async function hashDataUrl(dataUrl: string): Promise<string> {
  if (!globalThis.crypto?.subtle) return hashDataUrlFallback(dataUrl)
  const data = new TextEncoder().encode(dataUrl)
  const hashBuffer = await crypto.subtle.digest('SHA-256', data)
  return Array.from(new Uint8Array(hashBuffer))
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('')
}

function hashDataUrlFallback(dataUrl: string): string {
  let h1 = 0x811c9dc5
  let h2 = 0x01000193
  for (let i = 0; i < dataUrl.length; i++) {
    const code = dataUrl.charCodeAt(i)
    h1 ^= code
    h1 = Math.imul(h1, 0x01000193)
    h2 ^= code
    h2 = Math.imul(h2, 0x27d4eb2d)
  }
  return `fallback-${(h1 >>> 0).toString(16).padStart(8, '0')}${(h2 >>> 0).toString(16).padStart(8, '0')}`
}

// ===== 图片 =====

function metaToStoredImage(meta: AssetMeta, dataUrl: string): StoredImage {
  return {
    id: meta.client_key,
    dataUrl,
    // 服务端持久化后这两个地址一定有；带出来之后列表就能直接走 CDN，
    // 不必为了显示一张缩略图去 /media 拉全量字节再转 base64。
    url: meta.url || undefined,
    thumbUrl: meta.thumb_url || undefined,
    objectKey: meta.object_key || undefined,
    createdAt: meta.created_at_ms ?? Date.now(),
    source: (meta.source as StoredImage['source']) || 'upload',
    width: meta.width ?? undefined,
    height: meta.height ?? undefined,
  }
}

/** 只取元数据、不带像素的 StoredImage（列表渲染用，dataUrl 为空串） */
export function metaToImageWithoutPixels(meta: AssetMeta): StoredImage {
  return metaToStoredImage(meta, '')
}

/**
 * 展示用 src：优先 CDN 缩略图 → CDN 原图 → 本地 dataUrl。
 *
 * 这是「img.src 不再长期是 base64」的落点：只要服务端持久化成功，
 * 展示就走 CDN；只有尚未上传成功的临时图才回退 dataUrl。
 */
export function imageDisplaySrc(image: Pick<StoredImage, 'thumbUrl' | 'url' | 'dataUrl'>): string {
  return image.thumbUrl || image.url || image.dataUrl || ''
}

/** 最大尺寸查看/下载用 src：优先原图 CDN，再回退 dataUrl */
export function imageFullSrc(image: Pick<StoredImage, 'url' | 'dataUrl'>): string {
  return image.url || image.dataUrl || ''
}

async function fetchMeta(keys: string[]): Promise<AssetMeta[]> {
  const unique = Array.from(new Set(keys.filter(Boolean)))
  if (!unique.length) return []
  const resp = await getJson<{ items: AssetMeta[] }>(
    `/assets?ids=${encodeURIComponent(unique.join(','))}&limit=${PAGE_SIZE}`,
  )
  const items = resp.items || []
  for (const item of items) cachePut(metaCache, item.client_key, item, 500)
  return items
}

// ---- 单张元数据请求的合批队列 ----
// 列表页里每张卡都会各自调 getImageMeta，直接发请求就是「一卡一请求」
// （实测 15 张卡 17 个请求，首屏串到 6s 才铺完图）。
// 这里把短时间内的单张请求攒 150ms，合并成一次 /assets?ids=a,b,c。
// 24ms 时实测合批从未生效：卡片是分帧挂载的，相邻两张的 getImageMeta 间隔约 100ms，
// 每次都各自成批（首屏 5 个单 ID 请求）。150ms 能把同一屏的卡片收进一批。
const metaQueue = new Map<string, Array<(meta: AssetMeta | undefined) => void>>()
let metaQueueTimer: ReturnType<typeof setTimeout> | null = null

function flushMetaQueue() {
  metaQueueTimer = null
  const pending = new Map(metaQueue)
  metaQueue.clear()
  const ids = Array.from(pending.keys())
  if (!ids.length) return
  const deliver = (byId: Map<string, AssetMeta>) => {
    pending.forEach((waiters, id) => waiters.forEach((fn) => fn(byId.get(id))))
  }
  fetchMeta(ids)
    .then((rows) => deliver(new Map(rows.map((row) => [row.client_key, row]))))
    .catch(() => deliver(new Map()))
}

function fetchMetaBatched(id: string): Promise<AssetMeta | undefined> {
  const cached = metaCache.get(id)
  if (cached) return Promise.resolve(cached)
  return new Promise((resolve) => {
    const waiters = metaQueue.get(id) ?? []
    waiters.push(resolve)
    metaQueue.set(id, waiters)
    if (!metaQueueTimer) metaQueueTimer = setTimeout(flushMetaQueue, 150)
  })
}

async function listAllMeta(): Promise<AssetMeta[]> {
  const all: AssetMeta[] = []
  let offset = 0
  for (;;) {
    const resp = await getJson<{ items: AssetMeta[]; count: number }>(
      `/assets?limit=${PAGE_SIZE}&offset=${offset}`,
    )
    const items = resp.items || []
    all.push(...items)
    if (items.length < PAGE_SIZE) break
    offset += PAGE_SIZE
    if (offset > 20000) break // 兜底，避免死循环
  }
  for (const item of all) cachePut(metaCache, item.client_key, item, 500)
  return all
}

async function uploadImage(dataUrl: string, source: NonNullable<StoredImage['source']>, clientKey: string): Promise<AssetMeta> {
  const blob = await (await fetch(dataUrl)).blob()
  const form = new FormData()
  form.append('file', blob, `${clientKey.slice(0, 16)}.${extFromMime(blob.type || 'image/png')}`)
  form.append('client_key', clientKey)
  form.append('source', source)
  const resp = await authorizedFetch(`${API}/assets`, { method: 'POST', body: form })
  await ensureOk(resp, '图片上传')
  const body = (await resp.json()) as { data: AssetMeta }
  cachePut(metaCache, clientKey, body.data, 500)
  return body.data
}

export async function getImage(id: string): Promise<StoredImage | undefined> {
  const cached = imageCache.get(id)
  if (cached) {
    cachePut(imageCache, id, cached, IMAGE_CACHE_MAX)
    return cached
  }
  let meta = metaCache.get(id)
  if (!meta) {
    const rows = await fetchMeta([id])
    meta = rows.find((r) => r.client_key === id)
  }
  if (!meta) return undefined
  const dataUrl = await fetchAsDataUrl(`/media/${encodeURIComponent(id)}`)
  const image = metaToStoredImage(meta, dataUrl)
  cachePut(imageCache, id, image, IMAGE_CACHE_MAX)
  return image
}

/**
 * 强制取最新图片字节（导入参考图等必须用当前内容的场景专用）。
 *
 * getImage 会命中两级旧数据：内存 imageCache（本次会话以前导入过同 key 的图）
 * 和浏览器 HTTP 缓存（/media 响应带 max-age=86400）。而自有 CDN 引用型资产的
 * client_key 是 sha256(url)——TOS/CDN 同 URL 覆盖更新参考图时 key 不变，
 * 直接 getImage 会拿到覆盖前的旧图，生图就用错了参考图。
 * 这里跳过内存命中、fetch 用 cache:'reload' 强制回源，成功后覆盖内存缓存。
 */
export async function getImageFresh(id: string): Promise<StoredImage | undefined> {
  const rows = await fetchMeta([id])
  const meta = rows.find((r) => r.client_key === id)
  if (!meta) return undefined
  const resp = await authorizedFetch(`${API}/media/${encodeURIComponent(id)}`, { cache: 'reload' })
  await ensureOk(resp, '读取图片')
  const mime = resp.headers.get('content-type')?.split(';')[0]?.trim() || 'image/png'
  const buf = await resp.arrayBuffer()
  const dataUrl = `data:${mime};base64,${arrayBufferToBase64(buf)}`
  const image = metaToStoredImage(meta, dataUrl)
  cachePut(imageCache, id, image, IMAGE_CACHE_MAX)
  return image
}

/** 同步查内存里的图片地址（零网络）。
 *  渲染时判断能否直接走 CDN：命中就返回 thumbUrl/url，未缓存返回 undefined，
 *  调用方回退到 dataUrl（老数据或还没拉元数据）。 */
export function peekImageSource(id: string): { url?: string; thumbUrl?: string } | undefined {
  const img = imageCache.get(id)
  if (img) return { url: img.url, thumbUrl: img.thumbUrl }
  const meta = metaCache.get(id)
  if (!meta) return undefined
  return { url: meta.url || undefined, thumbUrl: meta.thumb_url || undefined }
}

/** 只取元数据（含 CDN 地址），不发图片字节请求。
 *  列表/封面渲染用这个：一次轻量请求就能拿到 thumb_url，避免为了显示一张
 *  缩略图去 /media 拉全量字节再在浏览器里转 base64。 */
export async function getImageMeta(id: string): Promise<StoredImage | undefined> {
  const cached = imageCache.get(id)
  if (cached) return cached
  const meta = await fetchMetaBatched(id)
  if (!meta) return undefined
  return metaToImageWithoutPixels(meta)
}

/** 批量取元数据（一次 /assets?ids= 请求）。
 *  刷新页面后 inputImages 只剩 id、内存缓存已清空，用它一次性补回 CDN 地址，
 *  避免 N 张参考图发 N 次请求。 */
export async function getImageMetas(ids: string[]): Promise<StoredImage[]> {
  const unique = Array.from(new Set(ids.filter(Boolean)))
  if (!unique.length) return []
  const rows = await fetchMeta(unique)
  return rows.map(metaToImageWithoutPixels)
}

export async function getAllImages(): Promise<StoredImage[]> {
  const metas = await listAllMeta()
  const images = await mapLimit(metas, 4, async (meta) => {
    const cached = imageCache.get(meta.client_key)
    if (cached) return cached
    try {
      const dataUrl = await fetchAsDataUrl(`/media/${encodeURIComponent(meta.client_key)}`)
      const image = metaToStoredImage(meta, dataUrl)
      cachePut(imageCache, meta.client_key, image, IMAGE_CACHE_MAX)
      return image
    } catch {
      return undefined
    }
  })
  return images.filter((img): img is StoredImage => Boolean(img))
}

export async function getAllImageIds(): Promise<string[]> {
  const resp = await getJson<{ ids: string[] }>('/assets/ids')
  return resp.ids || []
}

export async function putImage(image: StoredImage): Promise<string> {
  await uploadImage(image.dataUrl, image.source || 'upload', image.id)
  cachePut(imageCache, image.id, image, IMAGE_CACHE_MAX)
  return image.id
}

export async function storeImage(
  dataUrl: string,
  source: NonNullable<StoredImage['source']> = 'upload',
): Promise<string> {
  const id = await hashDataUrl(dataUrl)
  const cached = imageCache.get(id)
  if (cached) return id
  if (metaCache.has(id)) {
    // 元数据里已有 → 说明服务端存过，直接补一次内存缓存即可
    const meta = metaCache.get(id) as AssetMeta
    cachePut(imageCache, id, metaToStoredImage(meta, dataUrl), IMAGE_CACHE_MAX)
    return id
  }
  const meta = await uploadImage(dataUrl, source, id)
  cachePut(imageCache, id, metaToStoredImage(meta, dataUrl), IMAGE_CACHE_MAX)
  return id
}

export async function deleteImage(id: string): Promise<void> {
  imageCache.delete(id)
  thumbCache.delete(id)
  metaCache.delete(id)
  const resp = await authorizedFetch(`${API}/assets/${encodeURIComponent(id)}`, { method: 'DELETE' })
  await ensureOk(resp, '删除图片')
}

export async function clearImages(): Promise<void> {
  imageCache.clear()
  thumbCache.clear()
  metaCache.clear()
  const resp = await authorizedFetch(`${API}/assets`, { method: 'DELETE' })
  await ensureOk(resp, '清空图片')
}

// ===== 缩略图（服务端按需缩放，前端不再生成 720px webp） =====

export async function getStoredImageThumbnail(id: string): Promise<StoredImageThumbnail | undefined> {
  const cached = thumbCache.get(id)
  if (cached) return cached
  let meta = metaCache.get(id)
  if (!meta) {
    const rows = await fetchMeta([id])
    meta = rows.find((r) => r.client_key === id)
  }
  if (!meta) return undefined
  const thumbnailDataUrl = await fetchAsDataUrl(
    `/media/${encodeURIComponent(id)}?w=${THUMB_WIDTH}`,
  )
  const thumb: StoredImageThumbnail = {
    id,
    thumbnailDataUrl,
    width: meta.width ?? undefined,
    height: meta.height ?? undefined,
    thumbnailVersion: CURRENT_THUMBNAIL_VERSION,
  }
  cachePut(thumbCache, id, thumb, 200)
  return thumb
}

export async function getStoredFreshImageThumbnail(id: string): Promise<StoredImageThumbnail | undefined> {
  return getStoredImageThumbnail(id)
}

export async function getImageThumbnail(id: string): Promise<StoredImageThumbnail | undefined> {
  try {
    return await getStoredImageThumbnail(id)
  } catch {
    return undefined
  }
}

/** 缩略图由服务端生成，这里是兼容旧调用签名的空实现 */
export async function putImageThumbnail(_thumbnail: StoredImageThumbnail): Promise<void> {
  void _thumbnail
}

// ===== 任务 =====

function stripServerFields(task: Record<string, unknown>): TaskRecord {
  delete task._project_id
  delete task._product_code
  return task as unknown as TaskRecord
}

/** 任务可见范围：mine=只看本人（默认，管理员同样适用）；tenant=管理员看整租户 */
export type TaskScope = 'mine' | 'tenant'

/** 服务端筛选条件（全部下推到 SQL，不在前端过滤当前页） */
export interface TaskQuery {
  page: number
  pageSize: number
  scope: TaskScope
  status?: string
  workflow?: string
  /** 产品名称（精确匹配；来自 facets.product_names，旧数据回退 product_title） */
  productName?: string
  /** 兼容旧调用：按商品标题筛选（服务端做 product_name -> product_title 回退匹配） */
  productTitle?: string
  favorite?: boolean
  aspect?: string
  keyword?: string
  createdFrom?: string
  createdTo?: string
  /** 是否已绑定产品：true=已绑定 / false=未绑定 */
  bound?: boolean
}

export interface TaskPage {
  items: TaskRecord[]
  total: number
}

function buildTaskSearch(q: TaskQuery): string {
  const p = new URLSearchParams()
  p.set('limit', String(q.pageSize))
  p.set('offset', String(Math.max(0, (q.page - 1) * q.pageSize)))
  p.set('scope', q.scope)
  if (q.status && q.status !== 'all') p.set('status', q.status)
  if (q.workflow && q.workflow !== 'all') p.set('workflow', q.workflow)
  if (q.productName) p.set('product_name', q.productName)
  if (q.productTitle) p.set('product_title', q.productTitle)
  if (q.favorite !== undefined) p.set('favorite', q.favorite ? 'true' : 'false')
  if (q.aspect && q.aspect !== 'all') p.set('aspect', q.aspect)
  if (q.keyword) p.set('keyword', q.keyword)
  if (q.createdFrom) p.set('created_from', q.createdFrom)
  if (q.createdTo) p.set('created_to', q.createdTo)
  if (q.bound !== undefined) p.set('bound', q.bound ? 'true' : 'false')
  return p.toString()
}

/** 取一页任务（传统 offset 分页；total 用于算总页数） */
export async function fetchTasksPage(q: TaskQuery): Promise<TaskPage> {
  const resp = await getJson<{ items: Record<string, unknown>[]; total?: number }>(
    `/tasks?${buildTaskSearch(q)}`,
  )
  return {
    items: (resp.items || []).map(stripServerFields),
    total: typeof resp.total === 'number' ? resp.total : 0,
  }
}

/** 筛选候选值（服务端全量统计，不随当前页变化） */
export interface TaskFacets {
  status: { value: string; count: number }[]
  workflow: { value: string; count: number }[]
  aspect: { value: string; count: number }[]
  /** 产品名称候选（旧数据回退 product_title） */
  product_names?: { value: string; count: number }[]
  /** 兼容旧服务端：商品标题候选 */
  product_titles?: { value: string; count: number }[]
  /** 没有产品名称/商品标题的记录数（前端「未识别产品」选项） */
  uncategorized_count: number
  favorite: Record<string, number>
  bound?: Record<string, number>
  owners: { id: number; name: string; count: number }[]
  total: number
}

export async function fetchTaskFacets(scope: TaskScope = 'mine'): Promise<TaskFacets> {
  return getJson<TaskFacets>(`/tasks/facets?scope=${scope}`)
}

// 首屏预取：工作台 App chunk 有 800KB+，解析+首渲染 2s 以上。
// 在 mount 时先发第一页请求，chunk 到位后直接复用。
let firstPageInFlight: Promise<TaskPage> | null = null
let firstPageCache: TaskPage | null = null
let firstPageKey: string | null = null

/**
 * 当前登录身份键 `tenant:user`，从 localStorage 里的 JWT payload 读。
 *
 * 为什么不用 AuthContext：工作台首屏在 React 树之外预取（见 ImageWorkbenchApp），
 * 此时拿不到 hook，只能读已经落盘的 token。只解析 tid/uid 两个数字字段，
 * 不做完整 JSON.parse（payload.sub 可能是中文，atob 后是 latin1 会破坏解析）。
 */
export function currentIdentity(): string {
  // 优先解析本机 ERP 登录态；iframe / 独立打开时 token 可能只在工作台内存里，
  // 此时回落到工作台自己的 token，避免本地缓存被写进 "anon" 桶里被所有人共用。
  let token = ''
  try {
    token = localStorage.getItem('token') || ''
  } catch {
    token = ''
  }
  if (!token) {
    try {
      token = getToken() || ''
    } catch {
      token = ''
    }
  }
  if (!token) return 'anon'
  return decodeTokenOwner(token)
}

/** 清空全部内存缓存（账号变化时调用） */
export function invalidateAllCaches(): void {
  invalidateTasksCache()
  imageCache.clear()
  metaCache.clear()
  thumbCache.clear()
}

/** 主动失效（退出登录、切换账号/可见范围时调用） */
export function invalidateTasksCache(): void {
  firstPageCache = null
  firstPageKey = null
  firstPageInFlight = null
}

/** 身份变化时清空图片/元数据缓存，避免新账号命中旧账号的图 */
function dropCachesIfIdentityChanged(prevKey: string | null): void {
  if (prevKey === null) return
  if (prevKey.split('|')[0] !== currentIdentity()) {
    imageCache.clear()
    metaCache.clear()
    thumbCache.clear()
  }
}

export function prefetchFirstPage(scope: TaskScope = 'mine', pageSize = 20): Promise<TaskPage> {
  const key = `${currentIdentity()}|${scope}|${pageSize}`
  dropCachesIfIdentityChanged(firstPageKey)
  if (firstPageCache && firstPageKey === key) return Promise.resolve(firstPageCache)
  if (firstPageInFlight && firstPageKey === key) return firstPageInFlight
  firstPageKey = key
  firstPageInFlight = fetchTasksPage({ page: 1, pageSize, scope })
    .then((page) => {
      if (firstPageKey === key) firstPageCache = page
      return page
    })
    .catch((err) => {
      if (firstPageKey === key) firstPageInFlight = null
      throw err
    })
  return firstPageInFlight
}

/**
 * 全量任务（仅导出/迁移等离线场景使用）。
 * 列表渲染**不得**用它 —— 分页后前端只持有当前页。
 */
export async function getAllTasks(scope: TaskScope = 'mine'): Promise<TaskRecord[]> {
  const all: TaskRecord[] = []
  let offset = 0
  for (;;) {
    const resp = await getJson<{ items: Record<string, unknown>[]; total?: number }>(
      `/tasks?limit=${PAGE_SIZE}&offset=${offset}&scope=${scope}`,
    )
    const items = resp.items || []
    all.push(...items.map(stripServerFields))
    const total = typeof resp.total === 'number' ? resp.total : undefined
    if (items.length < PAGE_SIZE) break
    if (total != null && all.length >= total) break
    offset += PAGE_SIZE
    if (offset > 20000) break
  }
  return all
}

/** 本人全部有效任务引用到的图片 id（孤儿清理专用，不随分页变化） */
export async function getReferencedImageIds(): Promise<string[]> {
  const resp = await getJson<{ ids: string[] }>('/assets/referenced-ids')
  return resp.ids || []
}

export async function putTask(task: TaskRecord): Promise<void> {
  await postJson('/tasks', { items: [task] })
}

export async function deleteTask(id: string): Promise<void> {
  const resp = await authorizedFetch(`${API}/tasks/${encodeURIComponent(id)}`, { method: 'DELETE' })
  await ensureOk(resp, '删除任务')
}

export async function clearTasks(): Promise<void> {
  const resp = await authorizedFetch(`${API}/tasks`, { method: 'DELETE' })
  await ensureOk(resp, '清空任务')
}

// ===== 策划会话 =====

/** 策划列表摘要（服务端只返回摘要，不含 listingText / 图片计划正文） */
/**
 * 策划列表摘要。字段与卡片展示一一对应，**不含** listingText / imagePlans 正文。
 *
 * 注意：刻意没有 completed_count / slot_statuses / first_thumb_url ——
 * 它们依赖任务与策划的关联（project_id），历史数据该列全 NULL，产出恒为 0/空，
 * 展示出来只会误导用户。等关联方案落地后再补。
 */
export interface PlannerSessionSummary {
  id: string
  title: string
  updatedAt: number
  /** 站点，字段名与完整对象一致，卡片可复用 getSessionMarketplaceId */
  marketplaceId?: string | null
  mode?: string | null
  aPlusType?: string | null
  /** Listing 模式的计划张数（= imagePlans.length） */
  plannedCount?: number
  /** Listing 文本预览（已截断，不含完整正文） */
  listingPreview?: string
  productCode?: string | null
  _owner?: string
}

export interface PlannerPage {
  items: PlannerSessionSummary[]
  total: number
}

/** 取一页策划会话摘要（默认每页 10，点击卡片才拉详情） */
export async function fetchPlannerSessionsPage(page: number, pageSize = 10): Promise<PlannerPage> {
  const offset = Math.max(0, (page - 1) * pageSize)
  const resp = await getJson<{ items: PlannerSessionSummary[]; total?: number }>(
    `/projects?limit=${pageSize}&offset=${offset}`,
  )
  return { items: resp.items || [], total: typeof resp.total === 'number' ? resp.total : 0 }
}

/** 策划详情（完整内容，含 listingText / 图片计划），点击后才请求 */
export async function getAmazonPlannerSession(clientId: string): Promise<AmazonPlannerSession> {
  const resp = await getJson<Record<string, unknown>>(
    `/projects/${encodeURIComponent(clientId)}`,
  )
  return stripServerFields(resp) as unknown as AmazonPlannerSession
}

/** 全量策划会话（仅迁移/离线场景；列表渲染不得使用） */
export async function getAllAmazonPlannerSessions(): Promise<AmazonPlannerSession[]> {
  const all: AmazonPlannerSession[] = []
  let offset = 0
  for (;;) {
    const resp = await getJson<{ items: Record<string, unknown>[] }>(
      `/projects?limit=${PAGE_SIZE}&offset=${offset}`,
    )
    const items = resp.items || []
    all.push(...items.map((it) => stripServerFields(it) as unknown as AmazonPlannerSession))
    if (items.length < PAGE_SIZE) break
    offset += PAGE_SIZE
    if (offset > 20000) break
  }
  return all
}

export async function putAmazonPlannerSession(session: AmazonPlannerSession): Promise<void> {
  await postJson('/projects', { items: [session] })
}

export async function deleteAmazonPlannerSession(id: string): Promise<void> {
  const resp = await authorizedFetch(`${API}/projects/${encodeURIComponent(id)}`, { method: 'DELETE' })
  await ensureOk(resp, '删除策划会话')
}

export async function clearAmazonPlannerSessions(): Promise<void> {
  const resp = await authorizedFetch(`${API}/projects`, { method: 'DELETE' })
  await ensureOk(resp, '清空策划会话')
}

// ===== 产品库联动（参考图来源） =====

export type StudioProduct = {
  id?: number
  product_code: string
  name: string
  category?: string | null
  brand?: string | null
  main_image?: string | null
  image_count: number
  images: string[]
}

export async function searchProducts(
  keyword = '',
  limit = 24,
  offset = 0,
  includeNoImage = false,
): Promise<{ items: StudioProduct[]; total: number }> {
  const query = `?keyword=${encodeURIComponent(keyword)}&limit=${limit}&offset=${offset}${includeNoImage ? '&include_no_image=true' : ''}`
  const resp = await getJson<{ items: StudioProduct[]; total: number }>(`/products${query}`)
  return { items: resp.items || [], total: resp.total || 0 }
}

/** 把工作台已完成任务的全部生成图绑定到产品（imageType 缺省按任务来源推断） */
export async function bindTaskToProduct(
  taskClientId: string,
  productId: number,
  imageType?: 'listing' | 'aplus',
): Promise<{
  task_id: string
  product: { id: number; product_code: string; name: string }
  image_type: 'listing' | 'aplus'
  image_count: number
  boundProduct: {
    id: number
    productCode: string
    name: string
    imageType: 'listing' | 'aplus'
    imageCount: number
  }
}> {
  const resp = await authorizedFetch(`${API}/tasks/${encodeURIComponent(taskClientId)}/bind-product`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ product_id: productId, image_type: imageType }),
  })
  await ensureOk(resp, '绑定产品')
  const data = (await resp.json()) as { data?: any }
  return data.data
}

export type BoundProductBrief = {
  id: number
  product_code: string
  name: string
  image_type: 'listing' | 'aplus'
  image_count: number
}

/** 批量绑定：多选任务绑定到同一产品，每条任务按自身记录自动区分 Listing/A+。
 *  boundMode：skip=跳过已绑定任务（保留原绑定，默认）/ rebind=已绑定任务也换绑到所选产品 */
export async function bindTasksToProduct(
  taskClientIds: string[],
  productId: number,
  boundMode: 'skip' | 'rebind' = 'skip',
): Promise<{
  product: { id: number; product_code: string; name: string }
  mode: 'skip' | 'rebind'
  total: number
  success: number
  skipped: number
  failed: number
  items: {
    task_id: string
    ok: boolean
    status: 'bound' | 'rebound' | 'skipped_bound' | 'failed'
    image_type?: 'listing' | 'aplus'
    image_count?: number
    from_product?: BoundProductBrief
    bound_product?: BoundProductBrief
    error?: string
  }[]
}> {
  const resp = await authorizedFetch(`${API}/tasks/batch-bind-product`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      task_client_ids: taskClientIds,
      product_id: productId,
      bound_mode: boundMode,
    }),
  })
  await ensureOk(resp, '批量绑定产品')
  const data = (await resp.json()) as { data?: any }
  return data.data
}

/** 批量解除：多选任务解除产品绑定（逐条结果返回） */
export async function unbindTasksFromProduct(taskClientIds: string[]): Promise<{
  total: number
  success: number
  failed: number
  unbound: number
  items: { task_id: string; ok: boolean; unbound?: number; error?: string }[]
}> {
  const resp = await authorizedFetch(`${API}/tasks/batch-unbind-product`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ task_client_ids: taskClientIds }),
  })
  await ensureOk(resp, '批量解除绑定')
  const data = (await resp.json()) as { data?: any }
  return data.data
}

/** 解除任务图片与产品的绑定 */
export async function unbindTaskFromProduct(taskClientId: string): Promise<{ unbound: number }> {
  const resp = await authorizedFetch(`${API}/tasks/${encodeURIComponent(taskClientId)}/bind-product`, {
    method: 'DELETE',
  })
  await ensureOk(resp, '解除绑定')
  const data = (await resp.json()) as { data?: any }
  return data.data || { unbound: 0 }
}

/** 产品在各店铺的在线 Listing（标题按店铺本地化） */
export type ProductListing = {
  id: number
  platform: string
  store_name: string
  shop_abbr?: string
  site?: string
  asin: string
  sku: string
  title: string
  title_en?: string
  price: number | null
  currency: string
  status: string
}

export async function fetchProductListings(
  productCode: string,
): Promise<{ product_code: string; product_name: string; items: ProductListing[] }> {
  const resp = await getJson<{ product_code: string; product_name: string; items: ProductListing[] }>(
    `/products/${encodeURIComponent(productCode)}/listings`,
  )
  return { product_code: resp.product_code, product_name: resp.product_name, items: resp.items || [] }
}

/** 把产品图片地址转成工作台资产（自有 CDN 直接引用，外部图床由服务端转存 TOS） */
export async function importAssetsFromUrls(
  urls: string[],
): Promise<{ assets: AssetMeta[]; failed: { url: string; reason: string }[] }> {
  const resp = await postJson<{ assets: AssetMeta[]; failed: { url: string; reason: string }[] }>(
    '/assets/import',
    { urls },
  )
  for (const asset of resp.assets || []) cachePut(metaCache, asset.client_key, asset, 500)
  return { assets: resp.assets || [], failed: resp.failed || [] }
}

// ===== 导入本机历史（一次性） =====

export async function importLegacySnapshot(payload: {
  tasks?: TaskRecord[]
  sessions?: AmazonPlannerSession[]
  images?: StoredImage[]
  onProgress?: (done: number, total: number, phase: string) => void
}): Promise<{ images: number; tasks: number; sessions: number }> {
  const images = payload.images || []
  const tasks = payload.tasks || []
  const sessions = payload.sessions || []
  const report = payload.onProgress || (() => {})

  let doneImages = 0
  await mapLimit(images, 4, async (img) => {
    try {
      await uploadImage(img.dataUrl, img.source || 'upload', img.id)
    } catch {
      /* 单张失败不阻断整体导入 */
    } finally {
      doneImages += 1
      report(doneImages, images.length, '图片')
    }
  })

  let doneTasks = 0
  for (let i = 0; i < tasks.length; i += 50) {
    const chunk = tasks.slice(i, i + 50)
    try {
      await postJson('/tasks', { items: chunk })
    } catch {
      /* 跳过失败批次 */
    }
    doneTasks += chunk.length
    report(doneTasks, tasks.length, '任务')
  }

  let doneSessions = 0
  for (let i = 0; i < sessions.length; i += 50) {
    const chunk = sessions.slice(i, i + 50)
    try {
      await postJson('/projects', { items: chunk })
    } catch {
      /* 跳过失败批次 */
    }
    doneSessions += chunk.length
    report(doneSessions, sessions.length, '策划')
  }

  return { images: doneImages, tasks: doneTasks, sessions: doneSessions }
}

// ===== 当前登录用户（权限判定） =====

export type StudioConfigUser = {
  id: number
  name: string
  tenant_id: number
  is_admin: boolean
  /** 是否有「删除记录 / 清空历史 / 清空资产」权限（image_workbench:delete，服务端判定） */
  can_delete?: boolean
}

/**
 * 取服务端下发的配置与当前用户。
 * 权限以服务端返回的 is_admin 为准——前端不做角色推断，
 * 免得「看起来是管理员」就能看到别人的 Key 配置。
 */
export async function fetchStudioConfig(): Promise<{ user: StudioConfigUser | null }> {
  const resp = await authorizedFetch(`${API}/config`)
  await ensureOk(resp, '读取工作台配置')
  const body = await resp.json()
  return { user: (body?.user ?? null) as StudioConfigUser | null }
}
