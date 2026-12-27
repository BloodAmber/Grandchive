import { post } from '@/utils/request'

export type WorkspaceFile = { id: string; folder: string; name: string; status: string; source: boolean }
export type WorkspaceStatus = {
  root: string; issue: string; revision: string; cursor?: string; pending: number; last: number
  dirs?: string[]; files?: WorkspaceFile[]
}

export async function workspaceAction<T = any>(kb: string, action: string, args: object = {}, signal?: AbortSignal): Promise<T> {
  const reply: any = await post(`/api/v1/knowledge-bases/${encodeURIComponent(kb)}/knowledge/workspace`,
    { ...args, action }, { signal, headers: { 'X-WeKnora-Portable': '1' }, timeout: action === 'status' ? 30000 : 600000 })
  if (!reply?.success) throw new Error(reply?.message || '未能完成文件操作')
  return reply.data
}
