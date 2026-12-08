<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import dayjs from 'dayjs'
import EmptyState from '@/components/EmptyState.vue'
import { projectApi } from '@/api/project'
import {
  PROJECT_ROLE_META,
  joinStatusMeta,
  memberApi,
  type Invite,
  type JoinRequest,
  type ProjectMember,
  type ProjectRole,
} from '@/api/member'
import type { Project } from '@/types/project'

const projects = ref<Project[]>([])
const projectId = ref('')
const tab = ref<'members' | 'requests'>('members')

const members = ref<ProjectMember[]>([])
const requests = ref<JoinRequest[]>([])
const loading = ref(false)

/** 能力探测结果缓存：后端没实现的接口不要每次进页面/切项目都打一遍（否则网络面板一片 404） */
let joinRequestsMissing = false

/**
 * 后端能力探测：契约里有、但乙的实现里可能还没做的接口。
 * 之前用 Promise.all 并发取"成员 + 加入申请"，一个 404 就把成员列表也拖没了，
 * 还连弹 6 个 Not Found。现在两个接口分开请求，缺哪个就把对应功能置灰并说明。
 */
const requestsSupported = ref(true)
const inviteSupported = ref(true)
const editSupported = ref(true)

const invite = ref<Invite | null>(null)
const inviteLoading = ref(false)

const ROLES: ProjectRole[] = ['leader', 'teacher', 'student']

const pendingCount = computed(() => requests.value.filter((item) => item.status === 'pending').length)

const unsupportedHints = computed(() => {
  const hints: string[] = []
  if (!requestsSupported.value) hints.push('加入申请（/join-requests）')
  if (!inviteSupported.value) hints.push('生成邀请码（/invites）')
  if (!editSupported.value) hints.push('改角色 / 移除成员（PATCH、DELETE /members/{user_id}）')
  return hints
})

async function loadProjects() {
  const result = await projectApi.list({ page: 1, size: 50 })
  projects.value = result.list
  if (!projectId.value) projectId.value = result.list[0]?.id ?? ''
}

/**
 * 并发闸门：进页面时 loadProjects 设 projectId 会触发 watch，
 * 容易和首次 load 撞在一起，把同一个接口打两遍（网络面板一片重复 404）。
 */
let inFlight: Promise<void> | null = null

async function load() {
  if (inFlight) return inFlight
  inFlight = doLoad().finally(() => {
    inFlight = null
  })
  return inFlight
}

async function doLoad() {
  if (!projectId.value) {
    members.value = []
    requests.value = []
    return
  }
  loading.value = true

  // 1) 成员列表：失败就是真失败
  try {
    members.value = await memberApi.list(projectId.value)
    editSupported.value = true
  } catch (error) {
    members.value = []
    ElMessage.error(error instanceof Error ? error.message : '加载成员失败')
  }

  // 2) 加入申请：后端没实现时返回 null，页面自己降级，不弹错
  if (joinRequestsMissing) {
    requestsSupported.value = false
    requests.value = []
  } else {
    try {
      const list = await memberApi.listJoinRequests(projectId.value)
      if (list === null) {
        joinRequestsMissing = true
        requestsSupported.value = false
        requests.value = []
        if (tab.value === 'requests') tab.value = 'members'
      } else {
        requestsSupported.value = true
        requests.value = list
      }
    } catch {
      requestsSupported.value = false
      requests.value = []
    }
  }

  loading.value = false
}

async function changeRole(member: ProjectMember, role: ProjectRole) {
  if (role === member.role) return
  try {
    const updated = await memberApi.updateRole(projectId.value, member.userId, role)
    if (updated === null) {
      editSupported.value = false
      ElMessage.warning('后端还没实现「调整成员角色」接口，已恢复原值')
      await load()
      return
    }
    ElMessage.success(`已把 ${member.name} 设为${PROJECT_ROLE_META[role].label}`)
    await load()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '调整角色失败')
    await load()
  }
}

