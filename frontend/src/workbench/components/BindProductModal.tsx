/**
 * 图片工作台「绑定产品」弹窗。
 *
 * 把已生成任务的全部输出图绑定到产品库中的某个产品，绑定结果展示在产品详情页「图片资产」区块。
 * - 图片类型（Listing图片 / A+图片）按任务记录自动区分（workflow / amazonSlot / 提示词），无需手动选择。
 * - 支持单任务（task）与多选批量（tasks）两种模式；批量模式逐条按各自任务记录区分类型。
 * - 多选只允许同一绑定状态（已绑定之间 / 未绑定之间）：
 *   未绑定任务 → 选择产品后绑定；已绑定任务 → 展示当前绑定并可批量「解除绑定」，也可选择新目标产品换绑。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import type { TaskRecord } from '../types'
import {
  searchProducts,
  bindTaskToProduct,
  bindTasksToProduct,
  unbindTaskFromProduct,
  unbindTasksFromProduct,
  type StudioProduct,
} from '../lib/db'
import { getTaskHistoryCategory } from '../lib/taskHistory'
import { getPortalRoot } from '../lib/portalRoot'

interface Props {
  /** 单任务模式 */
  task?: TaskRecord | null
  /** 批量模式：多选选中的任务（同一绑定状态；每条按自身记录自动区分 Listing/A+） */
  tasks?: TaskRecord[]
  onClose: () => void
  /** 绑定/解绑成功回调（父组件负责关闭弹窗、提示与刷新列表） */
  onBound: (message: string) => void
}

function inferImageType(task: TaskRecord): 'listing' | 'aplus' {
  if (task.autoBindType === 'aplus' || task.autoBindType === 'listing') return task.autoBindType
  const history = getTaskHistoryCategory(task)
  const workflow = String(task.category?.workflow || history.workflow || '').trim().toLowerCase()
  const slot = String(task.category?.amazonSlot || '').trim().toUpperCase()
  if (workflow === 'amazon-aplus' || slot.startsWith('A+') || task.category?.aPlusType) return 'aplus'
  return 'listing'
}

function isBindableTask(task: TaskRecord): boolean {
  return task.status === 'done' && (task.outputImages?.length || 0) > 0
}

function taskProductName(task: TaskRecord): string {
  return (task.category?.productName || getTaskHistoryCategory(task).productName || '').trim()
}

