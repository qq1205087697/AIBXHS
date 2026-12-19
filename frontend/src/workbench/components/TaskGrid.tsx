import { useRef, useState, useEffect, useMemo } from 'react'
import { useStore, reuseConfig, editOutputs, removeTask, loadTasks, loadFacets } from '../store'
import TaskCard from './TaskCard'
import BindProductModal from './BindProductModal'
import Pagination from './Pagination'
import { useStudioCanDelete } from '../lib/studioUser'
import { getImageMetas } from '../lib/db'
import type { TaskRecord } from '../types'
import { getTaskHistoryCategory, normalizeProductTitle } from '../lib/taskHistory'
import { getTaskBoundState, MIXED_BOUND_SELECTION_MESSAGE } from '../lib/taskBound'

interface TaskProductGroup {
  key: string
  productName: string
  tasks: TaskRecord[]
}

export default function TaskGrid() {
  // tasks 只持有**当前页**（服务端已按条件筛选并按 created_at DESC, id DESC 排序），
  // 前端不再做任何过滤，否则会和分页打架（筛掉当前页 = 看起来丢数据）。
  const tasks = useStore((s) => s.tasks)
  const hasNewTasks = useStore((s) => s.hasNewTasks)
  const pageLoading = useStore((s) => s.taskPage.loading)
  const total = useStore((s) => s.taskPage.total)
  const setDetailTaskId = useStore((s) => s.setDetailTaskId)

  // 首批元数据预取：一次 /assets?ids=a,b,c 取回前 8 张卡的 CDN 地址。
  // 逐卡调 getImageMeta 时，卡片分帧挂载（实测间隔 ~100ms）永远攒不满 24ms 合批窗口，
  // 首屏因此退化成 5 个单 ID 请求。这里在列表层一次性取完，TaskCard 直接命中缓存。
  useEffect(() => {
    const ids = tasks
      .slice(0, 8)
      .map((t) => t.outputImages?.[0])
      .filter((id): id is string => Boolean(id))
    if (ids.length) void getImageMetas(ids).catch(() => {})
  }, [tasks])
  const setConfirmDialog = useStore((s) => s.setConfirmDialog)
  const canDelete = useStudioCanDelete()
  const selectedTaskIds = useStore((s) => s.selectedTaskIds)
  const setSelectedTaskIds = useStore((s) => s.setSelectedTaskIds)
  const clearSelection = useStore((s) => s.clearSelection)
  const rootRef = useRef<HTMLDivElement>(null)
  const gridRef = useRef<HTMLDivElement>(null)
  const [selectionBox, setSelectionBox] = useState<{ startPageX: number; startPageY: number; currentPageX: number; currentPageY: number } | null>(null)
  const [bindTask, setBindTask] = useState<TaskRecord | null>(null)
  const dragStart = useRef<{ pageX: number; pageY: number } | null>(null)
  const lastClientPoint = useRef<{ x: number; y: number } | null>(null)
  const hasDragged = useRef(false)
  const isDragging = useRef(false)
  const dragScrollIntervalRef = useRef<number | null>(null)
  const dragScrollDirectionRef = useRef<-1 | 1 | null>(null)
  const lastToastTimeRef = useRef(0)
  const suppressClickUntil = useRef(0)
  const startedOnCard = useRef(false)
  const startedWithCtrl = useRef(false)
  const initialSelection = useRef<string[]>([])
  const isMac = /Mac|iPod|iPhone|iPad/.test(navigator.platform)

  const filteredTasks = tasks

  // 按产品名称把当前页任务归套展示：同一产品的 Listing/A+ 多张卡片合成一组，
  // 空产品名称统一归入「未识别产品」。仅在当前页分组（筛选与分页仍在服务端）。
  const productGroups = useMemo<TaskProductGroup[]>(() => {
    const groups: TaskProductGroup[] = []
    const groupMap = new Map<string, TaskProductGroup>()
    for (const task of filteredTasks) {
      const productName = getTaskHistoryCategory(task).productName.trim()
      const key = productName ? normalizeProductTitle(productName) : '__uncategorized__'
      let group = groupMap.get(key)
      if (!group) {
        group = { key, productName, tasks: [] }
        groupMap.set(key, group)
        groups.push(group)
      }
      group.tasks.push(task)
    }
    return groups
  }, [filteredTasks])

  const priorityTaskIds = useMemo(() => new Set(filteredTasks.slice(0, 8).map((task) => task.id)), [filteredTasks])

  const handleDelete = (task: TaskRecord) => {
    setConfirmDialog({
      title: '删除记录',
      message: '确定要删除这条记录吗？关联的图片资源也会被清理（如果没有其他任务引用）。',
      action: () => removeTask(task),
    })
  }

  const getPagePoint = (clientX: number, clientY: number) => ({
    pageX: clientX + window.scrollX,
    pageY: clientY + window.scrollY,
  })

  const beginSelection = (target: HTMLElement, clientX: number, clientY: number, isCtrl: boolean) => {
    const point = getPagePoint(clientX, clientY)

    startedOnCard.current = Boolean(target.closest('.task-card-wrapper'))
    startedWithCtrl.current = isCtrl
    initialSelection.current = [...useStore.getState().selectedTaskIds]

    isDragging.current = true
    hasDragged.current = false
    dragStart.current = point
    lastClientPoint.current = { x: clientX, y: clientY }
    document.body.classList.add('select-none')
    document.body.classList.add('drag-selecting')
    setSelectionBox({
      startPageX: point.pageX,
      startPageY: point.pageY,
      currentPageX: point.pageX,
      currentPageY: point.pageY,
    })
  }

  const updateSelectionFromPoint = (pageX: number, pageY: number) => {
    const start = dragStart.current
    if (!start || !gridRef.current) return

    const minX = Math.min(start.pageX, pageX)
    const maxX = Math.max(start.pageX, pageX)
    const minY = Math.min(start.pageY, pageY)
    const maxY = Math.max(start.pageY, pageY)

    const cards = gridRef.current.querySelectorAll('.task-card-wrapper')
    const newSelected = new Set(initialSelection.current)
    const initialSelected = new Set(initialSelection.current)

    cards.forEach((card) => {
      const rect = card.getBoundingClientRect()
      const taskId = card.getAttribute('data-task-id')
      if (!taskId) return

      const cardLeft = rect.left + window.scrollX
      const cardRight = rect.right + window.scrollX
      const cardTop = rect.top + window.scrollY
      const cardBottom = rect.bottom + window.scrollY

      const isIntersecting =
        minX < cardRight && maxX > cardLeft && minY < cardBottom && maxY > cardTop

      if (isIntersecting) {
        if (initialSelected.has(taskId)) {
          newSelected.delete(taskId)
        } else {
          newSelected.add(taskId)
        }
      } else if (!initialSelected.has(taskId)) {
        newSelected.delete(taskId)
      }
    })

    const nextIds = Array.from(newSelected)
    // 框选只能选中同一绑定状态（已绑定 / 未绑定）；命中混合状态时只保留首个状态并提示
    const stateById = new Map(useStore.getState().tasks.map((t) => [t.id, getTaskBoundState(t)]))
    const refState = nextIds
      .map((id) => stateById.get(id))
      .find((st): st is 'bound' | 'unbound' => st === 'bound' || st === 'unbound') ?? null
    if (refState) {
      const filteredIds = nextIds.filter((id) => {
        const st = stateById.get(id)
        return !st || st === refState
      })
      if (filteredIds.length < nextIds.length) {
        const now = Date.now()
        if (now - lastToastTimeRef.current > 3000) {
          lastToastTimeRef.current = now
          useStore.getState().showToast(MIXED_BOUND_SELECTION_MESSAGE, 'info')
        }
        setSelectedTaskIds(filteredIds)
        return
      }
    }
    setSelectedTaskIds(nextIds)
  }

  useEffect(() => {
    const stopDragScroll = () => {
      if (dragScrollIntervalRef.current) {
        clearInterval(dragScrollIntervalRef.current)
        dragScrollIntervalRef.current = null
      }
      dragScrollDirectionRef.current = null
    }

    const startDragScroll = (direction: -1 | 1) => {
      if (dragScrollIntervalRef.current && dragScrollDirectionRef.current === direction) return
      stopDragScroll()
      dragScrollDirectionRef.current = direction
      dragScrollIntervalRef.current = window.setInterval(() => {
        window.scrollBy({ top: direction * 15, behavior: 'instant' })
      }, 16)
    }

    const endSelection = (clearEmptySurfaceClick = false, suppressClick = false) => {
      if (isDragging.current) {
        document.body.classList.remove('select-none')
        document.body.classList.remove('drag-selecting')
      }
      if (isDragging.current && clearEmptySurfaceClick && !hasDragged.current && !startedOnCard.current && !startedWithCtrl.current) {
        clearSelection()
      }
      if (isDragging.current && suppressClick && hasDragged.current) {
        suppressClickUntil.current = Date.now() + 250
      }
      stopDragScroll()
      isDragging.current = false
      dragStart.current = null
      lastClientPoint.current = null
      setSelectionBox(null)
    }

    const getEventElement = (e: MouseEvent) => {
      if (e.target instanceof Element) return e.target
      return document.elementFromPoint(e.clientX, e.clientY)
    }

    const handleDocumentMouseDown = (e: MouseEvent) => {
      if (e.button !== 0) return
      const target = getEventElement(e)
      if (!target) return
      if (!target.closest('[data-drag-select-surface]')) return
      if (target.closest('[data-input-bar]')) return
      if (target.closest('[data-no-drag-select], [data-lightbox-root]')) return
      if (target.closest('button, a, input, textarea, select')) return

      const isCtrl = isMac ? e.metaKey : e.ctrlKey
      beginSelection(target as HTMLElement, e.clientX, e.clientY, isCtrl)
      e.preventDefault()
    }

    const handleDocumentMouseMove = (e: MouseEvent) => {
      if (!isDragging.current || !dragStart.current) return

      const start = dragStart.current
      const point = getPagePoint(e.clientX, e.clientY)
      lastClientPoint.current = { x: e.clientX, y: e.clientY }
      const distance = Math.hypot(point.pageX - start.pageX, point.pageY - start.pageY)
      if (distance < 6 && !hasDragged.current) return

      hasDragged.current = true
      setSelectionBox({
        startPageX: start.pageX,
        startPageY: start.pageY,
        currentPageX: point.pageX,
        currentPageY: point.pageY,
      })
      updateSelectionFromPoint(point.pageX, point.pageY)
      e.preventDefault()

      const scrollThreshold = 40
      if (e.clientY < scrollThreshold) {
        startDragScroll(-1)
      } else if (e.clientY > window.innerHeight - scrollThreshold) {
        startDragScroll(1)
      } else {
        stopDragScroll()
      }
    }

    const handleDocumentScroll = () => {
      if (!isDragging.current || !dragStart.current || !lastClientPoint.current || !hasDragged.current) return

      const point = getPagePoint(lastClientPoint.current.x, lastClientPoint.current.y)
      const start = dragStart.current
      setSelectionBox({
        startPageX: start.pageX,
        startPageY: start.pageY,
        currentPageX: point.pageX,
        currentPageY: point.pageY,
      })
      updateSelectionFromPoint(point.pageX, point.pageY)
    }

    const handleDocumentWheel = (e: WheelEvent) => {
      if (!isDragging.current) return
      if ((e.buttons & 1) === 0) {
        endSelection()
        return
      }
      if (!hasDragged.current) return
      if (!e.ctrlKey && !e.metaKey) return

      e.preventDefault()
      const now = Date.now()
      if (now - lastToastTimeRef.current > 3000) {
        lastToastTimeRef.current = now
        const keyName = isMac ? '⌘' : 'Ctrl'
        useStore.getState().showToast(`松开 ${keyName} 键使用滚轮，或拖至边缘自动滚动`, 'info')
      }
    }

    const handleDocumentMouseUp = () => {
      endSelection(true, true)
    }

    document.addEventListener('mousedown', handleDocumentMouseDown, true)
    document.addEventListener('mousemove', handleDocumentMouseMove, true)
    document.addEventListener('mouseup', handleDocumentMouseUp, true)
    document.addEventListener('wheel', handleDocumentWheel, { capture: true, passive: false })
    window.addEventListener('scroll', handleDocumentScroll, true)
    return () => {
      stopDragScroll()
      document.removeEventListener('mousedown', handleDocumentMouseDown, true)
      document.removeEventListener('mousemove', handleDocumentMouseMove, true)
      document.removeEventListener('mouseup', handleDocumentMouseUp, true)
      document.removeEventListener('wheel', handleDocumentWheel, true)
      window.removeEventListener('scroll', handleDocumentScroll, true)
    }
  }, [clearSelection, isMac])

  if (!filteredTasks.length) {
    // 有总记录但当前页为空（例如删到最后一页空了）：提示回上一页，而不是"去生图"
    if (total > 0) {
      return (
        <div className="flex flex-col items-center gap-3 py-20 text-gray-400 dark:text-gray-500">
          <p className="text-sm">当前页没有记录</p>
          <button
            type="button"
            onClick={() => void loadTasks(1)}
            className="ios-button bg-[hsl(var(--muted))] px-3 py-2 text-sm font-medium text-gray-700 dark:text-gray-200"
          >
            回到第 1 页
          </button>
        </div>
      )
    }
    return (
      <div className="text-center py-20 text-gray-400 dark:text-gray-500">
        {false ? (
          <p className="text-sm">没有找到匹配的记录</p>
        ) : (
          <>
            <svg
              className="w-16 h-16 mx-auto mb-4 text-gray-200 dark:text-gray-700"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth={1}
                d="M4 16l4.586-4.586a2 2 0 012.828 0L16 16m-2-2l1.586-1.586a2 2 0 012.828 0L20 14m-6-6h.01M6 20h12a2 2 0 002-2V6a2 2 0 00-2-2H6a2 2 0 00-2 2v12a2 2 0 002 2z"
              />
            </svg>
            <p className="text-sm">输入提示词开始生成图片</p>
          </>
        )}
      </div>
    )
  }

  return (
    <div 
      ref={rootRef}
      data-task-grid-root
      className="relative min-h-[50vh]"
    >
      {/* 列数走**容器**断点（见 index.css 的 .wb-task-grid）而不是视口断点：
          嵌入 ERP 后视口比内容区宽 ~250px，按 sm:/xl: 算会多出一列，
          卡片被压窄、文案被截断（实测 443px → 293px）。容器断点以
          「内容区宽度」为判断依据，与独立版同宽时列数完全一致。 */}
      {hasNewTasks && (
        <button
          type="button"
          onClick={() => void loadTasks(1)}
          className="ios-button mb-3 inline-flex items-center gap-1.5 bg-blue-50 px-3 py-2 text-sm font-medium text-blue-600 hover:bg-blue-100 dark:bg-blue-400/10 dark:text-blue-300"
        >
          <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
          </svg>
          有新的生成记录，点击刷新
        </button>
      )}
      <div
        ref={gridRef}
        className={`space-y-6 pb-10 animate-fade-in transition-opacity ${pageLoading ? 'pointer-events-none opacity-50' : ''}`}
      >
        {productGroups.map((group) => (
          <section
            key={group.key}
            data-product-group={group.key}
            className="rounded-2xl border border-black/[0.05] bg-white/40 p-3 dark:border-white/[0.06] dark:bg-white/[0.02]"
          >
            <div className="mb-3 flex items-center gap-2 px-0.5">
              <h3
                className="truncate text-sm font-semibold text-gray-800 dark:text-gray-100"
                title={group.productName || '未识别产品'}
              >
                {group.productName || '未识别产品'}
              </h3>
              <span className="shrink-0 rounded-full bg-[hsl(var(--muted))] px-2 py-0.5 text-[11px] font-medium text-gray-500 dark:text-gray-400">
                {group.tasks.length} 张
              </span>
            </div>
            <div className="wb-task-grid grid gap-4">
              {group.tasks.map((task) => (
                <div key={task.id} className="task-card-wrapper" data-task-id={task.id}>
                  <TaskCard
                    task={task}
                    priority={priorityTaskIds.has(task.id)}
                    onClick={(e) => {
                      if (Date.now() < suppressClickUntil.current) {
                        e.preventDefault()
                        return
                      }
                      suppressClickUntil.current = 0
                      const isCtrl = isMac ? e.metaKey : e.ctrlKey
                      if (isCtrl) {
                        useStore.getState().toggleTaskSelection(task.id)
                        return
                      }

                      setDetailTaskId(task.id)
                    }}
                    onReuse={() => reuseConfig(task)}
                    onEditOutputs={() => editOutputs(task)}
                    onBind={() => setBindTask(task)}
                    onDelete={canDelete ? () => handleDelete(task) : undefined}
                    isSelected={selectedTaskIds.includes(task.id)}
                  />
                </div>
              ))}
            </div>
          </section>
        ))}
      </div>
      <Pagination />
      <BindProductModal
        task={bindTask}
        onClose={() => setBindTask(null)}
        onBound={(msg) => {
          setBindTask(null)
          useStore.getState().showToast(msg, 'success')
          const currentPage = useStore.getState().taskPage.page || 1
          void loadTasks(currentPage).catch(() => {})
          void loadFacets().catch(() => {})
        }}
      />
      {selectionBox && (
        <div
          className="fixed bg-blue-500/20 border border-blue-500/50 pointer-events-none z-[30]"
          style={{
            left: Math.min(selectionBox.startPageX, selectionBox.currentPageX) - window.scrollX,
            top: Math.min(selectionBox.startPageY, selectionBox.currentPageY) - window.scrollY,
            width: Math.abs(selectionBox.currentPageX - selectionBox.startPageX),
            height: Math.abs(selectionBox.currentPageY - selectionBox.startPageY),
          }}
        />
      )}
    </div>
  )
}