async function removeMember(member: ProjectMember) {
  try {
    await ElMessageBox.confirm(
      `确定把 ${member.name} 移出本项目？移除后他将立即失去本项目材料的访问权。`,
      '移除成员',
      { type: 'warning', confirmButtonText: '移除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    const removed = await memberApi.remove(projectId.value, member.userId)
    if (!removed) {
      editSupported.value = false
      ElMessage.warning('后端还没实现「移除成员」接口')
      return
    }
    ElMessage.success('已移除')
    await load()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '移除失败')
  }
}

async function createInvite() {
  inviteLoading.value = true
  try {
    const created = await memberApi.createInvite(projectId.value)
    if (created === null) {
      inviteSupported.value = false
      ElMessage.warning('后端还没实现「生成邀请码」接口，这块暂时不可用')
      return
    }
    invite.value = created
    ElMessage.success('邀请码已生成')
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '生成邀请码失败')
  } finally {
    inviteLoading.value = false
  }
}

async function copyInvite() {
  if (!invite.value) return
  try {
    await navigator.clipboard.writeText(invite.value.code)
    ElMessage.success('邀请码已复制')
  } catch {
    ElMessage.info(`邀请码：${invite.value.code}`)
  }
}

async function review(item: JoinRequest, approve: boolean) {
  let role: ProjectRole = item.role ?? 'student'
  if (approve) {
    try {
      const result = await ElMessageBox.prompt(
        `以什么角色通过 ${item.userName} 的申请？`,
        '通过加入申请',
        {
          inputValue: role,
          inputPlaceholder: 'leader / teacher / student',
          confirmButtonText: '通过',
          cancelButtonText: '取消',
          inputValidator: (value) =>
            ['leader', 'teacher', 'student'].includes(String(value).trim()) ||
            '只能填 leader / teacher / student',
        },
      )
      role = String(result.value).trim() as ProjectRole
    } catch {
      return
    }
  }
  try {
    await memberApi.reviewJoinRequest(projectId.value, item.id, approve, role)
    ElMessage.success(approve ? '已通过' : '已驳回')
    await load()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '审批失败')
  }
}

watch(projectId, () => {
  invite.value = null
  void load()
})

