import { useState } from 'react'
import { loadTasks, useStore } from '../store'

/**
 * 传统页码分页条（任务列表用）。
 *
 * 只负责翻页：数据由 store.loadTasks 重新请求当前页，
 * 前端始终只持有当前页的记录，不累积。
 */
export default function Pagination() {
  const page = useStore((s) => s.taskPage.page)
  const pageSize = useStore((s) => s.taskPage.pageSize)
  const total = useStore((s) => s.taskPage.total)
  const loading = useStore((s) => s.taskPage.loading)
  const [jumpValue, setJumpValue] = useState('')

  const totalPages = Math.max(1, Math.ceil(total / pageSize))
  const canPrev = page > 1 && !loading
  const canNext = page < totalPages && !loading

  const go = (target: number) => {
    const next = Math.min(Math.max(1, target), totalPages)
    if (next === page) return
    // 翻页后当前页任务替换，清空旧多选（避免不可见选中残留与已绑定/未绑定混选判断失效）
    useStore.getState().clearSelection()
    void loadTasks(next)
  }

  const handleJump = () => {
    const n = Number(jumpValue)
    if (!Number.isFinite(n)) return
    go(Math.trunc(n))
    setJumpValue('')
  }

  if (total === 0) return null

  return (
    <div className="mt-6 flex flex-wrap items-center justify-center gap-2 pb-6 text-sm">
      <button
        type="button"
        onClick={() => go(page - 1)}
        disabled={!canPrev}
        className={`ios-button inline-flex h-9 items-center gap-1 px-3 font-medium ${
          canPrev
            ? 'bg-[hsl(var(--muted))] text-gray-700 hover:text-gray-900 dark:text-gray-200'
            : 'cursor-not-allowed bg-gray-100 text-gray-300 dark:bg-white/[0.04] dark:text-gray-600'
        }`}
      >
        上一页
      </button>

      <div className="flex items-center gap-2 px-2 text-gray-600 dark:text-gray-300">
        <span className="font-semibold">
          第 {page} / {totalPages} 页
        </span>
        {loading && (
          <span className="inline-flex items-center gap-1 text-xs text-blue-600 dark:text-blue-400">
            <svg className="h-3.5 w-3.5 animate-spin" viewBox="0 0 24 24" fill="none">
              <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
              <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v4a4 4 0 00-4 4H4z" />
            </svg>
            加载中
          </span>
        )}
        <span className="text-xs text-gray-500 dark:text-gray-400">共 {total} 条</span>
      </div>

      <button
        type="button"
        onClick={() => go(page + 1)}
        disabled={!canNext}
        className={`ios-button inline-flex h-9 items-center gap-1 px-3 font-medium ${
          canNext
            ? 'bg-[hsl(var(--muted))] text-gray-700 hover:text-gray-900 dark:text-gray-200'
            : 'cursor-not-allowed bg-gray-100 text-gray-300 dark:bg-white/[0.04] dark:text-gray-600'
        }`}
      >
        下一页
      </button>

      {totalPages > 1 && (
        <div className="flex items-center gap-1.5">
          <input
            value={jumpValue}
            onChange={(e) => setJumpValue(e.target.value.replace(/[^\d]/g, ''))}
            onKeyDown={(e) => {
              if (e.key === 'Enter') handleJump()
            }}
            inputMode="numeric"
            placeholder="页码"
            className="h-9 w-16 rounded-lg border border-black/[0.06] bg-white px-2 text-center text-sm outline-none focus:border-black/20 dark:border-white/[0.08] dark:bg-gray-900 dark:focus:border-white/20"
          />
          <button
            type="button"
            onClick={handleJump}
            className="ios-button h-9 px-2.5 text-xs font-medium bg-[hsl(var(--muted))] text-gray-700 dark:text-gray-200"
          >
            跳转
          </button>
        </div>
      )}
    </div>
  )
}
