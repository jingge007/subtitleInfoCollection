import { ElMessage } from 'element-plus'

import { api } from '@/api/bridge'

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

// 打开本地路径，空值与失败给出明确提示
export async function openPath(path?: string | null): Promise<void> {
  const target = String(path ?? '').trim()
  if (!target || target === '加载中…' || target === 'undefined' || target === 'null') {
    ElMessage.warning('路径为空，无法打开')
    return
  }
  try {
    await api.shellOpenPath(target)
  } catch (error) {
    ElMessage.error(errorText(error))
  }
}

// 打开网页链接，仅放行 http/https
export async function openUrl(url?: string | null): Promise<void> {
  const target = String(url ?? '').trim()
  if (!target) {
    ElMessage.warning('链接为空，无法打开')
    return
  }
  if (!/^https?:\/\//i.test(target)) {
    ElMessage.error('只支持打开 http/https 链接')
    return
  }
  try {
    await api.shellOpenUrl(target)
  } catch (error) {
    ElMessage.error(errorText(error))
  }
}
