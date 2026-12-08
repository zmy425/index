<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import dayjs from 'dayjs'
import { projectApi, type ProjectReadiness } from '@/api/project'
import { memberApi } from '@/api/member'
import { can } from '@/policy/can'
import { useAuthStore } from '@/stores/auth'
import type { Project, Task, TaskStatus } from '@/types/project'
import { PROJECT_STAGE_META, PROJECT_STATUS_META } from '@/types/project'
import { MATERIAL_TYPE_META, fromContractMaterialType, type MaterialType } from '@/types/material'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const project = ref<Project | null>(null)
const loading = ref(false)
const notFound = ref(false)

const projectId = computed(() => String(route.params.id ?? ''))

const isOwner = computed(() => project.value?.ownerId === auth.user?.id)
const canEdit = computed(
  () =>
    Boolean(project.value) &&
    isOwner.value &&
    (project.value?.status === 'draft' || project.value?.status === 'rejected') &&
    can(auth.user, 'project:edit'),
)
const canSubmit = computed(() => {
  const p = project.value
  const me = auth.user
  if (!p || !me) return false
  if (p.status !== 'draft' && p.status !== 'rejected') return false
  if (!can(me, 'project:submit')) return false
  // ADR-003：教师本人的项目由自己提交；学生发起的项目由指导教师提交
  return p.ownerId === me.id || (Boolean(p.mentorId) && p.mentorId === me.id)
})
/** 学生本人看自己的草稿：只能等指导教师确认 */
const awaitingMentor = computed(
  () =>
    Boolean(project.value) &&
    project.value?.ownerId === auth.user?.id &&
    Boolean(project.value?.mentorId) &&
    project.value?.status === 'draft',
)
const canApprove = computed(() => project.value?.status === 'pending' && can(auth.user, 'project:approve'))

async function load() {
  loading.value = true
  notFound.value = false
  try {
    project.value = await projectApi.detail(projectId.value)
    // 契约里里程碑是独立资源（GET /projects/{id}/milestones），详情对象不带它
    const [milestones, ready, members] = await Promise.all([
      projectApi.milestones(projectId.value).catch(() => []),
      projectApi.readiness(projectId.value),
      memberApi.list(projectId.value).catch(() => []),
    ])
    readiness.value = ready
    if (project.value) {
      project.value.memberNames = members.map((item) => item.name)
      const mentorId = project.value.mentorId
      project.value.mentorName = mentorId
        ? members.find((item) => item.userId === mentorId)?.name
        : undefined
    }
    if (project.value && milestones.length > 0) {
      project.value.milestones = milestones.map((item) => ({
        id: String(item.id),
        title: item.title,
        dueDate: item.due_date,
        status:
          item.status === 'in_progress' ? 'doing' : item.status === 'done' ? 'done' : 'todo',
      })) as typeof project.value.milestones
    }
    await loadTasks()
  } catch {
    notFound.value = true
  } finally {
    loading.value = false
  }
}

/** 材料就绪度（FR-07）：后端只统计 parse_status=searchable 的材料 */
const readiness = ref<ProjectReadiness | null>(null)

function readinessPercent(): number {
  const r = readiness.value
  if (!r) return 0
  const total = r.readyCount + r.missingCount
  return total === 0 ? 0 : Math.round((r.readyCount / total) * 100)
}

function typeLabelOf(type: string): string {
  // 就绪度返回的是后端类型名（minutes/deliverable），先归一再用前端枚举取中文
  return MATERIAL_TYPE_META[fromContractMaterialType(type)]?.label ?? type
}

function goMaterialsByType(type: string) {
  void router.push({ path: '/materials', query: { type } })
}

// ---------------------------------------------------------------- 任务清单（FR-03）
const tasks = ref<Task[]>([])
const taskLoading = ref(false)
const taskSaving = ref(false)
const taskDialog = ref(false)

const TASK_STATUS_META: Record<TaskStatus, { label: string; type: 'info' | 'warning' | 'success' }> = {
  todo: { label: '未开始', type: 'info' },
  doing: { label: '进行中', type: 'warning' },
  done: { label: '已完成', type: 'success' },
}

