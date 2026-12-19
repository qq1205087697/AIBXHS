/**
 * 服务端托管密钥（管理员配置、普通用户可用）—— **按用途托管**。
 *
 * 背景：Key 原先只存在每个人浏览器的本地设置里，管理员填一次别人拿不到。
 * 现在管理员把配置存到服务端（`ai_studio_server_config`），前端只拿到
 * "哪些用途已托管"的说明；真正请求改走 `/api/ai-studio/proxy/{slot}/...`，
 * 由服务端注入 Authorization。前端 profile 里的 apiKey 只是一个占位符。
 *
 * 为什么按**用途**（slot）而不是按提供方：
 *   图片生成、AI 策划、图片编辑本来就可以是三套完全不同的上游 + Key + 模型。
 *   按提供方存只能留一套，两个用途会互相覆盖（这就是之前"配了策划、出图就废"
 *   的根因）。所以服务端和这里都以 slot 为键：
 *     image   → 首页/画廊出图、A+ 图
 *     planner → AI 策划（listing 文案）
 *     editor  → Seedream 图片编辑
 */
import { authorizedFetch } from './aiStudioAuth'
import type { ApiProfile } from '../types'
import { entryProfileById, entryProfileForSlot } from './studioSettingsSync'

export type ServerSlot = 'image' | 'planner' | 'editor'
export type ServerProvider = 'openai' | 'volcengine' | 'deepseek' | 'relay'

export interface ServerSlotState {
  slot: ServerSlot
  label: string
  provider: ServerProvider | ''
  configured: boolean
  base_url: string
  model: string
  key_hint: string
  updated_at: string | null
}

/** 前端占位 Key：服务端会用自己的 Key 覆盖 Authorization，这个值不会被使用 */
export const SERVER_KEY_PLACEHOLDER = 'server-managed'

export const SERVER_SLOTS: ServerSlot[] = ['image', 'planner', 'editor']

export const SERVER_SLOT_LABELS: Record<ServerSlot, string> = {
  image: '图片生成',
  planner: 'AI 策划',
  editor: '图片编辑',
}

/** 每个用途的默认提供方（新建时预填，管理员可改） */
export const SERVER_SLOT_DEFAULT_PROVIDER: Record<ServerSlot, ServerProvider> = {
  image: 'relay',
  planner: 'relay',
  editor: 'volcengine',
}

const PROVIDER_PATH_SUFFIX: Record<ServerProvider, string> = {
  openai: '/v1',
  deepseek: '/v1',
  relay: '/v1',
  volcengine: '/api/v3',
}

let states: ServerSlotState[] = []
let loading: Promise<void> | null = null
let loaded = false

export function getServerSlotStates(): ServerSlotState[] {
  return states
}

export function getServerSlotState(slot: ServerSlot): ServerSlotState | null {
  return states.find((item) => item.slot === slot) ?? null
}

export function isServerSlotConfigured(slot: ServerSlot): boolean {
  return states.some((item) => item.slot === slot && item.configured)
}

export function isServerManaged(): boolean {
  return states.some((item) => item.configured)
}

/** 兼容旧调用：某个提供方是否在任意用途里已托管 */
export function isServerProviderConfigured(provider: ServerProvider): boolean {
  return states.some((item) => item.provider === provider && item.configured)
}

/**
 * 代理入口的 baseUrl（前端 profile 用的就是这个地址）。
 *
 * 必须是**绝对地址**：请求层用 `new URL()` 规范化 baseUrl，
 * 传相对路径会被拼成 `https://api/...` 从而打不出去（实测踩过）。
 */
export function getServerProxyBase(slot: ServerSlot, providerOverride?: string): string {
  const origin = typeof window === 'undefined' ? '' : window.location.origin
  // 优先用入口视图里的实际 provider：仅靠旧托管表/默认值会在冷启动（尚未
  // loadServerConfig）时把 openai/volcengine 等通道错发到默认的 relay 路径。
  const provider = (providerOverride || getServerSlotState(slot)?.provider || SERVER_SLOT_DEFAULT_PROVIDER[slot]) as ServerProvider
  const suffix = PROVIDER_PATH_SUFFIX[provider] ?? '/v1'
  return `${origin}/api/ai-studio/proxy/${slot}${suffix}`
}

