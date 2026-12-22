import { useEffect, useState, type ReactNode } from 'react'
import { useLocation } from 'react-router-dom'
import RatingOptimizationBot from '../pages/RatingOptimizationBot'
import ImageWorkbenchApp from '../pages/ImageWorkbenchApp'
import InventoryBot from '../pages/InventoryBot'
import VideoUploadCenter from '../pages/VideoUploadCenter'

// 需要常驻缓存（keep-alive）的页面路由；渲染函数接收 active（当前是否激活），
// 需要「返回页签时静默刷新最新数据」的页面可据此在 false→true 时重新拉取
const KEEP_ALIVE_PATHS: Record<string, (active: boolean) => ReactNode> = {
  '/rating-optimization': () => <RatingOptimizationBot />,
  // 图片工作台已并入 ERP 前端（B 方案，原生页面）：常驻可避免切页签时卸载，
  // 生图/策划的进行中状态不会丢
  '/image-workbench': () => <ImageWorkbenchApp />,
  // 库存机器人（2026-12-15）：常驻保留筛选/搜索/分页/排序/展开行/滚动位置；
  // 从其他页签返回时由 active 触发静默刷新最新数据（不重置页面状态）
  '/inventory': (active) => <InventoryBot active={active} />,
  // 媒体任务中心（2026-12-15）：常驻保留当前阶段页签/分页/筛选/勾选/滚动位置；
  // 返回时静默刷新最新列表与计数（不置 loading），隐藏期间暂停轮询
  '/video-upload': (active) => <VideoUploadCenter active={active} />,
}

/**
 * 页面缓存宿主：渲染在 MainLayout 内容区（与 children 并列、位置稳定），
 * 被缓存的页面首次进入时挂载，之后切换路由仅隐藏（display:none）不卸载，
 * 从而保留用户的筛选、搜索、分页等操作状态，切回时无需重新刷新。
 */
export default function KeepAliveHost() {
  const location = useLocation()
  const activePath = Object.keys(KEEP_ALIVE_PATHS).find((p) => location.pathname === p)
  const [mountedPaths, setMountedPaths] = useState<string[]>([])

  useEffect(() => {
    if (activePath) {
      // 去重放在函数式更新内部：StrictMode 下 effect 会双重调用，
      // 闭包中的 mountedPaths 是旧值，仅靠外层 includes 判断会重复追加
      setMountedPaths((prev) => (prev.includes(activePath) ? prev : [...prev, activePath]))
    }
  }, [activePath])

  if (mountedPaths.length === 0) return null

  return (
    <>
      {mountedPaths.map((path) => {
        const active = location.pathname === path
        return (
          <div
            key={path}
            style={{
              display: active ? 'flex' : 'none',
              flexDirection: 'column',
              flex: 1,
              minHeight: 0,
            }}
          >
            {KEEP_ALIVE_PATHS[path](active)}
          </div>
        )
      })}
    </>
  )
}