onMounted(async () => {
  await loadProjects()
  await load()
})
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h2>授权管理</h2>
        <p class="sub">
          管理项目成员与角色；加人只能走"邀请码 → 申请 → 审批"，移除成员会立即收回其材料访问权。
        </p>
      </div>
    </div>

    <div class="card">
      <div class="card-body">
        <div class="toolbar">
          <el-select v-model="projectId" placeholder="选择项目" style="width: 260px" filterable>
            <el-option v-for="p in projects" :key="p.id" :label="p.name" :value="p.id" />
          </el-select>
          <el-button :loading="loading" @click="load">刷新</el-button>
        </div>

        <el-alert
          v-if="unsupportedHints.length"
          type="warning"
          :closable="false"
          show-icon
          class="mb-12"
          title="后端还没实现这些能力，相关按钮已置灰"
          :description="`缺少：${unsupportedHints.join('、')}。契约里有，但 backend 的 planning 路由只实现了成员读取；补齐后页面会自动恢复可用。`"
        />

        <el-tabs v-model="tab">
          <el-tab-pane label="成员" name="members">
            <el-table v-loading="loading" :data="members" border stripe>
              <el-table-column prop="name" label="姓名" width="130" />
              <el-table-column prop="account" label="账号" width="140">
                <template #default="{ row }">{{ row.account || '—' }}</template>
              </el-table-column>
              <el-table-column label="角色" width="170">
                <template #default="{ row }">
                  <el-select
                    :model-value="row.role"
                    size="small"
                    :disabled="!editSupported"
                    style="width: 120px"
                    @change="(value: ProjectRole) => changeRole(row, value)"
                  >
                    <el-option
                      v-for="role in ROLES"
                      :key="role"
                      :label="PROJECT_ROLE_META[role].label"
                      :value="role"
                    />
                  </el-select>
                </template>
              </el-table-column>
              <el-table-column label="角色说明" min-width="200">
                <template #default="{ row }">
                  <span class="muted">{{ PROJECT_ROLE_META[row.role as ProjectRole].hint }}</span>
                </template>
              </el-table-column>
              <el-table-column label="加入时间" width="170">
                <template #default="{ row }">{{ dayjs(row.joinedAt).format('YYYY-MM-DD HH:mm') }}</template>
              </el-table-column>
              <el-table-column label="操作" width="110" fixed="right">
                <template #default="{ row }">
                  <el-tooltip :disabled="editSupported" content="后端还没实现移除成员接口" placement="top">
                    <span>
                      <el-button link type="danger" :disabled="!editSupported" @click="removeMember(row)">
                        移除
                      </el-button>
                    </span>
                  </el-tooltip>
                </template>
              </el-table-column>
              <template #empty>
                <EmptyState compact title="这个项目还没有成员" hint="项目通过审核后，负责人与指导教师会成为首批成员。" />
              </template>
            </el-table>

            <div class="invite-card">
              <div class="invite-head">
                <strong>邀请码</strong>
                <span class="muted">
                  {{ inviteSupported ? '成员凭邀请码申请加入，由负责人 / 指导教师 / 院长审批' : '后端尚未实现该接口，暂时不可用' }}
                </span>
              </div>
              <div class="invite-body">
                <el-button
                  type="primary"
                  :loading="inviteLoading"
                  :disabled="!inviteSupported"
                  @click="createInvite"
                >
                  生成邀请码
                </el-button>
                <template v-if="invite">
                  <span class="invite-code">{{ invite.code }}</span>
                  <el-button link type="primary" @click="copyInvite">复制</el-button>
                  <span class="muted">
                    {{ invite.maxUses }} 次上限 · {{ dayjs(invite.expiresAt).format('MM-DD HH:mm') }} 过期
                  </span>
                </template>
              </div>
            </div>
          </el-tab-pane>

          <el-tab-pane name="requests" :disabled="!requestsSupported">
            <template #label>
              加入申请
              <span v-if="!requestsSupported" class="muted tab-todo">（后端未实现）</span>
              <el-badge v-if="pendingCount" :value="pendingCount" class="tab-badge" />
            </template>
            <el-table v-loading="loading" :data="requests" border stripe>
              <el-table-column prop="userName" label="申请人" width="130" />
              <el-table-column label="申请角色" width="130">
                <template #default="{ row }">
                  {{ row.role ? PROJECT_ROLE_META[row.role as ProjectRole].label : '—' }}
                </template>
              </el-table-column>
              <el-table-column label="状态" width="110">
                <template #default="{ row }">
                  <el-tag size="small" :type="joinStatusMeta(row.status as JoinRequest['status']).type">
                    {{ joinStatusMeta(row.status as JoinRequest['status']).label }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column label="申请时间" width="180">
                <template #default="{ row }">{{ dayjs(row.createdAt).format('YYYY-MM-DD HH:mm') }}</template>
              </el-table-column>
              <el-table-column label="操作" width="170" fixed="right">
                <template #default="{ row }">
                  <template v-if="row.status === 'pending'">
                    <el-button link type="primary" @click="review(row, true)">通过</el-button>
                    <el-button link type="danger" @click="review(row, false)">驳回</el-button>
                  </template>
                  <span v-else class="muted">已处理</span>
                </template>
              </el-table-column>
              <template #empty>
                <EmptyState compact title="没有加入申请" hint="成员凭邀请码申请后，会出现在这里等待审批。" />
              </template>
            </el-table>
          </el-tab-pane>
        </el-tabs>

        <div class="hint-block mt-16">
          <b>为什么没有"直接添加成员"</b>：契约（和 FR-02）要求走邀请码流程——
          负责人生成码，成员凭码申请，再由负责人/教师审批。这样每次加人都有审计留痕，
          也避免"谁把陌生人拉进了涉密项目"这种说不清的情况。
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.invite-card {
  margin-top: 16px;
  padding: 14px 16px;
  border: 1px dashed var(--kb-border);
  border-radius: 10px;
  background: var(--kb-surface-2);
}

.invite-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 10px;
  font-size: 13px;
}

.invite-body {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.invite-code {
  font-family: var(--kb-mono, ui-monospace, monospace);
  font-size: 15px;
  font-weight: 650;
  letter-spacing: 1px;
  color: var(--kb-primary);
  padding: 2px 10px;
  border-radius: 6px;
  background: rgba(194, 106, 63, 0.08);
}

.tab-badge {
  margin-left: 6px;
}
</style>
