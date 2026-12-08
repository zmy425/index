<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import dayjs from 'dayjs'
import { projectApi } from '@/api/project'
import { can, type ActionKey } from '@/policy/can'
import { useAuthStore } from '@/stores/auth'
import type { Project } from '@/types/project'
import { PROJECT_STATUS_META } from '@/types/project'

const router = useRouter()
const auth = useAuthStore()

const loading = ref(false)
const projects = ref<Project[]>([])
const summary = ref({ total: 0, pending: 0, approved: 0, mine: 0, rejected: 0, draft: 0 })

const greeting = computed(() => {
  const hour = new Date().getHours()
  if (hour < 6) return '夜深了'
  if (hour < 12) return '上午好'
  if (hour < 18) return '下午好'
  return '晚上好'
})

const today = computed(() => dayjs().format('YYYY 年 M 月 D 日'))
const canCreate = computed(() => can(auth.user, 'project:create'))
const canApprove = computed(() => can(auth.user, 'project:approve'))

/** 阶段基准进度 */
const STAGE_PROGRESS: Record<string, number> = {
  initiation: 15,
  materials: 45,
  analysis: 72,
  closing: 88,
  archived: 100,
}

/** 同阶段内再按审批状态微调，避免四条都卡在同一个数字上 */
const STATUS_OFFSET: Record<string, number> = {
  draft: -7,
  pending: 0,
  rejected: -4,
  approved: 10,
}

const STAGE_LABEL: Record<string, string> = {
  initiation: '立项启动',
  materials: '材料汇总',
  analysis: '分析阶段',
  closing: '结项',
  archived: '已归档',
}

interface MetricCard {
  key: string
  label: string
  value: number
  icon: string
  tone: 'primary' | 'warn' | 'ok' | 'plain'
  to: { path: string; query?: Record<string, string> }
}

const metrics = computed<MetricCard[]>(() => {
  const cards: MetricCard[] = [
    { key: 'total', label: '可见项目', value: summary.value.total, icon: 'Folder', tone: 'primary', to: { path: '/projects' } },
    {
      key: 'pending',
      label: '待审批',
      value: summary.value.pending,
      icon: 'Stamp',
      tone: 'warn',
      to: canApprove.value ? { path: '/approvals' } : { path: '/projects', query: { status: 'pending' } },
    },
    { key: 'approved', label: '已立项', value: summary.value.approved, icon: 'CircleCheck', tone: 'ok', to: { path: '/projects', query: { status: 'approved' } } },
    { key: 'mine', label: '我负责的', value: summary.value.mine, icon: 'UserFilled', tone: 'plain', to: { path: '/projects', query: { mine: '1' } } },
  ]
  return cards
})

/** 占比条：让四个数字之间产生关系，而不是四个孤立的大字 */
function share(value: number) {
  const total = Math.max(summary.value.total, 1)
  return Math.min(100, Math.round((value / total) * 100))
}

const recent = computed(() => projects.value.slice(0, 5))

const todos = computed(() =>
  [
    {
      key: 'pending',
      label: '待我审批的立项',
      count: summary.value.pending,
      hint: '有申请提交后等待审批',
      path: '/approvals',
      show: canApprove.value,
    },
    {
      key: 'rejected',
      label: '被驳回待修改',
      count: summary.value.rejected,
      hint: '需要补材料或改目标后重新提交',
      path: '/projects',
      query: { status: 'rejected' },
      show: true,
    },
    {
      key: 'draft',
      label: '草稿未提交',
      count: summary.value.draft,
      hint: '完成后可提交审批',
      path: '/projects',
      query: { status: 'draft' },
      show: true,
    },
  ].filter((item) => item.show && item.count > 0),
)

interface QuickEntry {
  key: string
  title: string
  desc: string
  icon: string
  path: string
  action: ActionKey
}

const quickEntries = computed<QuickEntry[]>(() =>
  [
    { key: 'new', title: '新建立项', desc: '填写背景与里程碑', icon: 'Plus', path: '/projects/new', action: 'project:create' as ActionKey },
    { key: 'materials', title: '上传材料', desc: '类型决定默认密级', icon: 'Upload', path: '/materials', action: 'material:view' as ActionKey },
    { key: 'qa', title: '去提问', desc: '答案带原文出处', icon: 'ChatDotRound', path: '/qa', action: 'qa:use' as ActionKey },
    { key: 'analysis', title: '发起分析', desc: '进度 / 质量 / 协作', icon: 'TrendCharts', path: '/analysis', action: 'analysis:run' as ActionKey },
  ].filter((entry) => can(auth.user, entry.action)),
)

