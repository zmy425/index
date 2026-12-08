<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, type FormInstance, type FormRules } from 'element-plus'
import { projectApi } from '@/api/project'
import { isLimited } from '@/policy/can'
import { useAuthStore } from '@/stores/auth'
import type { User } from '@/types/auth'
import type { Milestone, ProjectPayload } from '@/types/project'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const editId = computed(() => (typeof route.query.id === 'string' ? route.query.id : ''))
const isEdit = computed(() => Boolean(editId.value))
const limitedCreate = isLimited(auth.user, 'project:create')
/** 纯学生（无教师角色）：发起时必须指定指导教师，且不能自主提交审批（ADR-003） */
const isStudentOwner = computed(
  () => Boolean(auth.user?.roles.includes('student')) && !Boolean(auth.user?.roles.includes('teacher')),
)

const teachers = ref<User[]>([])

const formRef = ref<FormInstance>()
const form = reactive<ProjectPayload>({
  name: '',
  background: '',
  goal: '',
  milestones: [{ title: '', dueDate: '' }],
  mentorId: '',
})

const rules: FormRules = {
  name: [{ required: true, message: '请输入项目名称', trigger: 'blur' }],
  goal: [{ required: true, message: '请填写项目目标（院长审批的主要依据）', trigger: 'blur' }],
}

const submitting = ref(false)

onMounted(async () => {
  // 学生发起：先拉教师列表，供"指导教师"下拉使用
  if (isStudentOwner.value) {
    teachers.value = await projectApi.teachers()
  }

  if (!isEdit.value) return
  const detail = await projectApi.detail(editId.value)
  form.name = detail.name
  form.background = detail.background
  form.goal = detail.goal
  form.mentorId = detail.mentorId ?? ''
  form.milestones = detail.milestones.length
    ? detail.milestones.map((m) => ({ title: m.title, dueDate: m.dueDate }))
    : [{ title: '', dueDate: '' }]
})

function addMilestone() {
  form.milestones.push({ title: '', dueDate: '' })
}

function removeMilestone(index: number) {
  if (form.milestones.length === 1) {
    ElMessage.warning('至少保留一个里程碑')
    return
  }
  form.milestones.splice(index, 1)
}

function validateMilestones(): boolean {
  return form.milestones.every((m: Milestone) => m.title.trim() && m.dueDate)
}

async function save(submitAfter: boolean) {
  if (!formRef.value) return
  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) return
  if (!validateMilestones()) {
    ElMessage.warning('里程碑需要填写标题与截止日期')
    return
  }
  if (isStudentOwner.value && !form.mentorId) {
    ElMessage.warning('学生发起立项必须选择指导教师')
    return
  }

  submitting.value = true
  try {
    const payload: ProjectPayload = {
      name: form.name.trim(),
      background: form.background.trim(),
      goal: form.goal.trim(),
      milestones: form.milestones.map((m) => ({ title: m.title.trim(), dueDate: m.dueDate })),
      mentorId: isStudentOwner.value ? form.mentorId : undefined,
    }
    const saved = isEdit.value ? await projectApi.update(editId.value, payload) : await projectApi.create(payload)
    if (submitAfter) {
      await projectApi.submit(saved.id)
      ElMessage.success('已提交审批，等待院长处理')
    } else {
      ElMessage.success(
        isStudentOwner.value ? '已保存草稿，等待指导教师确认后提交审批' : isEdit.value ? '已保存' : '已保存草稿',
      )
    }
    await router.replace({ name: 'project-detail', params: { id: saved.id } })
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h2>{{ isEdit ? '编辑立项申请' : '新建立项申请' }}</h2>
        <p class="sub">FR-01 项目立项与审批：提交后进入院长审批，通过后生成项目档案</p>
      </div>
      <el-button @click="router.back()">返回</el-button>
    </div>

    <div v-if="limitedCreate && !isEdit" class="hint-block" style="margin-bottom: 14px">
      当前以学生身份发起立项（权限等级：受限）。按 PRD 2.3 + ADR-003：学生可以发起并编辑草稿，但
      <b>不能自主提交审批</b>——必须指定指导教师，由指导教师确认后提交，之后才进入院长审批。
    </div>

    <div class="card">
      <div class="card-body">
        <el-form ref="formRef" :model="form" :rules="rules" label-width="96px">
          <el-form-item label="项目名称" prop="name">
            <el-input v-model="form.name" maxlength="60" show-word-limit placeholder="例如：智慧校园访客管理系统" />
          </el-form-item>

          <el-form-item label="立项背景">
            <el-input
              v-model="form.background"
              type="textarea"
              :rows="4"
              maxlength="500"
              show-word-limit
              placeholder="为什么要做这个项目：现状问题、痛点、影响范围"
            />
          </el-form-item>

          <el-form-item label="项目目标" prop="goal">
            <el-input
              v-model="form.goal"
              type="textarea"
              :rows="4"
              maxlength="500"
              show-word-limit
              placeholder="要达成什么：可衡量的目标、覆盖范围、验收口径"
            />
          </el-form-item>

          <el-form-item v-if="isStudentOwner" label="指导教师" required>
            <el-select v-model="form.mentorId" placeholder="选择指导教师（学生发起时必填）" style="width: 320px">
              <el-option v-for="t in teachers" :key="t.id" :label="`${t.name}（${t.title ?? '教师'}）`" :value="t.id" />
            </el-select>
            <div class="muted mt-8">选定后，该教师成为项目成员，并负责确认与提交本项目的立项申请。</div>
          </el-form-item>

          <el-form-item label="里程碑">
            <div style="width: 100%">
              <el-table :data="form.milestones" size="small" border>
                <el-table-column label="里程碑名称" min-width="220">
                  <template #default="{ row }">
                    <el-input v-model="row.title" placeholder="例如：需求确认与原型评审" />
                  </template>
                </el-table-column>
                <el-table-column label="截止日期" width="180">
                  <template #default="{ row }">
                    <el-date-picker
                      v-model="row.dueDate"
                      type="date"
                      value-format="YYYY-MM-DD"
                      placeholder="选择日期"
                      style="width: 100%"
                    />
                  </template>
                </el-table-column>
                <el-table-column label="操作" width="80" align="center">
                  <template #default="{ $index }">
                    <el-button link type="danger" @click="removeMilestone($index)">删除</el-button>
                  </template>
                </el-table-column>
              </el-table>
              <el-button class="mt-8" plain size="small" @click="addMilestone">+ 添加里程碑</el-button>
            </div>
          </el-form-item>
        </el-form>

        <div class="mt-16" style="display: flex; gap: 10px">
          <el-button :loading="submitting" @click="save(false)">保存草稿</el-button>
          <el-button v-if="!isStudentOwner" type="primary" :loading="submitting" @click="save(true)">提交审批</el-button>
          <span v-else class="muted" style="align-self: center">
            学生不能自主提交，保存后请通知指导教师在其"项目管理"里提交审批
          </span>
        </div>
      </div>
    </div>
  </div>
</template>
