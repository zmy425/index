<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import EmptyState from '@/components/EmptyState.vue'
import { ErrorCode, isApiError } from '@/types/common'
import dayjs from 'dayjs'
import {
  AUDIT_RESULT_META,
  actionLabel,
  auditApi,
  type AuditLog,
  type AuditQuery,
} from '@/api/audit'

const logs = ref<AuditLog[]>([])
const total = ref(0)
const page = ref(1)
const size = ref(20)
const loading = ref(false)

const action = ref('')
const targetType = ref('')
const range = ref<[string, string] | null>(null)

const ACTIONS = [
  'auth.login',
  'project.create',
  'project.update',
  'project.submit',
  'project.approval',
  'project.close.apply',
  'project.close.approval',
  'project.member.update',
  'project.member.remove',
  'project.invite.create',
  'project.join.review',
  'material.upload',
  'material.classification.update',
  'material.download',
  'analysis.create',
  'chat.ask',
]

const TARGET_TYPES = ['project', 'material', 'analysis', 'chat', 'user']

function buildQuery(): AuditQuery {
  return {
    page: page.value,
    size: size.value,
    action: action.value || undefined,
    targetType: targetType.value || undefined,
    from: range.value?.[0] ? `${range.value[0]}T00:00:00+08:00` : undefined,
    to: range.value?.[1] ? `${range.value[1]}T23:59:59+08:00` : undefined,
  }
}

/** 后端是否实现了 /audit-logs（契约里有，代码里可能没有） */
const supported = ref(true)

async function load() {
  loading.value = true
  try {
    const result = await auditApi.list(buildQuery())
    logs.value = result.list
    total.value = result.total
    supported.value = true
  } catch (error) {
    logs.value = []
    total.value = 0
    // 40400 = 后端还没实现这个接口：给一句人话，不要弹错误提示吓人
    if (isApiError(error) && error.code === ErrorCode.NOT_FOUND) {
      supported.value = false
    } else {
      ElMessage.error(error instanceof Error ? error.message : '加载审计日志失败')
    }
  } finally {
    loading.value = false
  }
}

function search() {
  page.value = 1
  void load()
}

function reset() {
  action.value = ''
  targetType.value = ''
  range.value = null
  page.value = 1
  void load()
}

function onPageChange(next: number) {
  page.value = next
  void load()
}

function onSizeChange(next: number) {
  size.value = next
  page.value = 1
  void load()
}

function targetText(log: AuditLog) {
  if (log.scope) return log.scope
  if (log.targetType) return `${log.targetType}${log.targetId ? `#${log.targetId}` : ''}`
  return '—'
}

onMounted(() => void load())
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h2>审计日志</h2>
        <p class="sub">
          仅院长可见 · 保留 180 天 · 记录"谁在什么时候对什么做了什么、结果如何"，含越权被拒的记录。
        </p>
      </div>
    </div>

    <div class="card">
      <div class="card-body">
        <el-alert
          v-if="!supported"
          type="warning"
          :closable="false"
          show-icon
          class="mb-12"
          title="后端还没实现审计接口"
          description="契约（openapi.yaml 第 1406 行）声明了 GET /audit-logs，但 backend-2.0 里没有这个路由，请求返回 40400。当前仍可追溯的内容：对话会话与消息已落库（问答页可按会话恢复历史）、每个响应带 request_id 可与后端日志对应、引用带 material_id / chunk_no / page_no / positions。接口补齐后本页自动恢复，前端无需改动。"
        />
        <div class="toolbar">
          <el-select v-model="action" placeholder="全部动作" clearable filterable style="width: 220px">
            <el-option v-for="item in ACTIONS" :key="item" :label="actionLabel(item)" :value="item" />
          </el-select>
          <el-select v-model="targetType" placeholder="全部对象" clearable style="width: 140px">
            <el-option v-for="item in TARGET_TYPES" :key="item" :label="item" :value="item" />
          </el-select>
          <el-date-picker
            v-model="range"
            type="daterange"
            value-format="YYYY-MM-DD"
            start-placeholder="开始日期"
            end-placeholder="结束日期"
            style="width: 240px"
          />
          <el-button type="primary" @click="search">查询</el-button>
          <el-button @click="reset">重置</el-button>
          <span class="muted">共 {{ total }} 条</span>
        </div>

        <el-table v-loading="loading" :data="logs" border stripe>
          <el-table-column label="时间" width="170">
            <template #default="{ row }">{{ dayjs(row.createdAt).format('MM-DD HH:mm:ss') }}</template>
          </el-table-column>
          <el-table-column prop="actorName" label="操作人" width="110" />
          <el-table-column label="动作" min-width="180">
            <template #default="{ row }">
              <span>{{ actionLabel(row.action) }}</span>
              <span class="muted action-raw">{{ row.action }}</span>
            </template>
          </el-table-column>
          <el-table-column label="对象" width="150">
            <template #default="{ row }">{{ targetText(row) }}</template>
          </el-table-column>
          <el-table-column label="结果" width="90">
            <template #default="{ row }">
              <el-tag size="small" :type="AUDIT_RESULT_META[row.result as AuditLog['result']].type">
                {{ AUDIT_RESULT_META[row.result as AuditLog['result']].label }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="ip" label="来源 IP" width="130" />
          <el-table-column label="请求 ID" min-width="150">
            <template #default="{ row }">
              <span class="mono muted">{{ row.requestId || '—' }}</span>
            </template>
          </el-table-column>
          <template #empty>
            <EmptyState
              v-if="supported"
              title="没有符合条件的审计记录"
              hint="换个时间范围或动作再试；也可以清掉筛选看全部记录。"
              action-text="重置筛选"
              @action="reset"
            />
            <EmptyState
              v-else
              title="审计接口还没实现"
              hint="契约里声明了 GET /audit-logs，但后端代码里没有这个路由（返回 40400）。这是 W5 的交付项，已列进缺陷清单；接口补齐后这一页会自动显示记录。"
            />
          </template>
        </el-table>

        <div class="pager">
          <el-pagination
            :current-page="page"
            :page-size="size"
            :total="total"
            :page-sizes="[10, 20, 50]"
            layout="total, sizes, prev, pager, next"
            background
            @current-change="onPageChange"
            @size-change="onSizeChange"
          />
        </div>

        <div class="hint-block mt-16">
          <b>为什么会有"被拒"记录</b>：越权尝试（例如学生想把材料改成公开）不会静默失败，
          而是留一条 <code>result = denied</code> 的审计。W4 的"撤权 5 分钟内生效"验收会用到它。
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.action-raw {
  margin-left: 8px;
  font-size: 11.5px;
  font-family: var(--kb-mono, ui-monospace, monospace);
}

.mono {
  font-family: var(--kb-mono, ui-monospace, monospace);
  font-size: 12px;
}

.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 14px;
}
</style>