const taskForm = ref({ milestoneId: '', title: '', ownerId: '', ownerName: '', dueDate: '' })

/** 谁能维护任务：项目负责人本人，或教师/院长 */
const canManageTask = computed(
  () => isOwner.value || Boolean(auth.user?.roles.some((r) => r === 'teacher' || r === 'principal')),
)

async function loadTasks() {
  taskLoading.value = true
  try {
    tasks.value = await projectApi.tasks(projectId.value)
  } catch {
    tasks.value = []
  } finally {
    taskLoading.value = false
  }
}

async function changeTaskStatus(row: Task, status: TaskStatus) {
  try {
    // 契约的任务更新挂在 /tasks/{id}，不再需要项目 id
    await projectApi.updateTaskStatus(row.id, status)
    row.status = status
    ElMessage.success(`已标记为「${TASK_STATUS_META[status].label}」`)
  } catch {
    ElMessage.error('状态更新失败')
    await loadTasks()
  }
}

// ---------------------------------------------------------------- 新增里程碑（FR-03）
const milestoneDialog = ref(false)
const milestoneSaving = ref(false)
const milestoneForm = ref({ title: '', dueDate: '' })

function openMilestoneDialog() {
  milestoneForm.value = {
    title: '',
    dueDate: dayjs().add(30, 'day').format('YYYY-MM-DD'),
  }
  milestoneDialog.value = true
}

async function submitMilestone() {
  if (!milestoneForm.value.title.trim()) {
    ElMessage.warning('请填写里程碑标题')
    return
  }
  if (!milestoneForm.value.dueDate) {
    ElMessage.warning('请选择截止日期')
    return
  }
  milestoneSaving.value = true
  try {
    await projectApi.createMilestone(projectId.value, {
      title: milestoneForm.value.title.trim(),
      dueDate: milestoneForm.value.dueDate,
    })
    milestoneDialog.value = false
    ElMessage.success('里程碑已添加')
    await load()
  } catch {
    ElMessage.error('添加失败')
  } finally {
    milestoneSaving.value = false
  }
}

// ---------------------------------------------------------------- 里程碑 / 任务的改名与删除
async function renameMilestone(row: { id: string; title: string }) {
  let title = row.title
  try {
    const result = await ElMessageBox.prompt('修改里程碑名称（留空取消）', '里程碑改名', {
      inputValue: row.title,
      inputValidator: (value) => (String(value).trim() ? true : '名称不能为空'),
      confirmButtonText: '保存',
      cancelButtonText: '取消',
    })
    title = String(result.value).trim()
  } catch {
    return
  }
  try {
    await projectApi.updateMilestone(row.id, { title })
    ElMessage.success('已改名')
    await load()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '改名失败')
  }
}

async function removeMilestone(row: { id: string; title: string }) {
  try {
    await ElMessageBox.confirm(
      `删除里程碑「${row.title}」会**同时删除它下面的所有任务**，确定继续？`,
      '删除里程碑',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消', dangerouslyUseHTMLString: false },
    )
  } catch {
    return
  }
  try {
    await projectApi.deleteMilestone(row.id)
    ElMessage.success('里程碑已删除')
    await load()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '删除失败')
  }
}

