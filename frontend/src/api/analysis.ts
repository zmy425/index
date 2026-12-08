/**
 * 智能分析（契约 v1.0.0，FR-10~13）
 *
 *   GET  /projects/{project_id}/analyses   分析记录列表（可按 type 过滤）
 *   POST /projects/{project_id}/analyses   发起分析
 *   GET  /analyses/{analysis_id}           结果详情
 *
 * 三种类型：progress（进度）/ quality（质量）/ collaboration（协作）。
 * 契约说明："结果按发起人权限裁剪；学生不看全院对比，且仅限本项目。"
 */
import type { components } from '@/types/api.generated'
import { toInternalId } from '@/types/common'
import { paths } from './endpoints'
import { request } from './http'

type Api = components['schemas']

export type AnalysisType = Api['AnalysisType']
export type AnalysisStatus = Api['AnalysisRun']['status']

export interface AnalysisRun {
  id: string
  projectId: string
  type: AnalysisType
  status: AnalysisStatus
  requesterName: string
  result: Record<string, unknown> | null
  createdAt: string
  finishedAt: string | null
}

export const ANALYSIS_TYPE_META: Record<AnalysisType, { label: string; hint: string }> = {
  progress: { label: '进度分析', hint: '里程碑与任务完成度、逾期情况' },
  quality: { label: '质量分析', hint: '材料完整度、需求覆盖、评审意见' },
  collaboration: { label: '协作分析', hint: '成员分工、会议频率、响应及时性' },
}

export const ANALYSIS_STATUS_META: Record<
  AnalysisStatus,
  { label: string; type: 'info' | 'warning' | 'success' | 'danger' }
> = {
  queued: { label: '排队中', type: 'info' },
  running: { label: '分析中', type: 'warning' },
  done: { label: '已完成', type: 'success' },
  failed: { label: '失败', type: 'danger' },
}

function adaptRun(run: Api['AnalysisRun']): AnalysisRun {
  return {
    id: toInternalId(run.id),
    projectId: toInternalId(run.project_id),
    type: run.type,
    status: run.status,
    requesterName: run.requester?.name ?? '',
    result: (run.result as Record<string, unknown> | null) ?? null,
    createdAt: run.created_at,
    finishedAt: run.finished_at ?? null,
  }
}

export const analysisApi = {
  async list(projectId: string, type?: AnalysisType): Promise<AnalysisRun[]> {
    // 契约的列表接口返回数组（不是分页），见 openapi `/projects/{project_id}/analyses`
    const runs = await request.get<Api['AnalysisRun'][]>(paths.projectAnalyses(projectId), {
      params: type ? { type } : undefined,
    })
    return (runs ?? []).map(adaptRun)
  },

  async create(projectId: string, type: AnalysisType): Promise<AnalysisRun> {
    const run = await request.post<Api['AnalysisRun']>(paths.projectAnalyses(projectId), { type })
    return adaptRun(run)
  },

  async detail(id: string): Promise<AnalysisRun> {
    const run = await request.get<Api['AnalysisRun']>(paths.analysis(id))
    return adaptRun(run)
  },
}
