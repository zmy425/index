<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import dayjs from 'dayjs'
import { projectApi } from '@/api/project'
import { memberApi } from '@/api/member'
import { can, isLimited } from '@/policy/can'
import { useAuthStore } from '@/stores/auth'
import type { Project, ProjectQuery } from '@/types/project'
import { PROJECT_STAGE_META, PROJECT_STATUS_META } from '@/types/project'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

/**
 * 初始筛选条件来自 URL（工作台的统计卡会带 status / mine 过来），
 * 这样刷新、分享链接都能还原同一个视图。
 */
function initialQuery(): ProjectQuery {
  const status = typeof route.query.status === 'string' ? route.query.status : ''
  const stage = typeof route.query.stage === 'string' ? route.query.stage : ''
  return {
    keyword: '',
    status: status as ProjectQuery['status'],
    stage: stage as ProjectQuery['stage'],
    mine: route.query.mine === '1' || route.query.mine === 'true',
    page: 1,
    size: 10,
  }
}

const query = reactive<ProjectQuery>(initialQuery())
const rows = ref<Project[]>([])
const total = ref(0)
const loading = ref(false)

async function load() {
  loading.value = true
  try {
    const result = await projectApi.list({ ...query })
    rows.value = result.list
    total.value = result.total
  } finally {
    loading.value = false
  }
}

onMounted(load)

function search() {
  query.page = 1
  void load()
}

function reset() {
  query.keyword = ''
  query.status = ''
  query.stage = ''
  query.mine = false
  query.page = 1
  if (Object.keys(route.query).length) void router.replace({ path: route.path })
  void load()
}

/** 取消"只看我负责的"筛选 */
function clearMine() {
  query.mine = false
  query.page = 1
  void load()
}

function goDetail(row: Project) {
  void router.push({ name: 'project-detail', params: { id: row.id } })
}

function canSubmit(row: Project): boolean {
  const isOwner = auth.user?.id === row.ownerId
  const editable = row.status === 'draft' || row.status === 'rejected'
  return isOwner && editable && can(auth.user, 'project:submit')
}

