import type { PageResult } from '@/types/common'
import type {
  ApprovalPayload,
  Project,
  ProjectPayload,
  ProjectQuery,
  Task,
  TaskPayload,
  TaskStatus,
} from '@/types/project'
import type { components } from '@/types/api.generated'
import type { User } from '@/types/auth'
import { toContractId, toInternalId } from '@/types/common'
import { adaptPage, adaptProject, adaptProjectBrief, adaptTask, toContractStage, toContractStatus } from './adapters'
import { paths } from './endpoints'
import { request } from './http'

type Api = components['schemas']

/** 材料就绪度（GET /projects/{id}/readiness） */
export interface ProjectReadiness {
  projectId: string
  requiredTypes: string[]
  missingTypes: string[]
  readyCount: number
  missingCount: number
  items: { type: string; state: 'ok' | 'missing'; presentCount: number }[]
}

/**
 * 项目接口。
 *
 * 已迁到契约 v1.3.0 的：list / detail / create / update / submit / approve
 * 仍走旧路径的（见 docs/契约对照表-甲vs乙.md 第 3 节）：
 *   - pending()   契约用 GET /projects?status=pending 表达
 *   - tasks()     契约把任务挂在里程碑下，没有项目级任务列表
 */
export const projectApi = {
  /** 可选指导教师列表（学生发起立项时选人用） */
  async teachers(): Promise<User[]> {
    const list = await request.get<Array<Omit<User, 'id'> & { id: number | string }>>(
      paths.teachers(),
    )
    return list.map((item) => ({ ...item, id: toInternalId(item.id) }))
  },

  async list(query: ProjectQuery): Promise<PageResult<Project>> {
    const page = await request.get<{
      items: Api['ProjectBrief'][]
      total: number
      page: number
      page_size: number
    }>(paths.projects(), {
      params: {
        page: query.page,
        page_size: query.size,
        keyword: query.keyword || undefined,
        status: query.status ? toContractStatus(query.status) : undefined,
        stage: query.stage ? toContractStage(query.stage) : undefined,
        // 契约没有 mine 参数（"我负责的"筛选），先不发，等乙加
      },
    })
    return adaptPage(page, adaptProjectBrief)
  },

  /** 院长专用的待审批列表 —— TODO: 契约缺口，先用 status 过滤替代 */
  async pending(): Promise<Project[]> {
    const page = await request.get<{
      items: Api['ProjectBrief'][]
      total: number
      page: number
      page_size: number
    }>(paths.projects(), { params: { status: 'pending', page: 1, page_size: 100 } })
    return page.items.map(adaptProjectBrief)
  },

  async detail(id: string): Promise<Project> {
    const project = await request.get<Api['Project']>(paths.project(id))
    return adaptProject(project)
  },

  async create(payload: ProjectPayload): Promise<Project> {
    const project = await request.post<Api['Project']>(paths.projects(), {
      name: payload.name,
      description: payload.background || payload.name,
      goals: payload.goal,
      // 契约里里程碑是独立资源（/projects/{id}/milestones），创建时暂不提交
      mentor_id: payload.mentorId ? toContractId(payload.mentorId) : undefined,
    })
    return adaptProject(project)
  },

  /** 修改草稿或被驳回的项目（契约 PATCH /projects/{id}，保存不改变状态） */
  async update(id: string, payload: ProjectPayload): Promise<Project> {
    const project = await request.patch<Api['Project']>(paths.project(id), {
      name: payload.name,
      description: payload.background || payload.name,
      goals: payload.goal,
      mentor_id: payload.mentorId ? toContractId(payload.mentorId) : undefined,
    })
    return adaptProject(project)
  },

  /** 提交审批（draft/rejected → pending） */
  submit(id: string): Promise<Project> {
    return request.post<Project>(paths.projectSubmit(id))
  },

  async approve(id: string, payload: ApprovalPayload): Promise<Project> {
    const project = await request.post<Api['Project']>(paths.projectApproval(id), {
      decision: payload.decision,
      comment: payload.comment,
    })
    return adaptProject(project)
  },

  // ---------------------------------------------------------------- 材料就绪度（FR-07）
  /**
   * 项目材料就绪度：后端只统计 parse_status=searchable 的材料。
   * 返回 { ready_count, missing_count, required_types, items[{type,state,present_count}] }
   */
  async readiness(projectId: string): Promise<ProjectReadiness | null> {
    try {
      const raw = await request.get<{
        project_id: number
        stage: string
        required_types: string[]
        missing_types: string[]
        ready_count: number
        missing_count: number
        items: { type: string; state: string; present_count: number }[]
      }>(paths.projectReadiness(projectId), undefined, { silent: true })
      return {
        projectId: toInternalId(raw.project_id),
        requiredTypes: raw.required_types ?? [],
        missingTypes: raw.missing_types ?? [],
        readyCount: raw.ready_count ?? 0,
        missingCount: raw.missing_count ?? 0,
        items: (raw.items ?? []).map((item) => ({
          type: item.type,
          state: item.state === 'ok' ? 'ok' : 'missing',
          presentCount: item.present_count ?? 0,
        })),
      }
    } catch {
      // 后端没实现 / 项目不可见时返回 null，页面不显示这块
      return null
    }
  },

  // ---------------------------------------------------------------- 里程碑与任务（FR-03）
  /**
   * 契约把任务挂在里程碑下（GET /milestones/{id}/tasks），没有项目级任务列表。
   * 现在做法：先拉里程碑，再并发拉每个里程碑的任务，拍平成页面要的项目级清单。
   * 复杂度是 O(里程碑数)，一个项目通常 3–6 个，可接受；里程碑多了要请乙加聚合接口。
   */
  async tasks(projectId: string): Promise<Task[]> {
    const milestones = await request.get<Api['Milestone'][]>(paths.projectMilestones(projectId))
    if (!milestones || milestones.length === 0) return []
    const groups = await Promise.all(
      milestones.map((milestone) =>
        request
          .get<Api['Task'][]>(paths.milestoneTasks(milestone.id))
          .then((list) =>
            (list ?? []).map((task) =>
              // 补 project_id：契约的 Task 不带它，但项目级清单需要
              adaptTask({ ...task, project_id: milestone.project_id } as Api['Task'] & {
                project_id: number
              }),
            ),
          )
          .catch(() => [] as Task[]),
      ),
    )
    return groups.flat()
  },

  /** 里程碑列表（详情页展示用；契约返回数组） */
  async milestones(projectId: string): Promise<Api['Milestone'][]> {
    return (await request.get<Api['Milestone'][]>(paths.projectMilestones(projectId))) ?? []
  },

  /** 新增里程碑（契约：POST /projects/{id}/milestones） */
  createMilestone(
    projectId: string,
    input: { title: string; dueDate: string },
  ): Promise<Api['Milestone']> {
    return request.post<Api['Milestone']>(paths.projectMilestones(projectId), {
      title: input.title,
      due_date: input.dueDate,
    })
  },

  /** 里程碑改名 / 改截止日期 / 改状态（PATCH，至少传一个字段） */
  async updateMilestone(
    milestoneId: string,
    fields: { title?: string; dueDate?: string; status?: string },
  ): Promise<Api['Milestone']> {
    return request.patch<Api['Milestone']>(paths.milestone(milestoneId), {
      title: fields.title,
      due_date: fields.dueDate,
      status: fields.status,
    })
  },

  /** 删除里程碑（级联删除其下任务） */
  async deleteMilestone(milestoneId: string): Promise<void> {
    await request.del<null>(paths.milestone(milestoneId))
  },

  /** 删除任务 */
  async deleteTask(taskId: string): Promise<void> {
    await request.del<null>(paths.task(taskId))
  },

  async createTask(payload: TaskPayload): Promise<Task> {
    if (!payload.milestoneId) throw new Error('新建任务必须指定里程碑')
    const task = await request.post<Api['Task']>(paths.milestoneTasks(payload.milestoneId), {
      title: payload.title,
      owner_id: payload.ownerId ? toContractId(payload.ownerId) : undefined,
      due_date: payload.dueDate || undefined,
    })
    return adaptTask(task)
  },

  /** 契约的任务更新挂在 /tasks/{id} 上，不再需要项目 id */
  async updateTaskStatus(taskId: string, status: TaskStatus): Promise<Task> {
    const task = await request.patch<Api['Task']>(paths.task(taskId), { status })
    return adaptTask(task)
  },
}