async function removeTask(row: Task) {
  try {
    await ElMessageBox.confirm(`确定删除任务「${row.title}」？删除后不可恢复。`, '删除任务', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  try {
    await projectApi.deleteTask(row.id)
    ElMessage.success('任务已删除')
    await loadTasks()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '删除失败')
  }
}

function openTaskDialog() {
  taskForm.value = {
    milestoneId: project.value?.milestones?.[0]?.id ?? '',
    title: '',
    ownerId: auth.user?.id ?? '',
    ownerName: auth.displayName,
    dueDate: dayjs().add(7, 'day').format('YYYY-MM-DD'),
  }
  taskDialog.value = true
}

async function submitTask() {
  if (!taskForm.value.milestoneId) {
    ElMessage.warning('请选择所属里程碑')
    return
  }
  if (!taskForm.value.title.trim()) {
    ElMessage.warning('请填写任务标题')
    return
  }
  if (!taskForm.value.dueDate) {
    ElMessage.warning('请选择截止日期')
    return
  }
  taskSaving.value = true
  try {
    const created = await projectApi.createTask({ ...taskForm.value })
    tasks.value.push(created)
    taskDialog.value = false
    ElMessage.success('任务已添加')
  } catch {
    ElMessage.error('添加失败')
  } finally {
    taskSaving.value = false
  }
}

onMounted(load)

async function submitProject() {
  if (!project.value) return
  try {
    await ElMessageBox.confirm('确认提交审批？提交后需院长处理，期间不可修改。', '提交审批', {
      type: 'warning',
      confirmButtonText: '提交',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  await projectApi.submit(project.value.id)
  ElMessage.success('已提交审批')
  await load()
}

function edit() {
  void router.push({ name: 'project-new', query: { id: projectId.value } })
}

function goApprovals() {
  void router.push({ name: 'approvals' })
}
</script>

<template>
  <div v-loading="loading" class="page">
    <div class="page-header">
      <div>
        <h2>{{ project?.name ?? '项目详情' }}</h2>
        <p class="sub">
          <template v-if="project">
            {{ project.code }} · 负责人 {{ project.ownerName }} ·
            {{ PROJECT_STAGE_META[project.stage].label }}
          </template>
        </p>
      </div>
      <div style="display: flex; gap: 8px">
        <el-button @click="router.back()">返回</el-button>
        <el-button v-if="canEdit" @click="edit">编辑</el-button>
        <el-button v-if="canSubmit" type="warning" @click="submitProject">提交审批</el-button>
        <el-button v-if="canApprove" type="primary" @click="goApprovals">去审批</el-button>
      </div>
    </div>

    <el-result v-if="notFound" icon="warning" title="项目不存在或无权访问" sub-title="越权访问统一返回此提示，不暴露项目是否存在">
      <template #extra>
        <el-button type="primary" @click="router.push({ name: 'projects' })">返回项目列表</el-button>
      </template>
    </el-result>

    <template v-else-if="project">
      <div class="card">
        <div class="card-body">
          <el-descriptions :column="3" border size="small">
            <el-descriptions-item label="项目编号">{{ project.code }}</el-descriptions-item>
            <el-descriptions-item label="状态">
              <el-tag :type="PROJECT_STATUS_META[project.status].type" size="small">
                {{ PROJECT_STATUS_META[project.status].label }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="当前阶段">{{ PROJECT_STAGE_META[project.stage].label }}</el-descriptions-item>
            <el-descriptions-item label="负责人">{{ project.ownerName }}</el-descriptions-item>
            <el-descriptions-item label="指导教师">{{ project.mentorName ?? '—' }}</el-descriptions-item>
            <el-descriptions-item label="成员">{{ project.memberNames.join('、') }}</el-descriptions-item>
            <el-descriptions-item label="创建时间">
              {{ dayjs(project.createdAt).format('YYYY-MM-DD HH:mm') }}
            </el-descriptions-item>
          </el-descriptions>

          <el-alert
            v-if="awaitingMentor"
            class="mt-16"
            type="info"
            :closable="false"
            title="等待指导教师确认"
            :description="`本项目由学生发起，需 ${project.mentorName ?? '指导教师'} 确认并提交后，才进入院长审批（ADR-003）`"
          />
          <el-alert
            v-else-if="project.approval.status === 'pending'"
            class="mt-16"
            type="warning"
            :closable="false"
            title="该项目正在等待院长审批"
            :description="`提交时间：${project.submittedAt ? dayjs(project.submittedAt).format('YYYY-MM-DD HH:mm') : '—'}`"
          />
          <el-alert
            v-else-if="project.approval.status === 'approved'"
            class="mt-16"
            type="success"
            :closable="false"
            title="已通过立项审批"
            :description="`审批人 ${project.approval.reviewerName ?? '—'}：${project.approval.comment || '无意见'}`"
          />
          <el-alert
            v-else-if="project.approval.status === 'rejected'"
            class="mt-16"
            type="error"
            :closable="false"
            title="立项申请被驳回"
            :description="`审批人 ${project.approval.reviewerName ?? '—'}：${project.approval.comment || '无意见'}`"
          />
        </div>
      </div>

      <div class="card">
        <div class="card-body">
          <strong>立项背景</strong>
          <p class="body-text">{{ project.background || '（未填写）' }}</p>
          <strong>项目目标</strong>
          <p class="body-text">{{ project.goal || '（未填写）' }}</p>
        </div>
      </div>

      <!-- 材料就绪度（FR-07）：按"可检索"算，缺的类型可直接跳到材料库 -->
      <div v-if="readiness" class="card">
        <div class="card-body">
          <div class="kb-panel-title">
            <strong>材料就绪度</strong>
            <span class="muted">
              已就绪 {{ readiness.readyCount }} / {{ readiness.readyCount + readiness.missingCount }} 类
              <span class="muted">（只算已解析完成、可检索的材料）</span>
            </span>
          </div>

          <div class="kb-progress readiness-bar">
            <i :style="{ width: `${readinessPercent()}%` }" />
          </div>

          <div class="readiness-grid">
            <button
              v-for="item in readiness.items"
              :key="item.type"
              class="readiness-item"
              :class="item.state"
              :title="item.state === 'ok' ? `已有 ${item.presentCount} 份` : '缺少该类型材料，点击去材料库上传'"
              @click="item.state === 'missing' ? goMaterialsByType(item.type) : undefined"
            >
              <span class="ri-dot">{{ item.state === 'ok' ? '✓' : '!' }}</span>
              <span class="ri-label">{{ typeLabelOf(item.type) }}</span>
              <span class="ri-count">{{ item.presentCount }} 份</span>
            </button>
          </div>

          <p v-if="readiness.missingCount > 0" class="muted mt-12">
            还缺 {{ readiness.missingCount }} 类材料。结项前补齐这几类，验收时材料才齐备；
            解析中的材料不计入。
          </p>
        </div>
      </div>

      <div class="card">
        <div class="card-body">
          <div class="section-head">
            <strong>里程碑（{{ project.milestones.length }}）</strong>
            <el-button v-if="canManageTask" size="small" type="primary" plain @click="openMilestoneDialog">
              新增里程碑
            </el-button>
          </div>
          <el-table class="mt-12" :data="project.milestones" size="small" border>
            <el-table-column type="index" label="#" width="50" />
            <el-table-column prop="title" label="里程碑" min-width="220" />
            <el-table-column prop="dueDate" label="截止日期" width="140" />
            <el-table-column label="状态" width="100">
              <template #default="{ row }">
                <el-tag size="small" :type="row.status === 'done' ? 'success' : row.status === 'doing' ? 'warning' : 'info'">
                  {{ row.status === 'done' ? '已完成' : row.status === 'doing' ? '进行中' : '未开始' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column v-if="canManageTask" label="操作" width="140" fixed="right">
              <template #default="{ row }">
                <el-button link type="primary" @click="renameMilestone(row)">改名</el-button>
                <el-button link type="danger" @click="removeMilestone(row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
          <div v-if="!project.milestones.length" class="muted mt-8">
            还没有里程碑，点「新增里程碑」建第一条。
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-body">
          <div class="section-head">
            <strong>任务清单（{{ tasks.length }}）</strong>
            <el-button v-if="canManageTask" size="small" type="primary" plain @click="openTaskDialog">
              添加任务
            </el-button>
          </div>
          <p class="muted mt-8">
            任务挂在项目下，可直接切换状态；里程碑用于把任务归到阶段里。
          </p>
          <el-table v-loading="taskLoading" class="mt-12" :data="tasks" size="small" border>
            <el-table-column type="index" label="#" width="50" />
            <el-table-column prop="title" label="任务" min-width="240" show-overflow-tooltip />
            <el-table-column prop="ownerName" label="责任人" width="100" />
            <el-table-column prop="dueDate" label="截止日期" width="120" />
            <el-table-column label="状态" width="132">
              <template #default="{ row }">
                <el-select
                  v-if="canManageTask"
                  :model-value="row.status"
                  size="small"
                  style="width: 104px"
                  @change="(val: TaskStatus) => changeTaskStatus(row, val)"
                >
                  <el-option v-for="(meta, key) in TASK_STATUS_META" :key="key" :label="meta.label" :value="key" />
                </el-select>
                <el-tag v-else size="small" :type="TASK_STATUS_META[row.status as TaskStatus].type">
                  {{ TASK_STATUS_META[row.status as TaskStatus].label }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column v-if="canManageTask" label="操作" width="90" fixed="right">
              <template #default="{ row }">
                <el-button link type="danger" @click="removeTask(row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
          <div v-if="!tasks.length && !taskLoading" class="muted mt-8">还没有任务，点「添加任务」建第一条。</div>
        </div>
      </div>

      <div class="card">
        <div class="card-body">
          <strong>流转记录</strong>
          <el-timeline class="mt-12">
            <el-timeline-item
              v-for="(item, index) in [...project.history].reverse()"
              :key="index"
              :timestamp="dayjs(item.at).format('YYYY-MM-DD HH:mm')"
              placement="top"
            >
              <div>{{ item.action }} · {{ item.actorName }}</div>
              <div v-if="item.comment" class="muted">{{ item.comment }}</div>
            </el-timeline-item>
          </el-timeline>
        </div>
      </div>
    </template>

    <el-dialog v-model="milestoneDialog" title="新增里程碑" width="430px">
      <el-form label-width="86px">
        <el-form-item label="里程碑" required>
          <el-input v-model="milestoneForm.title" placeholder="例如：需求评审通过" maxlength="200" />
        </el-form-item>
        <el-form-item label="截止日期" required>
          <el-date-picker
            v-model="milestoneForm.dueDate"
            type="date"
            value-format="YYYY-MM-DD"
            style="width: 100%"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="milestoneDialog = false">取消</el-button>
        <el-button type="primary" :loading="milestoneSaving" @click="submitMilestone">添加</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="taskDialog" title="添加任务" width="430px">
      <el-form label-width="86px">
        <el-form-item label="所属里程碑" required>
          <el-select v-model="taskForm.milestoneId" placeholder="选择里程碑" style="width: 100%">
            <el-option
              v-for="item in project?.milestones ?? []"
              :key="item.id"
              :label="item.title"
              :value="item.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="任务标题" required>
          <el-input v-model="taskForm.title" placeholder="例如：完成访客预约原型评审" />
        </el-form-item>
        <el-form-item label="责任人">
          <el-input v-model="taskForm.ownerName" disabled />
        </el-form-item>
        <el-form-item label="截止日期" required>
          <el-date-picker
            v-model="taskForm.dueDate"
            type="date"
            value-format="YYYY-MM-DD"
            style="width: 100%"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="taskDialog = false">取消</el-button>
        <el-button type="primary" :loading="taskSaving" @click="submitTask">添加</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.body-text {
  margin: 6px 0 16px;
  font-size: 13px;
  line-height: 1.8;
  color: #33405a;
  white-space: pre-wrap;
}

/* ---------------------------------------------------------------- 材料就绪度 */
.readiness-bar {
  height: 7px;
  margin: 4px 0 14px;
}

.readiness-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 10px;
}

.readiness-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border-radius: var(--kb-radius-sm);
  border: 1px solid var(--kb-line);
  background: var(--kb-surface);
  font-family: inherit;
  font-size: 12.5px;
  text-align: left;
  cursor: default;
}

.readiness-item.missing {
  cursor: pointer;
  border-style: dashed;
  border-color: rgba(183, 121, 31, 0.55);
  background: rgba(183, 121, 31, 0.06);
}

.readiness-item.missing:hover {
  background: rgba(183, 121, 31, 0.12);
}

.ri-dot {
  flex: none;
  width: 18px;
  height: 18px;
  display: grid;
  place-items: center;
  border-radius: 50%;
  font-size: 11px;
  font-weight: 700;
}

.readiness-item.ok .ri-dot {
  background: rgba(108, 143, 90, 0.16);
  color: var(--kb-accent);
}

.readiness-item.missing .ri-dot {
  background: rgba(183, 121, 31, 0.18);
  color: var(--kb-warn);
}

.ri-label {
  flex: 1;
  color: var(--kb-text);
}

.ri-count {
  color: var(--kb-muted);
  font-variant-numeric: tabular-nums;
}
</style>