function statusMeta(status: Project['status']) {
  return PROJECT_STATUS_META[status]
}

function progressOf(project: Project) {
  const base = STAGE_PROGRESS[project.stage] ?? 10
  const offset = STATUS_OFFSET[project.status] ?? 0
  return Math.max(4, Math.min(100, base + offset))
}

function stageLabel(project: Project) {
  return STAGE_LABEL[project.stage] ?? project.stage
}

function goProject(project: Project) {
  void router.push({ name: 'project-detail', params: { id: project.id } })
}

function goTodo(todo: { path: string; query?: Record<string, string> }) {
  void router.push({ path: todo.path, query: todo.query })
}

onMounted(async () => {
  loading.value = true
  try {
    const result = await projectApi.list({ page: 1, size: 100 })
    projects.value = result.list
    const me = auth.user?.id
    summary.value = {
      total: result.total,
      pending: result.list.filter((p) => p.status === 'pending').length,
      approved: result.list.filter((p) => p.status === 'approved').length,
      mine: result.list.filter((p) => p.ownerId === me).length,
      rejected: result.list.filter((p) => p.status === 'rejected').length,
      draft: result.list.filter((p) => p.status === 'draft').length,
    }
  } catch {
    projects.value = []
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <div class="dash" v-loading="loading">
    <!-- 欢迎区：一句话说清"我是谁、现在有什么、能做什么" -->
    <section class="hero">
      <div class="hero-main">
        <p class="hero-date">{{ today }} · {{ auth.user?.roles?.[0] === 'principal' ? '院长' : auth.user?.roles?.[0] === 'teacher' ? '教师' : '学生' }}</p>
        <h1>{{ greeting }}，{{ auth.displayName }}</h1>
        <p class="hero-sub">
          当前可见 <b>{{ summary.total }}</b> 个项目 —— 可见范围由「项目隔离 × 角色 × 密级」三层叠加决定，
          不是所有数据都对你开放。
        </p>
        <div class="hero-actions">
          <el-button v-if="canCreate" type="primary" size="large" @click="router.push('/projects/new')">
            新建立项
          </el-button>
          <el-button v-if="canApprove" size="large" @click="router.push('/approvals')">
            去审批（{{ summary.pending }}）
          </el-button>
          <el-button v-else size="large" @click="router.push('/qa')">去提问</el-button>
        </div>
      </div>
      <div class="hero-art" aria-hidden="true">
        <div class="ring ring-1" />
        <div class="ring ring-2" />
        <div class="ring ring-3" />
        <div class="hero-badge">
          <span class="badge-num">{{ summary.approved }}</span>
          <span class="badge-label">已立项</span>
        </div>
      </div>
    </section>

    <!-- 指标：数字 + 占比条，四个数字之间有关系 -->
    <section class="metrics">
      <button
        v-for="card in metrics"
        :key="card.key"
        class="metric"
        :class="`tone-${card.tone}`"
        @click="router.push(card.to)"
      >
        <div class="metric-head">
          <span class="metric-label">{{ card.label }}</span>
          <el-icon class="metric-icon"><component :is="card.icon" /></el-icon>
        </div>
        <div class="metric-value">{{ card.value }}</div>
        <div class="kb-progress metric-bar">
          <i :style="{ width: `${share(card.value)}%` }" />
        </div>
        <div class="metric-foot">占可见项目 {{ share(card.value) }}%</div>
      </button>
    </section>

    <div class="grid">
      <!-- 项目进度：把"阶段"变成可视化的进度条 -->
      <div class="card">
        <div class="card-body">
          <div class="kb-panel-title">
            <strong>项目进度</strong>
            <el-link type="primary" :underline="false" @click="router.push('/projects')">查看全部 →</el-link>
          </div>

          <div v-if="recent.length" class="progress-list">
            <button v-for="item in recent" :key="item.id" class="progress-row" @click="goProject(item)">
              <div class="row-left">
                <span class="row-name">{{ item.name }}</span>
                <span class="row-meta">
                  {{ item.ownerName }} · {{ stageLabel(item) }}
                </span>
              </div>
              <div class="row-right">
                <el-tag size="small" :type="statusMeta(item.status).type">
                  {{ statusMeta(item.status).label }}
                </el-tag>
                <div class="kb-progress row-bar">
                  <i :style="{ width: `${progressOf(item)}%` }" />
                </div>
                <span class="row-pct">{{ progressOf(item) }}%</span>
              </div>
            </button>
          </div>
          <el-empty v-else description="还没有可见的项目" :image-size="90" />
        </div>
      </div>

      <div class="side">
        <!-- 待办：只显示真的有事可做的那几条 -->
        <div class="card">
          <div class="card-body">
            <div class="kb-panel-title">
              <strong>待办</strong>
              <span class="muted">{{ todos.length }} 项</span>
            </div>
            <div v-if="todos.length" class="todo-list">
              <button
                v-for="todo in todos"
                :key="todo.key"
                class="todo"
                @click="goTodo(todo)"
              >
                <span class="todo-count">{{ todo.count }}</span>
                <span class="todo-text">
                  <b>{{ todo.label }}</b>
                  <small>{{ todo.hint }}</small>
                </span>
                <span class="todo-arrow">→</span>
              </button>
            </div>
            <div v-else class="todo-empty">
              <span class="todo-ok">✓</span>
              <div>
                <b>没有待办</b>
                <small class="muted">当前的申请与草稿都处理完了</small>
              </div>
            </div>
          </div>
        </div>

        <!-- 快捷入口 -->
        <div class="card">
          <div class="card-body">
            <div class="kb-panel-title">
              <strong>快捷入口</strong>
              <span class="muted">按你的权限渲染</span>
            </div>
            <div class="quick-grid">
              <button v-for="entry in quickEntries" :key="entry.key" class="quick" @click="router.push(entry.path)">
                <el-icon><component :is="entry.icon" /></el-icon>
                <span>{{ entry.title }}</span>
                <small>{{ entry.desc }}</small>
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.dash {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* ---------------------------------------------------------------- 欢迎区 */
.hero {
  position: relative;
  display: flex;
  justify-content: space-between;
  gap: 24px;
  padding: 26px 28px;
  border-radius: var(--kb-radius);
  border: 1px solid var(--kb-line);
  background:
    radial-gradient(120% 140% at 100% 0%, rgba(194, 106, 63, 0.14) 0%, rgba(194, 106, 63, 0) 55%),
    linear-gradient(135deg, #fffdfa 0%, #fdf4e9 100%);
  box-shadow: var(--kb-shadow-sm);
  overflow: hidden;
}

.hero-main {
  position: relative;
  z-index: 1;
  max-width: 620px;
}

.hero-date {
  margin: 0 0 8px;
  font-size: 12.5px;
  letter-spacing: 0.06em;
  color: var(--kb-primary-strong);
  font-weight: 600;
}

.hero h1 {
  margin: 0;
  font-size: 26px;
  font-weight: 700;
  letter-spacing: 0.2px;
  color: var(--kb-text);
}

.hero-sub {
  margin: 10px 0 18px;
  font-size: 13px;
  line-height: 1.85;
  color: var(--kb-text-2);
  max-width: 560px;
}

.hero-sub b {
  color: var(--kb-primary-strong);
  font-size: 15px;
}

.hero-actions {
  display: flex;
  gap: 10px;
}

.hero-art {
  position: relative;
  width: 200px;
  flex: none;
}

.ring {
  position: absolute;
  border-radius: 50%;
  border: 1px solid rgba(194, 106, 63, 0.22);
}

.ring-1 {
  width: 190px;
  height: 190px;
  top: -20px;
  right: -30px;
}

.ring-2 {
  width: 140px;
  height: 140px;
  top: 5px;
  right: -5px;
  border-color: rgba(194, 106, 63, 0.16);
}

.ring-3 {
  width: 92px;
  height: 92px;
  top: 29px;
  right: 19px;
  border-color: rgba(194, 106, 63, 0.1);
  background: rgba(194, 106, 63, 0.05);
}

.hero-badge {
  position: absolute;
  top: 52px;
  right: 42px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
}

.badge-num {
  font-size: 30px;
  font-weight: 700;
  line-height: 1;
  color: var(--kb-primary-strong);
  font-variant-numeric: tabular-nums;
}

.badge-label {
  font-size: 11.5px;
  color: var(--kb-muted);
  letter-spacing: 0.04em;
}

/* ---------------------------------------------------------------- 指标 */
.metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
}

.metric {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 18px 20px;
  text-align: left;
  cursor: pointer;
  border-radius: var(--kb-radius);
  border: 1px solid var(--kb-line);
  background: var(--kb-surface);
  box-shadow: var(--kb-shadow-sm);
  transition: transform 0.16s ease, box-shadow 0.16s ease;
  font-family: inherit;
}

.metric:hover {
  transform: translateY(-2px);
  box-shadow: var(--kb-shadow-md);
}

.metric-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.metric-label {
  font-size: 12.5px;
  color: var(--kb-muted);
  letter-spacing: 0.02em;
}

.metric-icon {
  color: var(--kb-primary);
  opacity: 0.75;
}

.metric-value {
  font-size: 30px;
  font-weight: 700;
  line-height: 1.1;
  color: var(--kb-text);
}

.metric-bar {
  margin-top: 2px;
}

.metric-foot {
  font-size: 11.5px;
  color: var(--kb-muted);
}

.tone-warn .metric-value {
  color: var(--kb-warn);
}

.tone-ok .metric-value {
  color: var(--kb-accent);
}

.tone-plain .metric-icon {
  color: var(--kb-muted);
}

/* ---------------------------------------------------------------- 主体两栏 */
.grid {
  display: grid;
  grid-template-columns: minmax(0, 1.65fr) minmax(280px, 1fr);
  gap: 16px;
  align-items: start;
}

.side {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* ---------------------------------------------------------------- 进度列表 */
.progress-list {
  display: flex;
  flex-direction: column;
}

.progress-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
  padding: 13px 6px;
  border: none;
  border-bottom: 1px dashed rgba(231, 219, 201, 0.9);
  background: transparent;
  cursor: pointer;
  text-align: left;
  font-family: inherit;
  border-radius: 8px;
  transition: background 0.15s ease;
}

.progress-row:last-child {
  border-bottom: none;
}

.progress-row:hover {
  background: rgba(194, 106, 63, 0.045);
}

.row-left {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.row-name {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--kb-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.row-meta {
  font-size: 11.5px;
  color: var(--kb-muted);
}

.row-right {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: none;
  width: 46%;
}

.row-bar {
  flex: 1;
}

.row-pct {
  width: 38px;
  text-align: right;
  font-size: 12px;
  color: var(--kb-text-2);
  font-variant-numeric: tabular-nums;
}

/* ---------------------------------------------------------------- 待办 */
.todo-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.todo {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 11px 12px;
  border-radius: var(--kb-radius-sm);
  border: 1px solid var(--kb-line);
  background: var(--kb-surface-2);
  cursor: pointer;
  text-align: left;
  font-family: inherit;
  transition: border-color 0.15s ease, transform 0.15s ease;
}

.todo:hover {
  border-color: var(--kb-primary);
  transform: translateX(2px);
}

.todo-count {
  flex: none;
  width: 28px;
  height: 28px;
  display: grid;
  place-items: center;
  border-radius: 50%;
  background: rgba(194, 106, 63, 0.14);
  color: var(--kb-primary-strong);
  font-weight: 700;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}

.todo-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.todo-text b {
  font-size: 13px;
  color: var(--kb-text);
}

.todo-text small {
  font-size: 11.5px;
  color: var(--kb-muted);
}

.todo-arrow {
  margin-left: auto;
  color: var(--kb-muted);
}

.todo-empty {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 4px;
}

.todo-ok {
  width: 28px;
  height: 28px;
  display: grid;
  place-items: center;
  border-radius: 50%;
  background: rgba(108, 143, 90, 0.15);
  color: var(--kb-accent);
  font-weight: 700;
}

.todo-empty b {
  display: block;
  font-size: 13px;
}

.todo-empty small {
  font-size: 11.5px;
}

/* ---------------------------------------------------------------- 快捷入口 */
.quick-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.quick {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 5px;
  padding: 13px 14px;
  border-radius: var(--kb-radius-sm);
  border: 1px solid var(--kb-line);
  background: var(--kb-surface);
  cursor: pointer;
  font-family: inherit;
  text-align: left;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.quick:hover {
  border-color: var(--kb-primary);
  box-shadow: var(--kb-shadow-xs);
}

.quick span {
  font-size: 13px;
  font-weight: 600;
  color: var(--kb-text);
}

.quick small {
  font-size: 11px;
  color: var(--kb-muted);
}

.quick .el-icon {
  color: var(--kb-primary);
}

@media (max-width: 1180px) {
  .grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .hero-art {
    display: none;
  }
}
</style>
