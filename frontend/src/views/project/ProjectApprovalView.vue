<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import dayjs from 'dayjs'
import { projectApi } from '@/api/project'
import type { Project } from '@/types/project'

const router = useRouter()

const rows = ref<Project[]>([])
const loading = ref(false)
const dialogVisible = ref(false)
const current = ref<Project | null>(null)
const submitting = ref(false)

const form = reactive<{ decision: 'approve' | 'reject'; comment: string }>({
  decision: 'approve',
  comment: '',
})

async function load() {
  loading.value = true
  try {
    rows.value = await projectApi.pending()
  } finally {
    loading.value = false
  }
}

onMounted(load)

function openDialog(row: Project, decision: 'approve' | 'reject' = 'approve') {
  current.value = row
  form.decision = decision
  form.comment = ''
  dialogVisible.value = true
}

async function confirm() {
  if (!current.value) return
  if (form.decision === 'reject' && !form.comment.trim()) {
    ElMessage.warning('驳回必须填写意见，便于负责人修改')
    return
  }
  submitting.value = true
  try {
    await projectApi.approve(current.value.id, {
      decision: form.decision,
      comment: form.comment.trim(),
    })
    ElMessage.success(form.decision === 'approve' ? '已通过立项' : '已驳回')
    dialogVisible.value = false
    await load()
  } finally {
    submitting.value = false
  }
}

function goDetail(row: Project) {
  void router.push({ name: 'project-detail', params: { id: row.id } })
}
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h2>立项审批</h2>
        <p class="sub">FR-01：院长审批立项申请，通过后自动生成项目档案；驳回需填写意见</p>
      </div>
      <el-button @click="load">刷新</el-button>
    </div>

    <div class="card">
      <div class="card-body">
        <el-table v-loading="loading" :data="rows" border stripe>
          <el-table-column prop="code" label="编号" width="128" />
          <el-table-column prop="name" label="项目名称" min-width="200">
            <template #default="{ row }">
              <el-link type="primary" :underline="false" @click="goDetail(row)">{{ row.name }}</el-link>
            </template>
          </el-table-column>
          <el-table-column prop="ownerName" label="申请人" width="100" />
          <el-table-column label="里程碑数" width="90" align="center">
            <template #default="{ row }">{{ row.milestones.length }}</template>
          </el-table-column>
          <el-table-column label="提交时间" width="150">
            <template #default="{ row }">
              {{ row.submittedAt ? dayjs(row.submittedAt).format('YYYY-MM-DD HH:mm') : '—' }}
            </template>
          </el-table-column>
          <el-table-column prop="goal" label="项目目标" min-width="240" show-overflow-tooltip />
          <el-table-column label="操作" width="190" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="goDetail(row)">查看</el-button>
              <el-button link type="success" @click="openDialog(row, 'approve')">通过</el-button>
              <el-button link type="danger" @click="openDialog(row, 'reject')">驳回</el-button>
            </template>
          </el-table-column>
          <template #empty>
            <el-empty description="当前没有待审批的立项申请" />
          </template>
        </el-table>
      </div>
    </div>

    <el-dialog v-model="dialogVisible" title="审批立项申请" width="520px">
      <div v-if="current">
        <el-descriptions :column="1" size="small" border>
          <el-descriptions-item label="项目名称">{{ current.name }}</el-descriptions-item>
          <el-descriptions-item label="申请人">{{ current.ownerName }}</el-descriptions-item>
          <el-descriptions-item label="项目目标">{{ current.goal }}</el-descriptions-item>
        </el-descriptions>

        <el-form class="mt-16" label-width="76px">
          <el-form-item label="审批结论">
            <el-radio-group v-model="form.decision">
              <el-radio value="approve">通过</el-radio>
              <el-radio value="reject">驳回</el-radio>
            </el-radio-group>
          </el-form-item>
          <el-form-item label="审批意见" :required="form.decision === 'reject'">
            <el-input
              v-model="form.comment"
              type="textarea"
              :rows="3"
              maxlength="300"
              show-word-limit
              :placeholder="
                form.decision === 'reject'
                  ? '驳回必须说明原因与修改建议'
                  : '通过时可以不填，填写后会记入项目流转记录'
              "
            />
            <div class="comment-hint">
              <template v-if="form.decision === 'approve'">
                通过<b>不强制</b>填写意见，留空也可以直接确认。
              </template>
              <template v-else>
                驳回<b>必须</b>说明原因，负责人会看到这段意见并据此修改。
              </template>
            </div>
          </el-form-item>
        </el-form>
      </div>

      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button :type="form.decision === 'approve' ? 'primary' : 'danger'" :loading="submitting" @click="confirm">
          确认{{ form.decision === 'approve' ? '通过' : '驳回' }}
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.comment-hint {
  margin-top: 6px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--kb-muted);
}

.comment-hint b {
  color: var(--kb-primary-strong);
  font-weight: 600;
}
</style>
