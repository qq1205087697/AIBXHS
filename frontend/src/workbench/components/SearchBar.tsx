import { useCallback, useEffect, useMemo, useRef } from 'react'
import { loadTasks, removeMultipleTasks, switchTaskScope, updateTaskFilters, useStore } from '../store'
import type { HistoryAspectFilter, HistoryWorkflowFilter } from '../types'
import { ALL_PRODUCT_FILTER, UNCATEGORIZED_PRODUCT_FILTER, getTaskHistoryCategory } from '../lib/taskHistory'
import Select from './Select'
import { TrashIcon } from './icons'
import { useStudioAdmin, useStudioCanDelete } from '../lib/studioUser'

export default function SearchBar() {
  const tasks = useStore((s) => s.tasks)
  const taskScope = useStore((s) => s.taskScope)
  const facets = useStore((s) => s.taskFacets)
  const isAdmin = useStudioAdmin()
  const searchQuery = useStore((s) => s.searchQuery)
  const setSearchQuery = useStore((s) => s.setSearchQuery)
  const filterStatus = useStore((s) => s.filterStatus)
  const filterFavorite = useStore((s) => s.filterFavorite)
  const filterProductName = useStore((s) => s.filterProductName)
  const filterBound = useStore((s) => s.filterBound)
  const filterWorkflow = useStore((s) => s.filterWorkflow)
  const filterAspect = useStore((s) => s.filterAspect)
  const filterRange = useStore((s) => s.filterRange)
  const setConfirmDialog = useStore((s) => s.setConfirmDialog)

  // 产品候选来自服务端 facets（全量统计），不能拿当前页推导。
  // 维度是**产品名称**（旧数据回退商品标题），不是 product_code —— 后者历史全 NULL。
  // facets 尚未返回/为空时兜底用当前页任务的产品名称去重，避免下拉只有「全部产品」。
  const productOptions = useMemo(() => {
    const facetList = facets?.product_names ?? facets?.product_titles ?? []
    let options = facetList.map((o) => ({
      label: `${o.value} (${o.count})`,
      value: o.value as string,
    }))
    let uncategorized = facets?.uncategorized_count ?? 0
    if (!options.length) {
      const counts = new Map<string, number>()
      let localUncategorized = 0
      for (const task of tasks) {
        const name = getTaskHistoryCategory(task).productName.trim()
        if (name) counts.set(name, (counts.get(name) || 0) + 1)
        else localUncategorized += 1
      }
      options = Array.from(counts.entries()).map(([name, count]) => ({
        label: `${name} (${count})`,
        value: name,
      }))
      if (!uncategorized) uncategorized = localUncategorized
    }
    // 已选产品不在候选里（例如筛选后当前页为空、facets 未返回）时保留选项，避免下拉显示原始值
    if (
      filterProductName &&
      filterProductName !== ALL_PRODUCT_FILTER &&
      filterProductName !== UNCATEGORIZED_PRODUCT_FILTER &&
      !options.some((o) => o.value === filterProductName)
    ) {
      options = [{ label: filterProductName, value: filterProductName }, ...options]
    }
    return [
      { label: '全部产品', value: ALL_PRODUCT_FILTER },
      ...options,
      ...(uncategorized > 0
        ? [{ label: `未识别产品 (${uncategorized})`, value: UNCATEGORIZED_PRODUCT_FILTER }]
        : []),
    ]
  }, [facets, tasks, filterProductName])

  // 搜索防抖：输入立即回显，350ms 后才请求（避免每个字符打一次库）
  const searchTimer = useRef<number | null>(null)
  useEffect(() => () => {
    if (searchTimer.current) window.clearTimeout(searchTimer.current)
  }, [])
  const handleSearchChange = useCallback((value: string) => {
    setSearchQuery(value)
    if (searchTimer.current) window.clearTimeout(searchTimer.current)
    searchTimer.current = window.setTimeout(() => {
      // 搜索后当前页任务会替换：清空旧多选，避免不可见选中残留与绑定状态混选
      useStore.getState().clearSelection()
      void loadTasks(1)
    }, 350)
  }, [setSearchQuery])

  // 当前页即筛选结果（服务端已过滤），这里只用于「清空当前页记录」的计数
  const filteredTasks = tasks

  const hasActiveFilters = Boolean(
    searchQuery.trim() ||
    filterFavorite ||
    filterStatus !== 'all' ||
    filterProductName ||
    filterBound !== 'all' ||
    filterWorkflow !== 'all' ||
    filterAspect !== 'all' ||
    filterRange !== 'all',
  )
  const productFilterActive = Boolean(filterProductName)
  const canDelete = useStudioCanDelete()
  const clearLabel = productFilterActive
    ? '清空该产品'
    : hasActiveFilters ? '清空筛选结果' : '清空历史'

  const handleClearHistory = useCallback(() => {
    if (!filteredTasks.length) return
    const taskIds = filteredTasks.map((task) => task.id)
    setConfirmDialog({
      title: clearLabel,
      message: `确定要删除当前页的 ${taskIds.length} 条记录吗？关联图片资源会在没有其他记录引用时一起清理。`,
      confirmText: '确认清空',
      action: () => {
        void removeMultipleTasks(taskIds)
      },
    })
  }, [clearLabel, filteredTasks, setConfirmDialog])

  return (
    // relative + z-30：.ios-material/.ios-card 都带 backdrop-filter，各自形成层叠上下文；
    // 不加显式层级时，DOM 里靠后的任务卡会盖住筛选下拉（选项看不见）。
    <div data-no-drag-select className="ios-material relative z-30 mb-4 mt-6 flex flex-col gap-2 p-2 lg:flex-row lg:items-center">
      <div className="z-20 flex min-w-0 flex-wrap items-center gap-2">
        {/* 可见范围切换：仅管理员可见。默认「我的任务」，
            跨租户永远隔离（后端按 tenant_id 硬过滤），这里只切换同租户内的可见范围。 */}
        {isAdmin && (
          <div
            className="flex items-center rounded-[10px] bg-[hsl(var(--muted))] p-0.5"
            title="我的任务：只看自己；全部任务：看本租户所有成员（跨租户始终隔离）"
          >
            {(['mine', 'tenant'] as const).map((scope) => (
              <button
                key={scope}
                type="button"
                onClick={() => void switchTaskScope(scope)}
                className={`rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
                  taskScope === scope
                    ? 'bg-white text-gray-900 shadow-sm dark:bg-white/15 dark:text-white'
                    : 'text-gray-500 hover:text-gray-700 dark:text-gray-400 dark:hover:text-gray-200'
                }`}
              >
                {scope === 'mine' ? '我的任务' : '全部任务'}
              </button>
            ))}
          </div>
        )}
        <button
          onClick={() => void updateTaskFilters({ filterFavorite: !filterFavorite })}
          className={`ios-button p-2.5 ${
            filterFavorite
              ? 'bg-yellow-50 text-yellow-500 dark:bg-yellow-500/10'
              : 'bg-[hsl(var(--muted))] text-gray-400 hover:text-gray-700 dark:hover:text-gray-200'
          }`}
          title={filterFavorite ? '取消只看收藏' : '只看收藏'}
        >
          <svg className="w-5 h-5" fill={filterFavorite ? 'currentColor' : 'none'} stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M11.049 2.927c.3-.921 1.603-.921 1.902 0l1.519 4.674a1 1 0 00.95.69h4.915c.969 0 1.371 1.24.588 1.81l-3.976 2.888a1 1 0 00-.363 1.118l1.518 4.674c.3.922-.755 1.688-1.538 1.118l-3.976-2.888a1 1 0 00-1.176 0l-3.976 2.888c-.783.57-1.838-.197-1.538-1.118l1.518-4.674a1 1 0 00-.363-1.118l-3.976-2.888c-.784-.57-.38-1.81.588-1.81h4.914a1 1 0 00.951-.69l1.519-4.674z" />
          </svg>
        </button>
        <div className="relative w-28">
          <Select
            value={filterStatus}
            onChange={(val) => void updateTaskFilters({ filterStatus: val as any })}
            options={[
              { label: '全部状态', value: 'all' },
              { label: '已完成', value: 'done' },
              { label: '生成中', value: 'running' },
              { label: '失败', value: 'error' },
            ]}
            className="ios-select-trigger px-3 py-2.5 text-sm"
          />
        </div>
        <div className="relative w-40 sm:w-48">
          <Select
            value={filterProductName}
            onChange={(val) => void updateTaskFilters({ filterProductName: String(val) })}
            options={productOptions}
            searchable
            searchKeepFirst
            searchPlaceholder="输入产品名称搜索"
            className="ios-select-trigger px-3 py-2.5 text-sm"
          />
        </div>
        <div className="relative w-32">
          <Select
            value={filterBound}
            onChange={(val) => void updateTaskFilters({ filterBound: val as any })}
            options={[
              { label: '全部绑定状态', value: 'all' },
              { label: '已绑定产品', value: 'bound' },
              { label: '未绑定产品', value: 'unbound' },
            ]}
            className="ios-select-trigger px-3 py-2.5 text-sm"
          />
        </div>
        <div className="relative w-28">
          <Select
            value={filterWorkflow}
            onChange={(val) => void updateTaskFilters({ filterWorkflow: val as HistoryWorkflowFilter })}
            options={[
              { label: '全部来源', value: 'all' },
              { label: 'Listing 图', value: 'amazon-listing' },
              { label: 'A+ 图', value: 'amazon-aplus' },
              { label: '图片编辑', value: 'seedream-edit' },
              { label: '普通生图', value: 'gallery' },
              { label: 'Agent', value: 'agent' },
            ]}
            className="ios-select-trigger px-3 py-2.5 text-sm"
          />
        </div>
        <div className="relative w-28">
          <Select
            value={filterRange}
            onChange={(val) => void updateTaskFilters({ filterRange: val as typeof filterRange })}
            options={[
              { label: '全部时间', value: 'all' },
              { label: '今天', value: 'today' },
              { label: '近 7 天', value: '7d' },
              { label: '近 30 天', value: '30d' },
              { label: '近 90 天', value: '90d' },
            ]}
            className="ios-select-trigger px-3 py-2.5 text-sm"
          />
        </div>
        <div className="relative w-28">
          <Select
            value={filterAspect}
            onChange={(val) => void updateTaskFilters({ filterAspect: val as HistoryAspectFilter })}
            options={[
              { label: '全部形状', value: 'all' },
              { label: '方图', value: 'square' },
              { label: '横幅图', value: 'landscape' },
              { label: '竖图', value: 'portrait' },
            ]}
            className="ios-select-trigger px-3 py-2.5 text-sm"
          />
        </div>
      </div>
      <div className="relative z-10 min-w-[12rem] flex-1">
        <svg
          className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-gray-400 dark:text-gray-500"
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={2}
            d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"
          />
        </svg>
        <input
          value={searchQuery}
          onChange={(e) => handleSearchChange(e.target.value)}
          type="text"
          placeholder="搜索提示词、参数..."
          className="ios-search-field w-full py-2.5 pl-10 pr-4 text-sm outline-none"
        />
      </div>
      {canDelete && (
      <button
        type="button"
        onClick={handleClearHistory}
        disabled={!filteredTasks.length}
        title={filteredTasks.length ? `删除当前范围内的 ${filteredTasks.length} 条历史记录` : '没有可清空的记录'}
        className={`ios-button inline-flex h-[42px] shrink-0 items-center justify-center gap-1.5 px-3 text-sm font-medium ${
          filteredTasks.length
            ? 'bg-red-50 text-red-600 hover:bg-red-100 dark:bg-red-400/10 dark:text-red-300'
            : 'cursor-not-allowed bg-gray-100 text-gray-300 dark:bg-white/[0.04] dark:text-gray-600'
        }`}
      >
        <TrashIcon className="h-4 w-4" />
        <span className="whitespace-nowrap">{clearLabel}</span>
      </button>
      )}
    </div>
  )
}
