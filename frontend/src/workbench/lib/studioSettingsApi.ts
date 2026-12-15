/**
 * 图片工作台「服务端配置」API 客户端。
 *
 * 服务端存的是**整份 settings 文档**（字段与 localStorage 里的配置同构），租户内所有
 * 管理员共用一份，但保存按用途块（图片生成 / AI 策划 / Seedream 编辑）各自独立提交。
 *
 * 约定：
 * - 读（仅管理员）：`profile.apiKey` 直接是明文，管理员在设置页里看到的就是真正生效的值
 * - 写：每个 profile 的 `apiKey` 留空 = 沿用、`__CLEAR__` = 清除、有值 = 新增 Key 版本；
 *   原样回传服务端下发的明文会被后端识别为"沿用"，不会产生多余版本
 * - 按块保存不带版本号：服务端读最新版本只改这一块，两个管理员改不同块不会互相 409
 */
import { authorizedFetch } from './aiStudioAuth'
import type { ApiProfile, CustomProviderDefinition } from '../types'

const API = '/api/ai-studio'

/** 按块保存的三个用途 */
export type StudioSlot = 'image' | 'planner' | 'editor'

/** 服务端持久化的配置子集（偏好类字段不上传） */
export interface StudioConfigSubset {
  profiles: ApiProfile[]
  activeProfileId: string
  amazonPlannerProfileId: string
  seedreamEditorProfileId: string
  apiSetupMode: 'standard' | 'single-connection'
  customProviders: CustomProviderDefinition[]
  providerOrder?: string[]
  [key: string]: unknown
}

export interface StudioSettingsResponse {
  version: number
  settings: StudioConfigSubset | null
  key_hints: Record<string, string>
  capabilities: Record<string, unknown>
  updated_by: number | null
  updated_by_name: string
  updated_at: string | null
  has_server_settings: boolean
  /** 保存时后端回告：被忽略的非配置键 */
  ignored_keys?: string[]
  warnings?: string[]
}

/** 普通用户可见的最小视图：只有代理地址与元数据，没有真实上游 / Key / Manifest */
export interface StudioEntryProfile {
  id: string
  name: string
  provider: string
  apiMode: string
  model: string
  timeout?: number
  /** 请求形态：P1 后端代发后会从视图移除 */
  codexCli?: boolean
  responseFormatB64Json?: boolean
  baseUrl: string
  hasKey: boolean
}

export interface StudioEntryResponse {
  enterprise_mode: string
  enabled: boolean
  has_server_settings: boolean
  version: number
  activeProfileId?: string
  amazonPlannerProfileId?: string
  seedreamEditorProfileId?: string
  apiSetupMode?: string
  profiles: StudioEntryProfile[]
  capabilities: Record<string, unknown>
}

export interface StudioConflictInfo {
  currentVersion: number
  updatedByName: string
  updatedAt?: string | null
}

export class StudioSettingsError extends Error {
  status: number
  conflict?: StudioConflictInfo

  constructor(message: string, status: number, conflict?: StudioConflictInfo) {
    super(message)
    this.name = 'StudioSettingsError'
    this.status = status
    this.conflict = conflict
  }
}

async function readError(resp: Response, fallback: string): Promise<StudioSettingsError> {
  let payload: unknown = null
  try {
    payload = await resp.json()
  } catch {
    payload = null
  }
  const detail = (payload as { detail?: unknown } | null)?.detail
  if (typeof detail === 'string') return new StudioSettingsError(detail, resp.status)
  if (detail && typeof detail === 'object') {
    const obj = detail as Record<string, unknown>
    const conflict = typeof obj.current_version === 'number'
      ? {
          currentVersion: obj.current_version,
          updatedByName: typeof obj.updated_by_name === 'string' ? obj.updated_by_name : '',
          updatedAt: typeof obj.updated_at === 'string' ? obj.updated_at : null,
        }
      : undefined
    return new StudioSettingsError(
      typeof obj.message === 'string' ? obj.message : fallback,
      resp.status,
      conflict,
    )
  }
  return new StudioSettingsError(fallback, resp.status)
}

export async function fetchServerSettings(): Promise<StudioSettingsResponse> {
  const resp = await authorizedFetch(`${API}/settings`, { method: 'GET' })
  if (!resp.ok) throw await readError(resp, '读取服务端配置失败')
  return await resp.json() as StudioSettingsResponse
}

export async function saveServerSettings(
  baseVersion: number,
  settings: StudioConfigSubset,
  capabilities?: Record<string, unknown>,
): Promise<StudioSettingsResponse> {
  const body: Record<string, unknown> = { base_version: baseVersion, settings }
  if (capabilities !== undefined) body.capabilities = capabilities
  const resp = await authorizedFetch(`${API}/settings`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!resp.ok) throw await readError(resp, '保存到服务端失败')
  return await resp.json() as StudioSettingsResponse
}

export async function revealProfileKey(profileId: string): Promise<{ api_key: string; key_version: number }> {
  const resp = await authorizedFetch(
    `${API}/settings/profiles/${encodeURIComponent(profileId)}/reveal-key`,
    { method: 'POST' },
  )
  if (!resp.ok) throw await readError(resp, '查看 Key 失败')
  return await resp.json() as { api_key: string; key_version: number }
}

/**
 * 按块保存：只提交这一块正在编辑的配置。
 *
 * 服务端会读最新版本、只替换这个 profile 并改对应指针，别的块不受影响；
 * 返回保存后的整份文档（含各 profile 的明文 Key）与版本号。
 */
export async function saveServerSlot(
  slot: StudioSlot,
  profile: ApiProfile,
  apiSetupMode?: 'standard' | 'single-connection',
): Promise<StudioSettingsResponse> {
  const body: Record<string, unknown> = { profile }
  if (apiSetupMode) body.apiSetupMode = apiSetupMode
  const resp = await authorizedFetch(`${API}/settings/slot/${slot}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!resp.ok) throw await readError(resp, '保存失败')
  return await resp.json() as StudioSettingsResponse
}

export interface ProfileTestResult {
  profile_id: string
  provider: string
  model: string
  url: string
  reachable: boolean
  ok: boolean
  status: number | null
  message: string
}

export async function testServerProfile(profileId: string): Promise<ProfileTestResult> {
  const resp = await authorizedFetch(`${API}/settings/test`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ profile_id: profileId }),
  })
  if (!resp.ok) throw await readError(resp, '测试连接失败')
  return await resp.json() as ProfileTestResult
}

export async function fetchStudioEntry(): Promise<StudioEntryResponse> {
  const resp = await authorizedFetch(`${API}/entry`, { method: 'GET' })
  if (!resp.ok) throw await readError(resp, '读取工作台入口失败')
  return await resp.json() as StudioEntryResponse
}
