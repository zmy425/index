<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import EmptyState from '@/components/EmptyState.vue'
import dayjs from 'dayjs'
import { projectApi } from '@/api/project'
import {
  ANALYSIS_STATUS_META,
  ANALYSIS_TYPE_META,
  analysisApi,
  type AnalysisRun,
  type AnalysisType,
} from '@/api/analysis'
import type { Project } from '@/types/project'

const projects = ref<Project[]>([])
const projectId = ref('')
const typeFilter = ref<AnalysisType | ''>('')
const runs = ref<AnalysisRun[]>([])
const loading = ref(false)
const creating = ref(false)

const detailVisible = ref(false)
const active = ref<AnalysisRun | null>(null)
const showRaw = ref(false)

let pollTimer: number | null = null

const hasPending = computed(() =>
  runs.value.some((run) => run.status === 'queued' || run.status === 'running'),
)

/** 结果可能是任意结构（契约里是自由 object）；这里按常见字段渲染，缺了就退回原始 JSON */
const resultView = computed(() => {
  const raw = active.value?.result
  if (!raw) return null
  const metrics = Array.isArray(raw.metrics) ? (raw.metrics as { label?: string; value?: string }[]) : []
  const risks = Array.isArray(raw.risks) ? (raw.risks as string[]) : []
  return {
    summary: typeof raw.summary === 'string' ? raw.summary : '',
    metrics: metrics.filter((item) => item && (item.label || item.value)),
    risks: risks.filter((item) => typeof item === 'string'),
  }
})

/** 从一个指标里抽出百分数（"67%" → 67），用于环形图与指标条 */
function pctOf(value: unknown): number | null {
  const text = String(value ?? '')
  const matched = /(\d+(?:\.\d+)?)\s*%/.exec(text)
  if (!matched) return null
  return Math.max(0, Math.min(100, Number(matched[1])))
}

/** 环形图数据：取第一个带百分号的指标；没有就退回"已完成/总数"比例 */
const ring = computed(() => {
  const metrics = resultView.value?.metrics ?? []
  const withPct = metrics.map((item) => pctOf(item.value)).find((value) => value !== null)
  const percent = withPct ?? (active.value?.status === 'done' ? 100 : 0)
  const radius = 42
  const circumference = 2 * Math.PI * radius
  return {
    percent,
    radius,
    circumference,
    dash: (circumference * percent) / 100,
    label: metrics.find((item) => pctOf(item.value) !== null)?.label ?? '完成度',
  }
})

async function loadProjects() {
  const result = await projectApi.list({ page: 1, size: 50 })
  projects.value = result.list
  if (!projectId.value) projectId.value = result.list[0]?.id ?? ''
}

async function load() {
  if (!projectId.value) {
    runs.value = []
    return
  }
  loading.value = true
  try {
    runs.value = await analysisApi.list(projectId.value, typeFilter.value || undefined)
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '加载分析记录失败')
    runs.value = []
  } finally {
    loading.value = false
    ensurePolling()
  }
}

/** 有排队/分析中的任务就轮询，直到全部结束 */
function ensurePolling() {
  if (hasPending.value && pollTimer === null) {
    pollTimer = window.setInterval(() => void load(), 2000)
  } else if (!hasPending.value && pollTimer !== null) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
}

async function createRun() {
  if (!projectId.value) {
    ElMessage.warning('请先选择项目')
    return
  }
  creating.value = true
  try {
    const run = await analysisApi.create(projectId.value, (typeFilter.value || 'progress') as AnalysisType)
    ElMessage.success('已提交分析任务，完成后自动刷新')
    runs.value = [run, ...runs.value]
    ensurePolling()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '发起分析失败')
  } finally {
    creating.value = false
  }
}

function openDetail(run: AnalysisRun) {
  active.value = run
  showRaw.value = false
  detailVisible.value = true
}

function statusMeta(status: AnalysisRun['status']) {
  return ANALYSIS_STATUS_META[status]
}

function typeMeta(type: AnalysisType) {
  return ANALYSIS_TYPE_META[type]
}

watch(projectId, () => void load())
watch(typeFilter, () => void load())

onMounted(async () => {
  await loadProjects()
  await load()
  // 演示/截图用：/analysis?open=1 直接打开第一条已完成的分析
  if (new URLSearchParams(window.location.search).get('open') === '1') {
    const done = runs.value.find((run) => run.status === 'done')
    if (done) openDetail(done)
  }
})

