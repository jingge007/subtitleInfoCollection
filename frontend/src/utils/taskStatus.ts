export interface StatusTag {
  cls: string
  text: string
}

// 任务状态中文文案，覆盖运行态与历史状态
export const TASK_STATUS_LABELS: Record<string, string> = {
  idle: '空闲',
  starting: '准备启动',
  running: '运行中',
  pausing: '正在暂停',
  paused: '已暂停',
  aborting: '正在中止',
  aborted: '已中止',
  finished: '已完成',
  completed: '成功',
  success: '成功',
  partial: '部分失败',
  failed: '失败',
  error: '执行失败',
}

// 任务状态标签颜色，未知状态统一按信息色展示
export const TASK_STATUS_TAGS: Record<string, StatusTag> = {
  idle: { cls: 'info', text: '空闲' },
  starting: { cls: 'run', text: '准备启动' },
  running: { cls: 'run', text: '运行中' },
  pausing: { cls: 'run', text: '正在暂停' },
  paused: { cls: 'info', text: '已暂停' },
  aborting: { cls: 'run', text: '正在中止' },
  aborted: { cls: 'info', text: '已中止' },
  finished: { cls: 'ok', text: '已完成' },
  completed: { cls: 'ok', text: '成功' },
  success: { cls: 'ok', text: '成功' },
  partial: { cls: 'fail', text: '部分失败' },
  failed: { cls: 'fail', text: '失败' },
  error: { cls: 'fail', text: '失败' },
}

export function statusLabel(status: string): string {
  return TASK_STATUS_LABELS[status] ?? status
}

export function statusTag(status: string): StatusTag {
  return TASK_STATUS_TAGS[status] ?? { cls: 'info', text: status || '未知' }
}
