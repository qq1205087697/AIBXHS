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

function applyToken(next: string) {
  token = next
  pending = null
}

export function getToken(): string | null {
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