onUnmounted(() => {
  if (pollTimer !== null) window.clearInterval(pollTimer)
})
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h2>分析报告</h2>
        <p class="sub">
          对单个项目发起进度 / 质量 / 协作分析；结果按发起人权限裁剪，学生只能看本项目、且不含全院对比。
        </p>
      </div>
    </div>

    <div class="card">
      <div class="card-body">
        <div class="toolbar">
          <el-select v-model="projectId" placeholder="选择项目" style="width: 240px" filterable>
            <el-option v-for="p in projects" :key="p.id" :label="p.name" :value="p.id" />
          </el-select>
          <el-select v-model="typeFilter" placeholder="全部类型" clearable style="width: 160px">
            <el-option
              v-for="(meta, key) in ANALYSIS_TYPE_META"
              :key="key"
              :label="meta.label"
              :value="key"
            />
          </el-select>
          <el-button type="primary" :loading="creating" @click="createRun">发起分析</el-button>
          <el-button :loading="loading" @click="load">刷新</el-button>
          <span v-if="hasPending" class="muted">分析中… 每 2 秒自动刷新</span>
        </div>

        <el-table v-loading="loading" :data="runs" border stripe>
          <el-table-column label="类型" width="120">
            <template #default="{ row }">{{ typeMeta(row.type as AnalysisType).label }}</template>
          </el-table-column>
          <el-table-column label="状态" width="110">
            <template #default="{ row }">
              <el-tag size="small" :type="statusMeta(row.status as AnalysisRun['status']).type">
                {{ statusMeta(row.status as AnalysisRun['status']).label }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="requesterName" label="发起人" width="110" />
          <el-table-column label="创建时间" width="180">
            <template #default="{ row }">{{ dayjs(row.createdAt).format('YYYY-MM-DD HH:mm:ss') }}</template>
          </el-table-column>
          <el-table-column label="完成时间" width="180">
            <template #default="{ row }">
              {{ row.finishedAt ? dayjs(row.finishedAt).format('YYYY-MM-DD HH:mm:ss') : '—' }}
            </template>
          </el-table-column>
          <el-table-column label="操作" width="110" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" :disabled="row.status !== 'done'" @click="openDetail(row)">
                查看
              </el-button>
            </template>
          </el-table-column>
          <template #empty>
            <EmptyState
              title="还没有分析记录"
              hint="选一个项目，点「发起分析」跑一次进度 / 质量 / 协作分析，结果会按你的权限裁剪后给出。"
              action-text="发起分析"
              @action="createRun"
            />
          </template>
        </el-table>

        <div class="hint-block mt-16">
          <b>说明</b>：分析结果是"给定材料 + 权限"推导出来的，不是给模型裸问。
          学生看到的版本会去掉全院对比与跨项目数据（契约里的 <code>result</code> 已按发起人权限裁剪）。
        </div>
      </div>
    </div>

    <el-drawer v-model="detailVisible" size="560px" :title="active ? `${typeMeta(active.type).label}结果` : '分析结果'">
      <template v-if="active">
        <div class="meta-row">
          <el-tag size="small" :type="statusMeta(active.status).type">
            {{ statusMeta(active.status).label }}
          </el-tag>
          <span class="muted">发起人 {{ active.requesterName || '—' }}</span>
          <span class="muted">{{ dayjs(active.createdAt).format('MM-DD HH:mm') }}</span>
        </div>

        <template v-if="resultView">
          <!-- 环形图 + 指标条：让"进度/质量/协作"从文字变成可读的图形 -->
          <div class="viz">
            <svg class="donut" viewBox="0 0 100 100" aria-hidden="true">
              <circle cx="50" cy="50" :r="ring.radius" fill="none" stroke="rgba(194,106,63,0.13)" stroke-width="9" />
              <circle
                cx="50"
                cy="50"
                :r="ring.radius"
                fill="none"
                stroke="url(#ringGrad)"
                stroke-width="9"
                stroke-linecap="round"
                :stroke-dasharray="`${ring.dash} ${ring.circumference}`"
                transform="rotate(-90 50 50)"
              />
              <defs>
                <linearGradient id="ringGrad" x1="0" y1="0" x2="1" y2="1">
                  <stop offset="0%" stop-color="#d98a5f" />
                  <stop offset="100%" stop-color="#a8542f" />
                </linearGradient>
              </defs>
              <text x="50" y="48" text-anchor="middle" class="donut-num">{{ ring.percent }}%</text>
              <text x="50" y="63" text-anchor="middle" class="donut-label">{{ ring.label }}</text>
            </svg>

            <div class="viz-metrics">
              <div v-for="(item, i) in resultView.metrics" :key="i" class="viz-metric">
                <div class="viz-head">
                  <span class="viz-label">{{ item.label }}</span>
                  <span class="viz-value">{{ item.value }}</span>
                </div>
                <div v-if="pctOf(item.value) !== null" class="kb-progress viz-bar">
                  <i :style="{ width: `${pctOf(item.value)}%` }" />
                </div>
              </div>
            </div>
          </div>

          <div v-if="resultView.summary" class="summary">{{ resultView.summary }}</div>

          <div v-if="resultView.risks.length" class="risk-block">
            <strong>风险与建议</strong>
            <ul class="risk-list">
              <li v-for="(risk, i) in resultView.risks" :key="i">
                <span class="risk-dot">!</span>
                <span>{{ risk }}</span>
              </li>
            </ul>
          </div>

          <el-button link type="info" class="mt-12" @click="showRaw = !showRaw">
            {{ showRaw ? '收起原始 JSON' : '查看原始 JSON' }}
          </el-button>
          <pre v-if="showRaw" class="raw">{{ JSON.stringify(active.result, null, 2) }}</pre>
        </template>
        <EmptyState
          v-else
          compact
          title="这条分析还没有结果"
          hint="状态可能是排队中、分析中或失败；完成后点「查看」即可看到指标与风险建议。"
        />
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
.meta-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 14px;
}

