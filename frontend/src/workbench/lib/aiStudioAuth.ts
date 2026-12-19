/**
 * 图片工作台的登录态与请求封装。
 *
 * 子应用跑在 ERP 的 iframe 里，自己不做登录：父页面（ERP）已经有 JWT，
 * 这里通过 postMessage 向父页面要一次，只放在内存里，不落 localStorage
 * ——避免多人共用一台电脑时互相拿到对方的 token。
 *
 * 调试/独立打开时可用 `?token=xxx` 兜底，用完立即从地址栏抹掉。
 */

const REQ_AUTH = 'AI_STUDIO_REQ_AUTH'
const RES_AUTH = 'AI_STUDIO_AUTH'

let token: string | null = null
let pending: Promise<string> | null = null
let notifyMissingAuth: (() => void) | null = null

/** 当前 token 归属：`tenant:user`。账号切换检测的唯一依据。 */
let tokenOwner = 'anon'

/** 账号变化回调（换账号 / 换租户登录时触发，用于清空上一个账号的本地状态） */
type AccountChangeHandler = (from: string, to: string) => void
const accountChangeHandlers = new Set<AccountChangeHandler>()

/** 从 JWT payload 解出 `tenant:user`。只做正则取两个数字，避免 payload 里的中文破坏 JSON.parse。 */
export function decodeTokenOwner(jwt: string | null | undefined): string {
  if (!jwt) return 'anon'
  try {
    const seg = jwt.split('.')[1]
    if (!seg) return 'anon'
    const text = atob(seg.replace(/-/g, '+').replace(/_/g, '/'))
    const tid = /"tid"\s*:\s*(-?\d+)/.exec(text)?.[1] ?? '0'
    const uid = /"uid"\s*:\s*(-?\d+)/.exec(text)?.[1] ?? '0'
    return `${tid}:${uid}`
  } catch {
    return 'anon'
  }
}

/** 当前会话的身份键（供本地缓存分桶使用） */
export function currentAccountKey(): string {
  return tokenOwner
}

export function onAccountChange(handler: AccountChangeHandler): () => void {
  accountChangeHandlers.add(handler)
  return () => {
    accountChangeHandlers.delete(handler)
  }
}

function publishAccountChange(from: string, to: string) {
  if (!from || from === 'anon' || from === to) return
  accountChangeHandlers.forEach((handler) => {
    try {
      handler(from, to)
    } catch {
      /* 单个回调异常不影响其它订阅者 */
    }
  })
}

function applyToken(next: string) {
  const prevOwner = tokenOwner
  token = next
  pending = null
  tokenOwner = decodeTokenOwner(next)
  publishAccountChange(prevOwner, tokenOwner)
}

/**
 * 把内存 token 与本机 ERP 登录态对齐。
 *
 * 必须做这件事的原因：同一浏览器换账号（或另一个标签页重新登录）时，
 * ERP 只改写 localStorage.token，工作台模块级缓存的 token 不会自动失效，
 * 于是新账号的页面会继续用旧账号 token 请求，看到上一个账号的数据。
 */
function syncTokenWithStorage(): boolean {
  const erp = readErpToken()
  if (!erp || erp === token) return false
  applyToken(erp)
  return true
}

/** 轮询检测账号变化（同文档内 storage 事件不会触发，只能主动比对） */
export function startAccountWatcher(intervalMs = 3000): () => void {
  if (typeof window === 'undefined' || intervalMs <= 0) return () => {}
  const timer = window.setInterval(() => {
    syncTokenWithStorage()
  }, intervalMs)
  const onStorage = (e: StorageEvent) => {
    if (e.key === 'token') syncTokenWithStorage()
  }
  window.addEventListener('storage', onStorage)
  return () => {
    window.clearInterval(timer)
    window.removeEventListener('storage', onStorage)
  }
}

export function getToken(): string | null {
  syncTokenWithStorage()
  return token
}

export function onAuthMissing(handler: (() => void) | null) {
  notifyMissingAuth = handler
}

function readTokenFromQuery(): string | null {
  try {
    const url = new URL(window.location.href)
    const q = url.searchParams.get('token')
    if (!q) return null
    url.searchParams.delete('token')
    window.history.replaceState(null, '', url.pathname + (url.search || '') + url.hash)
    return q
  } catch {
    return null
  }
}