async function submitProject(row: Project) {
  try {
    await ElMessageBox.confirm(`确认提交「${row.name}」进入审批？提交后需院长处理。`, '提交审批', {
      type: 'warning',
      confirmButtonText: '提交',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  await projectApi.submit(row.id)
  ElMessage.success('已提交审批')
  await load()
}

const canCreate = can(auth.user, 'project:create')
const limitedCreate = isLimited(auth.user, 'project:create')

const joinVisible = ref(false)
const joinCode = ref('')
const joinSubmitting = ref(false)

async function submitJoin() {
  const code = joinCode.value.trim()
  if (!code) {
    ElMessage.warning('请输入邀请码')
    return
  }
  joinSubmitting.value = true
  try {
    await memberApi.join(code)
    ElMessage.success('已提交加入申请，等待项目负责人审批')
    joinVisible.value = false
    joinCode.value = ''
  } catch {
    // 邀请码无效/过期、已是成员等错误由请求层统一提示，弹窗保留便于重试
  } finally {
    joinSubmitting.value = false
  }
}

/** el-table 插槽的 row 是 any，把索引收进有类型的函数里，避免 noImplicitAny */
/**
 * 兜底：后端若返回了前端枚举里没有的状态（例如契约新增值），
 * 直接把原值显示出来并标灰，而不是让整列空白——排错时能直接看到是哪个值不认识。
 */
function statusMeta(status: Project['status']) {
  return (
    PROJECT_STATUS_META[status] ?? {
      label: String(status ?? '未知'),
      type: 'info' as const,
    }
  )
}

function stageMeta(stage: Project['stage']) {
  return (
    PROJECT_STAGE_META[stage] ?? {
      label: String(stage ?? '未知'),
    }
  )
}
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h2>项目管理</h2>
        <p class="sub">只显示你有权看到的项目 —— 院长看全院，其余人只看自己参与的项目</p>
      </div>
      <div>
        <el-button @click="joinVisible = true">加入项目</el-button>
        <el-tooltip v-if="limitedCreate" content="学生发起立项属于受限操作，需指导教师确认" placement="bottom">
          <el-button type="primary" @click="router.push({ name: 'project-new' })">新建立项（需教师确认）</el-button>
        </el-tooltip>
        <el-button v-else-if="canCreate" type="primary" @click="router.push({ name: 'project-new' })">
          新建立项
        </el-button>
      </div>
    </div>

    <div class="card">
      <div class="card-body">
        <div class="toolbar">
          <el-input
            v-model="query.keyword"
            placeholder="搜索项目名称 / 编号"
            clearable
            style="width: 240px"
            @keyup.enter="search"
            @clear="search"
          />
          <el-select v-model="query.status" placeholder="全部状态" clearable style="width: 140px" @change="search">
            <el-option v-for="(meta, key) in PROJECT_STATUS_META" :key="key" :label="meta.label" :value="key" />
          </el-select>
          <el-select v-model="query.stage" placeholder="全部阶段" clearable style="width: 140px" @change="search">
            <el-option v-for="(meta, key) in PROJECT_STAGE_META" :key="key" :label="meta.label" :value="key" />
          </el-select>
          <el-button type="primary" plain @click="search">查询</el-button>
          <el-button @click="reset">重置</el-button>
          <el-tag v-if="query.mine" closable type="warning" effect="light" @close="clearMine">
            只看我负责的
          </el-tag>
          <el-tag v-else-if="query.status" closable type="info" effect="light" @close="reset">
            状态：{{ PROJECT_STATUS_META[query.status as Project['status']].label }}
          </el-tag>
        </div>

        <el-table v-loading="loading" :data="rows" border stripe>
          <el-table-column prop="code" label="编号" width="128" />
          <el-table-column prop="name" label="项目名称" min-width="200">
            <template #default="{ row }">
              <el-link type="primary" :underline="false" @click="goDetail(row)">{{ row.name }}</el-link>
            </template>
          </el-table-column>
          <el-table-column prop="ownerName" label="负责人" width="100" />
          <el-table-column label="阶段" width="110">
            <template #default="{ row }">{{ stageMeta(row.stage).label }}</template>
          </el-table-column>
          <el-table-column label="状态" width="100">
            <template #default="{ row }">
              <el-tag :type="statusMeta(row.status).type" size="small">
                {{ statusMeta(row.status).label || row.status || '—' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="里程碑" width="90" align="center">
            <template #default="{ row }">{{ row.milestones.length }}</template>
          </el-table-column>
          <el-table-column label="创建时间" width="120">
            <template #default="{ row }">{{ dayjs(row.createdAt).format('YYYY-MM-DD') }}</template>
          </el-table-column>
          <el-table-column label="操作" width="170" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="goDetail(row)">查看</el-button>
              <el-button v-if="canSubmit(row)" link type="warning" @click="submitProject(row)">提交审批</el-button>
            </template>
          </el-table-column>
          <template #empty>
            <el-empty description="没有可见的项目" />
          </template>
        </el-table>

        <div class="mt-16" style="display: flex; justify-content: flex-end">
          <el-pagination
            v-model:current-page="query.page"
            v-model:page-size="query.size"
            :total="total"
            :page-sizes="[10, 20, 50]"
            layout="total, sizes, prev, pager, next"
            @current-change="load"
            @size-change="search"
          />
        </div>
      </div>
    </div>

    <el-dialog v-model="joinVisible" title="凭邀请码加入项目" width="420px" @closed="joinCode = ''">
      <p class="sub" style="margin-top: 0">
        输入项目负责人提供的邀请码，提交后将生成加入申请，待负责人审批通过才会成为成员。
      </p>
      <el-input
        v-model="joinCode"
        placeholder="请输入邀请码"
        maxlength="64"
        clearable
        @keyup.enter="submitJoin"
      />
      <template #footer>
        <el-button @click="joinVisible = false">取消</el-button>
        <el-button type="primary" :loading="joinSubmitting" @click="submitJoin">提交申请</el-button>
      </template>
    </el-dialog>
  </div>
</template>