.summary {
  padding: 12px 14px;
  border-radius: 10px;
  background: var(--kb-surface-2);
  border: 1px solid var(--kb-border);
  font-size: 13px;
  line-height: 1.85;
}

.metric-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
  gap: 10px;
  margin-top: 14px;
}

/* 可视化区：左环形，右指标条 */
.viz {
  display: flex;
  align-items: center;
  gap: 18px;
  margin-top: 6px;
  padding: 6px 0 4px;
}

.donut {
  width: 116px;
  height: 116px;
  flex: none;
}

.donut-num {
  font-size: 19px;
  font-weight: 700;
  fill: var(--kb-primary-strong);
  font-variant-numeric: tabular-nums;
}

.donut-label {
  font-size: 8.5px;
  fill: var(--kb-muted);
}

.viz-metrics {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}

.viz-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 5px;
}

.viz-label {
  font-size: 12px;
  color: var(--kb-muted);
}

.viz-value {
  font-size: 13.5px;
  font-weight: 650;
  color: var(--kb-text);
  font-variant-numeric: tabular-nums;
}

.viz-bar {
  height: 5px;
}

.risk-list {
  list-style: none;
  margin: 8px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.risk-list li {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  padding: 9px 11px;
  border-radius: 9px;
  background: rgba(183, 121, 31, 0.07);
  border: 1px solid rgba(183, 121, 31, 0.18);
  line-height: 1.7;
}

.risk-dot {
  flex: none;
  width: 16px;
  height: 16px;
  margin-top: 1px;
  display: grid;
  place-items: center;
  border-radius: 50%;
  background: rgba(183, 121, 31, 0.18);
  color: var(--kb-warn);
  font-size: 11px;
  font-weight: 700;
}

.metric {
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid var(--kb-border);
  background: var(--kb-surface);
}

.metric-label {
  font-size: 12px;
  color: var(--kb-muted);
  margin-bottom: 4px;
}

.metric-value {
  font-size: 18px;
  font-weight: 650;
  color: var(--kb-text);
}

.risk-block {
  margin-top: 18px;
  font-size: 13px;
  line-height: 1.85;
}

.risk-block ul {
  margin: 8px 0 0;
  padding-left: 18px;
  color: var(--kb-text-2);
}

.raw {
  margin-top: 10px;
  padding: 12px;
  border-radius: 8px;
  background: var(--kb-surface-2);
  border: 1px solid var(--kb-border);
  font-size: 11.5px;
  line-height: 1.6;
  max-height: 260px;
  overflow: auto;
  color: var(--kb-text-2);
}
</style>
