/**
 * 工作台的当前用户与管理员判定。
 *
 * 权限来源只有一个：服务端 `/api/ai-studio/config` 返回的 `user.is_admin`。
 * 前端不根据用户名、部门、URL 参数之类猜角色——设置里能看到 API Key，
 * 猜错一次就是泄露。
 *
 * 用法：
 *   - 组件里：`const isAdmin = useStudioAdmin()`，用它决定是否渲染入口
 *   - 事件/动作里：`isStudioAdmin()`（同步读缓存，未加载完按「非管理员」处理）
 */
import { useEffect, useState } from 'react'
import { fetchStudioConfig, type StudioConfigUser } from './db'

let cachedUser: StudioConfigUser | null = null
let loadPromise: Promise<StudioConfigUser | null> | null = null
let loaded = false
const listeners = new Set<() => void>()

function emit() {
  for (const listener of listeners) listener()
}

/** 已缓存的用户；未加载完成时为 null */
export function getStudioUser(): StudioConfigUser | null {
  return cachedUser
}

/** 配置是否已从服务端取过（用于区分"还没加载"与"确定不是管理员"） */
export function isStudioUserLoaded(): boolean {
  return loaded
}

/** 同步判定：只有拿到服务端的 is_admin=true 才算管理员 */
export function isStudioAdmin(): boolean {
  return cachedUser?.is_admin === true
}

/**
 * 同步判定：能否删除记录 / 清空历史。
 *
 * 权限码 image_workbench:delete 由服务端在 /config 里下发为 `can_delete`；
 * 管理员始终为 true（服务端已把 admin 算进去）。未加载完成按「不能删」处理，
 * 避免按钮先出现再消失。真正的拦截仍在 DELETE 接口上，这里只控制展示与点击。
 */
export function isStudioCanDelete(): boolean {
  if (!loaded) return false
  return cachedUser?.is_admin === true || cachedUser?.can_delete === true
}

/** 拉一次用户信息（进程内只请求一次，失败不缓存以便重试） */
export function loadStudioUser(): Promise<StudioConfigUser | null> {
  if (loadPromise) return loadPromise
  loadPromise = fetchStudioConfig()
    .then((res) => {
      cachedUser = res.user
      loaded = true
      return cachedUser
    })
    .catch(() => {
      loadPromise = null
      return null
    })
    .finally(() => {
      emit()
    })
  return loadPromise
}

/**
 * 换账号时清空缓存。
 *
 * 必须清：`is_admin` / `can_delete` 是**按人**下发的，换人后继续沿用会让非管理员
 * 看到设置入口（里面有明文 Key）。清完 emit 一次，让已挂载的组件立刻退回「非管理员」。
 */
export function resetStudioUser(): void {
  cachedUser = null
  loadPromise = null
  loaded = false
  emit()
}

/** 组件用的管理员判定；加载完成前返回 false，避免入口先闪出来再消失 */export function useStudioAdmin(): boolean {
  const [isAdmin, setIsAdmin] = useState<boolean>(() => isStudioAdmin())

  useEffect(() => {
    let alive = true
    const sync = () => {
      if (alive) setIsAdmin(isStudioAdmin())
    }
    listeners.add(sync)
    if (!loaded) void loadStudioUser()
    sync()
    return () => {
      alive = false
      listeners.delete(sync)
    }
  }, [])

  return isAdmin
}

/** 组件用的删除权限判定；加载完成前返回 false（按钮先不出现） */
export function useStudioCanDelete(): boolean {
  const [canDelete, setCanDelete] = useState<boolean>(() => isStudioCanDelete())

  useEffect(() => {
    let alive = true
    const sync = () => {
      if (alive) setCanDelete(isStudioCanDelete())
    }
    listeners.add(sync)
    if (!loaded) void loadStudioUser()
    sync()
    return () => {
      alive = false
      listeners.delete(sync)
    }
  }, [])

  return canDelete
}
