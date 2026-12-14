/**
 * 首屏性能埋点（P4）。
 *
 * 只做本地采集：performance.mark + 一个可读快照，**不上报后端**，
 * 避免为一次性能优化新增接口。
 *
 * 用法：
 *   mark('tasks_request_start')
 *   ...
 *   mark('tasks_request_end')
 *   window.__WB_PERF__()   // { workbench_enter: 0, tasks_request_start: 12, ... }（毫秒，相对 enter）
 *
 * 时间轴以 `workbench_enter` 为 0 点。所有名字去掉 `wb:` 前缀后返回。
 */

const PREFIX = 'wb:'
let origin = 0

export function mark(name: string): void {
  if (typeof performance === 'undefined') return
  try {
    if (!origin) origin = performance.now()
    performance.mark(PREFIX + name)
  } catch {
    /* 埋点失败不能影响业务 */
  }
}

export function measure(from: string, to: string, label?: string): void {
  if (typeof performance === 'undefined') return
  try {
    performance.measure(label ?? `${from}→${to}`, PREFIX + from, PREFIX + to)
  } catch {
    /* 端点缺失时忽略 */
  }
}

export interface PerfSnapshot {
  /** 相对 workbench_enter 的毫秒数 */
  marks: Record<string, number>
  /** 各段耗时（毫秒） */
  measures: Record<string, number>
}

export function perfSnapshot(): PerfSnapshot {
  const marks: Record<string, number> = {}
  const measures: Record<string, number> = {}
  if (typeof performance === 'undefined') return { marks, measures }
  for (const entry of performance.getEntriesByType('mark') as PerformanceMark[]) {
    if (!entry.name.startsWith(PREFIX)) continue
    marks[entry.name.slice(PREFIX.length)] = Math.round(entry.startTime - origin)
  }
  for (const entry of performance.getEntriesByType('measure') as PerformanceMeasure[]) {
    measures[entry.name] = Math.round(entry.duration)
  }
  return { marks, measures }
}

/** 挂到 window，方便 Playwright 直接读取 */
export function installPerfProbe(): void {
  if (typeof window === 'undefined') return
  ;(window as unknown as { __WB_PERF__?: () => PerfSnapshot }).__WB_PERF__ = perfSnapshot
}
