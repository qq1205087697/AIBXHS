import { useEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { getPortalRoot } from '../lib/portalRoot'
import { getFixedViewport } from '../lib/fixedViewport'
import { onDismissTooltips } from '../lib/tooltipDismiss'

interface ViewportTooltipProps {
  visible: boolean
  children: ReactNode
  className?: string
}

export default function ViewportTooltip({ visible, children, className = '' }: ViewportTooltipProps) {
  const anchorRef = useRef<HTMLSpanElement>(null)
  const tooltipRef = useRef<HTMLDivElement>(null)
  const [position, setPosition] = useState<{
    left: number
    top: number
    arrowLeft: number
    placement: 'top' | 'bottom'
  } | null>(null)

  // Global dismiss: when any modal opens, suppress the tooltip even if
  // the parent still passes visible=true.  Reset when visible goes back
  // to false (so the next hover cycle works normally).
  const [suppressed, setSuppressed] = useState(false)

  useEffect(() => {
    if (!visible) {
      setSuppressed(false)
      return
    }
    return onDismissTooltips(() => setSuppressed(true))
  }, [visible])

  const effectiveVisible = visible && !suppressed

  useEffect(() => {
    if (!effectiveVisible) return

    const hideIfOutside = (event: PointerEvent | TouchEvent) => {
      const target = event.target
      const anchorParent = anchorRef.current?.parentElement
      if (!(target instanceof Node)) return
      if (anchorParent?.contains(target) || tooltipRef.current?.contains(target)) return
      setSuppressed(true)
    }

    document.addEventListener('pointerdown', hideIfOutside, true)
    document.addEventListener('touchstart', hideIfOutside, true)
    return () => {
      document.removeEventListener('pointerdown', hideIfOutside, true)
      document.removeEventListener('touchstart', hideIfOutside, true)
    }
  }, [effectiveVisible])

  useEffect(() => {
    if (!effectiveVisible) {
      setPosition(null)
      return
    }

    const updatePosition = () => {
      const anchor = anchorRef.current?.parentElement
      const el = tooltipRef.current
      if (!anchor || !el) return

      const margin = 8
      const gap = 8
      const anchorRect = anchor.getBoundingClientRect()
      if (!anchor.getClientRects().length || (anchorRect.width === 0 && anchorRect.height === 0)) {
        setPosition(null)
        return
      }

      const tooltipRect = el.getBoundingClientRect()
      // fixed 包含块是 #wb-root（「假视口」，contain:paint），不是浏览器视口：
      // anchor 的 getBoundingClientRect 是视口坐标，直接当 fixed 值写入会在 ERP
      // 嵌入下整体偏移一个侧栏+顶栏的距离（实测「收藏记录」tooltip 漂到别的卡片）。
      // 统一换算到包含块本地坐标系（独立运行无 #wb-root 时退化为视口，行为不变）。
      const viewport = getFixedViewport()
      const anchorLeftLocal = anchorRect.left - viewport.left
      const anchorTopLocal = anchorRect.top - viewport.top
      const anchorBottomLocal = anchorRect.bottom - viewport.top
      const anchorCenter = anchorLeftLocal + anchorRect.width / 2
      const maxLeft = Math.max(margin, viewport.width - tooltipRect.width - margin)
      const left = Math.min(Math.max(anchorCenter - tooltipRect.width / 2, margin), maxLeft)
      const aboveTop = anchorTopLocal - tooltipRect.height - gap
      const placement = aboveTop >= margin ? 'top' : 'bottom'
      const top = placement === 'top' ? aboveTop : anchorBottomLocal + gap

      setPosition((prev) =>
        prev && prev.left === left && prev.top === top
          && prev.arrowLeft === anchorCenter - left && prev.placement === placement
          ? prev
          : { left, top, arrowLeft: anchorCenter - left, placement },
      )
    }

    updatePosition()
    // 显示期间逐帧跟随锚点：卡片内图片懒加载完成、收藏/任务列表重排、容器滚动
    // 都会在不触发 scroll/resize 事件的情况下移动锚点按钮，固定坐标会让 tooltip
    // 「漂移」到别的卡片上（实测：hover 收藏按钮后图片撑开布局，tooltip 留在旧位置）。
    let rafId: number | null = null
    const follow = () => {
      updatePosition()
      rafId = requestAnimationFrame(follow)
    }
    rafId = requestAnimationFrame(follow)
    return () => {
      if (rafId !== null) cancelAnimationFrame(rafId)
    }
  }, [effectiveVisible, children])

  return (
    <>
      <span ref={anchorRef} className="hidden" aria-hidden />
      {effectiveVisible && createPortal(
        <div
          ref={tooltipRef}
          className={`ios-floating-chrome fixed pointer-events-none px-3 py-2 text-xs font-normal text-foreground ${className}`}
          style={{
            left: position?.left ?? 0,
            top: position?.top ?? 0,
            visibility: position ? 'visible' : 'hidden',
            zIndex: 120,
          }}
        >
          {children}
          <div
            className={`absolute left-0 border-4 border-transparent ${position?.placement === 'bottom' ? 'bottom-full border-b-[hsl(var(--surface-glass))]' : 'top-full border-t-[hsl(var(--surface-glass))]'}`}
            style={{
              left: position?.arrowLeft ?? 0,
              transform: 'translateX(-50%)',
            }}
          />
        </div>,
        getPortalRoot(),
      )}
    </>
  )
}