export default function BindProductModal({ task, tasks, onClose, onBound }: Props) {
  const batchMode = Array.isArray(tasks)
  const targetTasks = useMemo<TaskRecord[]>(() => {
    if (batchMode) return (tasks || []).filter(Boolean)
    return task ? [task] : []
  }, [batchMode, tasks, task])
  const targetKey = targetTasks.map((t) => t.id).join('|')

  const [keyword, setKeyword] = useState('')
  const [products, setProducts] = useState<StudioProduct[]>([])
  const [loading, setLoading] = useState(false)
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const reqRef = useRef(0)

  useEffect(() => {
    if (!targetTasks.length) return
    if (batchMode) {
      // 选中的任务属于同一产品时预填该产品名称，否则空搜索
      const names = Array.from(new Set(targetTasks.map(taskProductName).filter(Boolean)))
      setKeyword(names.length === 1 ? names[0] : '')
      setSelectedId(null)
    } else {
      const t = targetTasks[0]
      setKeyword(taskProductName(t))
      setSelectedId(t.boundProduct?.id ?? null)
    }
    setError(null)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [targetKey])

  const load = useCallback(async (kw: string) => {
    const my = ++reqRef.current
    setLoading(true)
    try {
      const res = await searchProducts(kw, 40, 0, true)
      if (my !== reqRef.current) return
      setProducts(res.items || [])
    } catch (e) {
      if (my !== reqRef.current) return
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      if (my === reqRef.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!targetTasks.length) return
    const timer = window.setTimeout(() => void load(keyword), 250)
    return () => window.clearTimeout(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [targetKey, keyword, load])

  if (!targetTasks.length) return null

  const current = targetTasks[0]
  const bound = !batchMode ? (current.boundProduct || null) : null
  const autoType = inferImageType(current)
  const outputCount = current.outputImages?.length || 0
  const productName = taskProductName(current)

  const bindableTasks = targetTasks.filter(isBindableTask)
  const skippedCount = targetTasks.length - bindableTasks.length
  const bindableUnbound = bindableTasks.filter((t) => !t.boundProduct).length
  const bindableBound = bindableTasks.length - bindableUnbound
  const allBindableBound = bindableTasks.length > 0 && bindableUnbound === 0
  const mixedSelection = bindableTasks.length > 0 && bindableBound > 0 && bindableUnbound > 0
  const listingCount = bindableTasks.filter((t) => inferImageType(t) === 'listing').length
  const aplusCount = bindableTasks.length - listingCount

  // 可绑定任务当前已绑定的产品分布（按产品去重统计，弹窗内展示）
  const boundGroups: { key: string; name: string; productCode: string; count: number }[] = []
  {
    const map = new Map<string, { key: string; name: string; productCode: string; count: number }>()
    for (const t of bindableTasks) {
      const bp = t.boundProduct
      if (!bp) continue
      const key = String(bp.id)
      const cur = map.get(key)
      if (cur) cur.count += 1
      else map.set(key, { key, name: bp.name, productCode: bp.productCode || '', count: 1 })
    }
    boundGroups.push(...Array.from(map.values()))
  }

  const showUnbindButton = batchMode ? allBindableBound : Boolean(bound)

  const handleBind = async () => {
    if (!selectedId) {
      setError('请选择要绑定的产品')
      return
    }
    setSubmitting(true)
    setError(null)
    try {
      if (batchMode) {
        if (!bindableTasks.length) {
          setError('选中的任务中没有已生成完成的图片')
          return
        }
        if (mixedSelection) {
          setError('已绑定产品和未绑定产品的任务不能同时选中，请分别选择后再操作')
          return
        }
        const res = await bindTasksToProduct(
          bindableTasks.map((t) => t.id),
          selectedId,
          allBindableBound ? 'rebind' : 'skip',
        )
        const p = res.product
        const label = p.product_code ? `${p.product_code} ${p.name}` : p.name
        const okItems = (res.items || []).filter((it) => it.ok)
        const okListing = okItems.filter((it) => it.image_type === 'listing').length
        const okAplus = okItems.filter((it) => it.image_type === 'aplus').length
        if (res.success === 0) {
          const firstErr = (res.items || []).find((it) => it.status === 'failed')?.error
          setError(firstErr ? `绑定失败：${firstErr}` : '绑定失败，请重试')
          return
        }
        const reboundCount = okItems.filter((it) => it.status === 'rebound').length
        const parts = [`已绑定 ${res.success} 条任务到产品 ${label}`]
        const typeParts: string[] = []
        if (okListing) typeParts.push(`Listing图片 ${okListing} 条`)
        if (okAplus) typeParts.push(`A+图片 ${okAplus} 条`)
        if (typeParts.length) parts.push(`（${typeParts.join(' / ')}）`)
        if (reboundCount > 0) parts.push(`，其中换绑 ${reboundCount} 条`)
        if ((res.skipped || 0) > 0) parts.push(`，跳过已绑定 ${res.skipped} 条`)
        if (skippedCount > 0) parts.push(`，跳过未生成完成 ${skippedCount} 条`)
        if (res.failed > 0) parts.push(`，失败 ${res.failed} 条`)
        onBound(parts.join(''))
        return
      }
      // 单任务：不传 image_type，由服务端按任务记录自动区分 Listing / A+
      const res = await bindTaskToProduct(current.id, selectedId)
      const p = res.product
      const label = p.product_code ? `${p.product_code} ${p.name}` : p.name
      const typeLabel = res.image_type === 'aplus' ? 'A+图片' : 'Listing图片'
      onBound(`已绑定到产品 ${label}（${typeLabel}，${res.image_count} 张）`)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setSubmitting(false)
    }
  }

  const handleUnbind = async () => {
    setSubmitting(true)
    setError(null)
    try {
      if (batchMode) {
        if (!bindableTasks.length) {
          setError('选中的任务中没有已生成完成的图片')
          return
        }
        if (mixedSelection) {
          setError('已绑定产品和未绑定产品的任务不能同时选中，请分别选择后再操作')
          return
        }
        const res = await unbindTasksFromProduct(bindableTasks.map((t) => t.id))
        if (res.failed > 0 && res.success === 0) {
          const firstErr = (res.items || []).find((it) => !it.ok)?.error
          setError(firstErr ? `解除绑定失败：${firstErr}` : '解除绑定失败，请重试')
          return
        }
        const unboundTasks = (res.items || []).filter((it) => it.ok && (it.unbound || 0) > 0).length
        if (unboundTasks === 0) {
          onBound('所选任务当前没有产品绑定')
          return
        }
        const parts = [`已解除 ${unboundTasks} 条任务的产品绑定`]
        if (res.failed > 0) parts.push(`，失败 ${res.failed} 条`)
        onBound(parts.join(''))
        return
      }
      await unbindTaskFromProduct(current.id)
      onBound('已解除产品绑定')
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setSubmitting(false)
    }
  }

  const submitDisabled =
    submitting ||
    selectedId == null ||
    (batchMode && (bindableTasks.length === 0 || mixedSelection))

  return createPortal(
    <div
      className="fixed inset-0 z-[90] flex items-center justify-center bg-black/40 p-3"
      onClick={() => { if (!submitting) onClose() }}
    >
      <div
        className="flex max-h-[86vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl dark:bg-gray-900"
        onClick={(e) => e.stopPropagation()}
      >
        {/* 头部 */}
        <div className="flex items-center justify-between gap-3 border-b border-gray-100 px-4 py-3 dark:border-white/[0.08]">
          <div className="min-w-0">
            <div className="text-sm font-semibold text-gray-900 dark:text-gray-100">
              绑定产品{batchMode ? `（已选 ${targetTasks.length} 条）` : ''}
            </div>
            <div className="mt-0.5 truncate text-xs text-gray-500 dark:text-gray-400">
              {batchMode
                ? `可绑定 ${bindableTasks.length} 条（${allBindableBound ? '已绑定' : mixedSelection ? '已绑定/未绑定混合' : '未绑定'}）${skippedCount > 0 ? ` · 跳过未生成完成 ${skippedCount} 条` : ''}`
                : `${productName || '未识别产品'} · 生成图 ${outputCount} 张${bound ? ` · 当前已绑定：${bound.productCode ? `${bound.productCode} ` : ''}${bound.name}` : ''}`}
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={submitting}
            className="flex-shrink-0 rounded-lg px-2 py-1 text-xs font-medium text-gray-500 hover:bg-gray-100 disabled:cursor-not-allowed disabled:opacity-50 dark:text-gray-400 dark:hover:bg-white/[0.06]"
          >
            关闭
          </button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3">
          {/* 图片类型：按任务记录自动区分，不可手动修改 */}
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <span className="text-xs font-semibold text-gray-500 dark:text-gray-400">图片类型</span>
            {batchMode ? (
              <>
                {listingCount > 0 && (
                  <span className="rounded-lg bg-gray-100 px-2.5 py-1 text-xs font-semibold text-gray-700 dark:bg-white/[0.08] dark:text-gray-200">
                    Listing图片 {listingCount} 条
                  </span>
                )}
                {aplusCount > 0 && (
                  <span className="rounded-lg bg-blue-50 px-2.5 py-1 text-xs font-semibold text-blue-700 dark:bg-blue-500/15 dark:text-blue-300">
                    A+图片 {aplusCount} 条
                  </span>
                )}
              </>
            ) : (
              <span
                className={`rounded-lg px-2.5 py-1 text-xs font-semibold ${
                  autoType === 'aplus'
                    ? 'bg-blue-50 text-blue-700 dark:bg-blue-500/15 dark:text-blue-300'
                    : 'bg-gray-100 text-gray-700 dark:bg-white/[0.08] dark:text-gray-200'
                }`}
              >
                {autoType === 'aplus' ? 'A+图片' : 'Listing图片'}
              </span>
            )}
            <span className="text-[11px] text-gray-400">
              {batchMode
                ? '按任务记录自动区分，分别归入所选产品的 Listing图片 / A+图片'
                : '按任务记录自动识别'}
            </span>
          </div>
          <div className="mb-3 text-[11px] text-gray-400">
            {batchMode
              ? bindableTasks.length === 0
                ? '选中的任务中没有已生成完成的图片'
                : mixedSelection
                  ? '已绑定产品和未绑定产品的任务不能同时选中，请关闭后分别选择'
                  : allBindableBound
                    ? `选中的 ${bindableTasks.length} 条任务均已绑定产品：可直接解除绑定，或选择新目标产品换绑`
                    : `将绑定 ${bindableTasks.length} 条未绑定任务的图片到下方所选产品的「图片资产」`
              : `将绑定该任务的 ${outputCount} 张生成图到下方所选产品的「图片资产」`}
          </div>

          {/* 批量模式：选中任务的绑定状态 */}
          {batchMode && bindableTasks.length > 0 && (
            <div className="mb-3 rounded-xl border border-gray-100 bg-gray-50/60 p-2.5 dark:border-white/[0.08] dark:bg-white/[0.02]">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-xs font-semibold text-gray-500 dark:text-gray-400">绑定状态</span>
                <span className="rounded-md bg-green-50 px-1.5 py-0.5 text-[11px] font-medium text-green-700 dark:bg-green-500/10 dark:text-green-300">
                  未绑定 {bindableUnbound} 条
                </span>
                {bindableBound > 0 && (
                  <span className="rounded-md bg-amber-50 px-1.5 py-0.5 text-[11px] font-medium text-amber-700 dark:bg-amber-500/10 dark:text-amber-300">
                    已绑定 {bindableBound} 条
                  </span>
                )}
                {skippedCount > 0 && (
                  <span className="rounded-md bg-gray-100 px-1.5 py-0.5 text-[11px] font-medium text-gray-500 dark:bg-white/[0.06] dark:text-gray-400">
                    未生成完成 {skippedCount} 条（跳过）
                  </span>
                )}
              </div>
              {boundGroups.length > 0 && (
                <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px] text-gray-500 dark:text-gray-400">
                  <span>当前已绑定：</span>
                  {boundGroups.map((g) => (
                    <span
                      key={g.key}
                      className="max-w-[220px] truncate rounded bg-white px-1.5 py-0.5 text-gray-600 ring-1 ring-gray-200 dark:bg-white/[0.04] dark:text-gray-300 dark:ring-white/[0.08]"
                      title={g.productCode ? `${g.productCode} ${g.name}` : g.name}
                    >
                      {g.productCode ? `${g.productCode} ` : ''}{g.name} ×{g.count}
                    </span>
                  ))}
                </div>
              )}
              {mixedSelection && (
                <div className="mt-2 text-[11px] text-red-500">
                  已绑定和未绑定的任务不能同时选中，请分别选择后再操作
                </div>
              )}
            </div>
          )}

          {/* 产品搜索 */}
          <input
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            placeholder={batchMode && allBindableBound ? '搜索新目标产品进行换绑（编码 / 名称）' : '搜索产品编码 / 产品名称，如 BXHS-CP-03852'}
            className="ios-field mb-2 h-9 w-full px-3 text-xs text-gray-800 dark:text-gray-100"
          />

          {/* 产品列表 */}
          <div className="max-h-64 overflow-y-auto rounded-xl border border-gray-100 p-1 dark:border-white/[0.08]">
            {loading && products.length === 0 && (
              <div className="py-8 text-center text-xs text-gray-400">搜索中…</div>
            )}
            {!loading && products.length === 0 && (
              <div className="py-8 text-center text-xs text-gray-400">没有匹配的产品</div>
            )}
            {products.map((p) => {
              const pid = p.id
              const active = pid != null && selectedId === pid
              return (
                <button
                  key={`${p.id ?? p.product_code}`}
                  type="button"
                  disabled={pid == null}
                  onClick={() => { if (pid != null) setSelectedId(pid) }}
                  className={`mb-1 flex w-full items-center gap-2 rounded-lg border p-2 text-left transition ${
                    active
                      ? 'border-blue-400 bg-blue-50 dark:border-blue-400/60 dark:bg-blue-500/10'
                      : 'border-transparent hover:bg-gray-50 dark:hover:bg-white/[0.04]'
                  }`}
                >
                  <div className="h-10 w-10 flex-shrink-0 overflow-hidden rounded-lg bg-gray-100 dark:bg-white/[0.06]">
                    {(p.main_image || p.images?.[0]) && (
                      <img
                        src={p.main_image || p.images[0]}
                        alt=""
                        loading="lazy"
                        className="h-full w-full object-cover"
                      />
                    )}
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-xs font-semibold text-gray-800 dark:text-gray-100">{p.name}</div>
                    <div className="mt-0.5 flex items-center gap-1.5 text-[11px] text-gray-500 dark:text-gray-400">
                      <span className="font-mono">{p.product_code}</span>
                      {p.brand ? (<><span>·</span><span>{p.brand}</span></>) : null}
                    </div>
                  </div>
                  {active && (
                    <span className="flex-shrink-0 rounded-full bg-blue-600 px-2 py-0.5 text-[10px] font-semibold text-white">
                      已选
                    </span>
                  )}
                </button>
              )
            })}
          </div>

          {error && <div className="mt-2 text-xs text-red-500">{error}</div>}
        </div>

        {/* 底部 */}
        <div className="flex items-center justify-between gap-3 border-t border-gray-100 px-4 py-3 dark:border-white/[0.08]">
          <div className="text-xs text-gray-500 dark:text-gray-400">
            {batchMode
              ? bindableTasks.length === 0
                ? '选中的任务中没有已生成完成的图片'
                : mixedSelection
                  ? '已绑定和未绑定的任务不能同时选中'
                  : allBindableBound
                    ? selectedId != null
                      ? `将换绑 ${bindableTasks.length} 条任务到所选产品`
                      : `已绑定 ${bindableBound} 条 · 可解除绑定或选择新目标产品换绑`
                    : selectedId != null
                      ? `将绑定 ${bindableUnbound} 条任务`
                      : `将绑定 ${bindableUnbound} 条任务 · 请选择产品`
              : selectedId != null
                ? `绑定为 ${autoType === 'aplus' ? 'A+图片' : 'Listing图片'}（自动识别）`
                : '请选择产品'}
          </div>
          <div className="flex items-center gap-2">
            {showUnbindButton && (
              <button
                type="button"
                disabled={submitting}
                onClick={() => void handleUnbind()}
                className="h-9 rounded-lg border border-red-200 px-3 text-xs font-semibold text-red-600 hover:bg-red-50 disabled:opacity-50 dark:border-red-400/30 dark:text-red-300 dark:hover:bg-red-500/10"
              >
                {batchMode ? `解除绑定（${bindableBound} 条）` : '解除绑定'}
              </button>
            )}
            <button
              type="button"
              disabled={submitting}
              onClick={onClose}
              className="h-9 rounded-lg px-3 text-xs font-semibold text-gray-600 hover:bg-gray-100 disabled:opacity-50 dark:text-gray-300 dark:hover:bg-white/[0.06]"
            >
              取消
            </button>
            <button
              type="button"
              disabled={submitDisabled}
              onClick={() => void handleBind()}
              className={`h-9 rounded-lg px-4 text-xs font-semibold text-white transition ${
                submitDisabled
                  ? 'cursor-not-allowed bg-gray-300 dark:bg-white/[0.08] dark:text-gray-500'
                  : 'bg-blue-600 hover:bg-blue-500'
              }`}
            >
              {submitting ? '提交中…' : (bound || (batchMode && allBindableBound)) ? '确认换绑' : '确认绑定'}
            </button>
          </div>
        </div>
      </div>
    </div>,
    getPortalRoot(),
  )
}