/** 拉一次托管状态（进程内只请求一次；失败不缓存，便于重试） */
export function loadServerConfig(): Promise<void> {
  if (loading) return loading
  loading = authorizedFetch('/api/ai-studio/server-config')
    .then(async (resp) => {
      if (!resp.ok) throw new Error(String(resp.status))
      const body = await resp.json()
      states = Array.isArray(body?.slots)
        ? body.slots
        : // 后端若是旧版（只回 providers），按 provider 折叠成 slot，避免整页崩掉
          SERVER_SLOTS.map((slot) => ({
            slot,
            label: SERVER_SLOT_LABELS[slot],
            provider: SERVER_SLOT_DEFAULT_PROVIDER[slot],
            configured: false,
            base_url: '',
            model: '',
            key_hint: '',
            updated_at: null,
          }))
      loaded = true
    })
    .catch(() => {
      loading = null
    })
  return loading
}

export function isServerConfigLoaded(): boolean {
  return loaded
}

/** 换账号时清空托管状态：`configured` 是按租户/账号下发的，沿用会把上一个账号的
 *  代理地址与「已配置」判断带到新账号。 */
export function resetServerConfig(): void {
  states = []
  loading = null
  loaded = false
}

/**
 * 把 profile 改成走服务端代理。
 *
 * 规则：
 * - 服务端配置里**存在同 id 的 profile** → 一律走代理（管理员本机那份 Key 只用于
 *   设置页展示与编辑，不再直连上游；否则浏览器会被 CORS 拦掉）；
 * - 服务端没有这个 id 但本机填了 Key → 保持本地直连（改造前的老行为）；
 * - 本机没 Key → 用该用途在服务端生效的那条配置（普通用户唯一路径）。
 */
export function applyServerProfile<T extends ApiProfile | null>(profile: T, slot: ServerSlot = 'image'): T {
  if (!profile) return profile
  const hasLocalKey = Boolean((profile.apiKey || '').trim())
  // 两个来源：1) 新的 settings 文档（/entry 下发的代理视图，唯一真源）
  //          2) 旧的按用途槽位托管表（兼容尚未迁移的租户）
  const ownEntry = entryProfileById(profile.id)
  const slotEntry = ownEntry ?? entryProfileForSlot(slot)
  const legacyState = getServerSlotState(slot)

  if (!ownEntry && hasLocalKey) return profile
  if (!ownEntry && !slotEntry && !legacyState?.configured) return profile
  const entry = ownEntry ?? slotEntry

  return {
    ...profile,
    // 模型以服务端为准（出图与策划本来就是两套模型）；
    // apiMode 也必须跟着服务端走，否则浏览器会打错端点（images / responses / chat）。
    model: entry?.model?.trim() || legacyState?.model?.trim() || profile.model,
    apiMode: ((entry?.apiMode as ApiProfile['apiMode']) || profile.apiMode),
    // 请求体形态与解析方式也必须与服务端一致，否则会出现"能出图但解析不到"的情况
    codexCli: entry?.codexCli ?? profile.codexCli,
    responseFormatB64Json: entry?.responseFormatB64Json ?? profile.responseFormatB64Json,
    baseUrl: getServerProxyBase(slot, entry?.provider),
    apiKey: SERVER_KEY_PLACEHOLDER,
    // 本地 dev 代理那套配置是给直连用的，走服务端代理时关掉，
    // 否则 buildApiUrl 会把地址换成 /api-proxy 前缀，绕过服务端注入。
    apiProxy: false,
  } as T
}

/** 强制重新拉取（管理员保存后要立刻看到新状态） */
export async function refreshServerConfig(): Promise<ServerSlotState[]> {
  loading = null
  await loadServerConfig()
  return states
}

export interface ServerSlotPayload {
  slot: ServerSlot
  provider?: ServerProvider
  base_url?: string
  api_key?: string
  model?: string
}

/** 管理员保存某个用途的托管配置（api_key 留空 = 沿用原值） */
export async function saveServerSlotConfig(payload: ServerSlotPayload): Promise<void> {
  const resp = await authorizedFetch('/api/ai-studio/server-config', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      slot: payload.slot,
      provider: payload.provider,
      base_url: payload.base_url,
      api_key: payload.api_key || undefined,
      model: payload.model,
    }),
  })
  if (!resp.ok) {
    const body = await resp.json().catch(() => null)
    throw new Error(typeof body?.detail === 'string' ? body.detail : `保存失败（${resp.status}）`)
  }
  await refreshServerConfig()
}
