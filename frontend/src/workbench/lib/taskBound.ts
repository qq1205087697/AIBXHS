import type { TaskRecord } from '../types'

/** 任务绑定状态：已绑定产品 / 未绑定产品（多选只允许同一状态） */
export type TaskBoundState = 'bound' | 'unbound'

export function getTaskBoundState(task: TaskRecord | null | undefined): TaskBoundState {
  return task?.boundProduct ? 'bound' : 'unbound'
}

export const MIXED_BOUND_SELECTION_MESSAGE =
  '已绑定产品和未绑定产品的任务不能同时选中，请先按「绑定状态」筛选后分别操作'