/** ERP 把 JWT 存在同源 localStorage 的 `token` 键（frontend/src/contexts/AuthContext.tsx）。
 *  工作台并入 ERP 前端后与 ERP 同文档，直接读它即可，不再需要 postMessage 向父页索要。
 *  iframe 模式下同样命中这里（同源 localStorage），保留 postMessage 作为兜底。 */
function readErpToken(): string | null {
  try {
    const t = window.localStorage.getItem('token')
    return t && t.trim() ? t : null
  } catch {
    return null
  }
}

/** 取 token：优先内存 → ERP localStorage → 地址栏 → 向父页面索要（10s 超时） */
export function initToken(timeoutMs = 10000): Promise<string> {
  // 每次取 token 都先与本机登录态比对，避免持有上一个账号的旧 token
  syncTokenWithStorage()
  if (token) return Promise.resolve(token)
  if (pending) return pending

  const fromErp = readErpToken()
  if (fromErp) {
    applyToken(fromErp)
    return Promise.resolve(fromErp)
  }

  const fromQuery = readTokenFromQuery()
  if (fromQuery) {
    applyToken(fromQuery)
    return Promise.resolve(fromQuery)
  }

  pending = new Promise<string>((resolve, reject) => {
    let settled = false

    const onMessage = (e: MessageEvent) => {
      if (e.origin !== window.location.origin) return
      const data = e.data as { type?: string; token?: string } | null
      if (!data || data.type !== RES_AUTH || typeof data.token !== 'string' || !data.token) return
      settled = true
      cleanup()
      applyToken(data.token as string)
      resolve(data.token as string)
    }

    const timer = window.setTimeout(() => {
      if (settled) return
      settled = true
      cleanup()
      pending = null
      notifyMissingAuth?.()
      reject(new Error('未获取到 ERP 登录态，请从 ERP 的「图片工作台」入口进入'))
    }, timeoutMs)

    function cleanup() {
      window.removeEventListener('message', onMessage)
      window.clearTimeout(timer)
    }

    window.addEventListener('message', onMessage)
    try {
      window.parent?.postMessage({ type: REQ_AUTH }, window.location.origin)
    } catch {
      /* 父页面不可用时等超时 */
    }
  })

  return pending
}

/** 带鉴权的 fetch；401 时清空 token 并让上层决定是否重新索要 */
export async function authorizedFetch(input: string, init: RequestInit = {}): Promise<Response> {
  // 请求发出前再对齐一次：长驻页面里换账号后，第一笔请求就必须用新身份
  syncTokenWithStorage()
  const t = await initToken()
  const headers = new Headers(init.headers || {})
  headers.set('Authorization', `Bearer ${t}`)
  const resp = await fetch(input, { ...init, headers })
  if (resp.status === 401) {
    token = null
    notifyMissingAuth?.()
  }
  return resp
}

export const AI_STUDIO_AUTH_EVENTS = { REQ_AUTH, RES_AUTH }

/**
 * 出图/策划走服务端代理时，Authorization 已被占位 Key 占用，ERP 身份改用
 * `X-ERP-Token` 头传递。在 fetch 层统一注入，避免每个调用点各写一遍、
 * 也避免把 token 拼进 URL（会留在日志和浏览器历史里）。
 */
let proxyAuthInstalled = false

export function installProxyAuthFetch() {
  if (proxyAuthInstalled || typeof window === 'undefined') return
  proxyAuthInstalled = true
  const original = window.fetch.bind(window)

  window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
    const currentToken = getToken()
    const url = typeof input === 'string'
      ? input
      : input instanceof URL
        ? input.href
        : input.url
    if (!currentToken || !url.includes('/api/ai-studio/proxy/')) {
      return original(input as RequestInfo, init)
    }

    const headers = new Headers(
      init?.headers ?? (typeof input === 'object' && 'headers' in input ? (input as Request).headers : undefined),
    )
    if (!headers.has('X-ERP-Token')) headers.set('X-ERP-Token', currentToken)
    return original(input as RequestInfo, { ...(init ?? {}), headers })
  }
}

// 媒体任务中心页内后台生成等入口不会挂载工作台 App，但同样经由本模块发起
// 服务端代理请求；在模块加载时就安装统一注入，避免第一条代理请求缺少
// X-ERP-Token 被后端判定为未登录。
if (typeof window !== 'undefined') installProxyAuthFetch()
