/**
 * 服务端配置的本地缓存与合并逻辑。
 *
 * 设计要点：
 * - 服务端是**配置类字段**的唯一真源；偏好类字段（enterSubmit、agent*、
 *   风格参考图 …）仍留在各人本地，不参与同步。
 * - 管理员读到的配置里带明文 Key（服务端加密存储、只对管理员解密下发），
 *   所以换浏览器/换管理员登录时，地址 / Key / 模型都能直接填进输入框。
 * - 该模块不 import store，避免与 store.ts 形成循环依赖；调用方把 settings 传进来。
 */
import { StudioSettingsError } from './studioSettingsApi'
import {
  fetchServerSettings,
  fetchStudioEntry,
  type StudioConfigSubset,
  type StudioEntryProfile,
  type StudioEntryResponse,
  type StudioSettingsResponse,
} from './studioSettingsApi'
import type { AppSettings } from '../types'

let settingsCache: StudioSettingsResponse | null = null
let entryCache: StudioEntryResponse | null = null
let settingsInflight: Promise<StudioSettingsResponse | null> | null = null

export function getServerSettingsCache(): StudioSettingsResponse | null {
  return settingsCache
}

export function setServerSettingsCache(next: StudioSettingsResponse | null): void {
  settingsCache = next
}

/** 换账号时清空：管理员的配置里带明文 Key，代理视图也是按账号下发的，都不能跨人复用。 */
export function resetStudioSettingsSync(): void {
  settingsCache = null
  entryCache = null
  settingsInflight = null
}

export function getStudioEntryCache(): StudioEntryResponse | null {
  return entryCache
}

/** 拿服务端配置（管理员）。403 视为"不是管理员"，返回 null 而不是抛错。 */
export async function loadServerSettings(force = false): Promise<StudioSettingsResponse | null> {
  if (!force && settingsCache) return settingsCache
  if (!force && settingsInflight) return settingsInflight
  settingsInflight = fetchServerSettings()
    .then((resp) => {
      settingsCache = resp
      return resp
    })
    .catch((err) => {
      if (err instanceof StudioSettingsError && err.status === 403) return null
      throw err
    })
    .finally(() => {
      settingsInflight = null
    })
  return settingsInflight
}

/** 拿代理视图（所有人）。失败返回 null，不阻塞首屏。 */
export async function loadStudioEntry(force = false): Promise<StudioEntryResponse | null> {
  if (!force && entryCache) return entryCache
  try {
    entryCache = await fetchStudioEntry()
    return entryCache
  } catch {
    return null
  }
}

/** 把服务端配置合并进本地 settings：配置类覆盖，偏好类保留 */
export function mergeServerSettingsInto(local: AppSettings, doc: StudioConfigSubset): AppSettings {
  // 服务端下发的 apiKey 是明文（仅管理员可读），合并时保留：
  // 这样设置页里的输入框能与服务端完全一致，出图也能直接用。
  const profiles = (doc.profiles || []).map((profile) => ({ ...profile }))
  const merged: AppSettings = {
    ...local,
    activeProfileId: doc.activeProfileId || local.activeProfileId,
    amazonPlannerProfileId: doc.amazonPlannerProfileId ?? local.amazonPlannerProfileId,
    seedreamEditorProfileId: doc.seedreamEditorProfileId ?? local.seedreamEditorProfileId,
    apiSetupMode: doc.apiSetupMode || local.apiSetupMode,
    customProviders: doc.customProviders ?? local.customProviders,
    profiles,
  }
  if (doc.providerOrder) merged.providerOrder = doc.providerOrder
  // 不在这里调 normalizeSettings：apiProfiles → serverConfig → 本模块 会成环，
  // 且服务端下发的 profile 已经是完整结构，直接合并即可。
  return merged
}

/** 当前生效配置所对应的 Key 尾号（保留给旧调用，新 UI 直接显示明文） */
export function serverKeyHint(profileId: string): string {
  return settingsCache?.key_hints?.[profileId] || ''
}

/** 服务端配置里与某个 profile id 完全对应的那条（给 applyServerProfile 判断走不走代理） */
export function entryProfileById(profileId: string): StudioEntryProfile | null {
  const entry = entryCache
  if (!entry?.has_server_settings) return null
  return (entry.profiles || []).find((profile) => profile.id === profileId) ?? null
}

/**
 * 服务端配置里与某个用途对应的 profile（给 `applyServerProfile` 覆盖 apiMode/model 用）。
 * slot 认 `image/generation`、`planner/planning`、`editor/editing`。
 */
export function entryProfileForSlot(slot: string): StudioEntryProfile | null {
  const entry = entryCache
  if (!entry?.has_server_settings) return null
  const id = slot === 'planner' || slot === 'planning'
    ? entry.amazonPlannerProfileId
    : slot === 'editor' || slot === 'editing'
      ? entry.seedreamEditorProfileId
      : entry.activeProfileId
  if (!id) return null
  return (entry.profiles || []).find((profile) => profile.id === id) ?? null
}
