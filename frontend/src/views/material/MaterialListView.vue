<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, type UploadFile } from 'element-plus'
import { Cloudy } from '@element-plus/icons-vue'
import dayjs from 'dayjs'
import { materialApi } from '@/api/material'
import { projectApi } from '@/api/project'
import { can } from '@/policy/can'
import { useAuthStore } from '@/stores/auth'
import type { Project } from '@/types/project'
import {
  ALLOWED_EXTENSIONS,
  CLASSIFICATION_META,
  CLASSIFICATION_OPTIONS,
  MATERIAL_TYPE_META,
  MATERIAL_TYPE_OPTIONS,
  MAX_FILE_SIZE,
  PARSE_STATUS_META,
  defaultClassificationOf,
  formatBytes,
  isLooserThan,
  toContractMaterialType,
  type Classification,
  type Material,
  type MaterialQuery,
  type MaterialType,
} from '@/types/material'

const auth = useAuthStore()

// ---------------------------------------------------------------- 列表
const query = reactive<MaterialQuery>({
  projectId: '',
  type: '',
  classification: '',
  parseStatus: '',
  keyword: '',
  page: 1,
  size: 10,
})

const rows = ref<Material[]>([])
const total = ref(0)
const loading = ref(false)
const projects = ref<Project[]>([])

/**
 * 枚举取值兜底。
 * 后端若返回前端枚举表里没有的值（契约扩展、大小写差异、字段缺失），
 * 直接 `META[x].label` 会抛错——Vue 渲染中断后，页面看起来还在，但**点菜单毫无反应**。
 * 这里统一退化成"显示原值"，宁可难看也不要整页死掉。
 */
type TagType = 'primary' | 'success' | 'info' | 'warning' | 'danger'

function typeLabel(type: unknown): string {
  const meta = MATERIAL_TYPE_META[type as MaterialType]
  return meta?.label ?? String(type ?? '未知')
}

function classMeta(classification: unknown): { label: string; type: TagType } {
  const meta = CLASSIFICATION_META[classification as Classification]
  return meta
    ? { label: meta.label, type: meta.type as TagType }
    : { label: String(classification ?? '未知'), type: 'info' }
}

function parseMeta(status: unknown): { label: string; type: TagType } {
  const meta = PARSE_STATUS_META[status as keyof typeof PARSE_STATUS_META]
  return meta
    ? { label: meta.label, type: meta.type as TagType }
    : { label: String(status ?? '未知'), type: 'info' }
}

const canUpload = computed(() => can(auth.user, 'material:upload'))
const isTeacherOrAbove = computed(
  () => Boolean(auth.user?.roles.includes('teacher')) || Boolean(auth.user?.roles.includes('principal')),
)

async function loadProjects() {  const result = await projectApi.list({ page: 1, size: 100 })
  projects.value = result.list
}

async function load() {
  loading.value = true
  try {
    const result = await materialApi.list({ ...query })
    rows.value = result.list
    total.value = result.total
    ensurePolling()
  } finally {
    loading.value = false
  }
}

let pollTimer: number | null = null

/** 有材料处于"解析中"时自动轮询，模拟异步解析的状态推进（对接约定 3） */
function ensurePolling() {
  const hasParsing = rows.value.some((m) => m.parseStatus === 'parsing' || m.parseStatus === 'uploading')
  if (hasParsing && pollTimer === null) {
    pollTimer = window.setInterval(() => {
      void load()
    }, 2500)
  } else if (!hasParsing && pollTimer !== null) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
}

onMounted(async () => {
  await Promise.all([loadProjects(), load()])
})

/** 解析失败重试（W3）：打回 parsing 后由 ensurePolling 自动接管轮询 */
async function retryParse(row: Material) {
  try {
    await materialApi.parse(row.id)
    row.parseStatus = 'parsing'
    ElMessage.success('已重新提交解析')
    ensurePolling()
  } catch {
    ElMessage.error('重试失败，请稍后再试')
  }
}

onUnmounted(() => {
  if (pollTimer !== null) window.clearInterval(pollTimer)
})

function search() {
  query.page = 1
  void load()
}

function resetQuery() {
  query.projectId = ''
  query.type = ''
  query.classification = ''
  query.parseStatus = ''
  query.keyword = ''
  query.page = 1
  void load()
}

// ---------------------------------------------------------------- 上传
const uploadVisible = ref(false)
const uploadSubmitting = ref(false)
const manualClassification = ref(false)

const form = reactive({
  projectId: '',
  type: '' as MaterialType | '',
  title: '',
  classification: '' as Classification | '',
  reason: '',
  file: null as File | null,
})

const defaultClassification = computed<Classification | ''>(() =>
  form.type ? defaultClassificationOf(form.type) : '',
)

const loosensVisibility = computed(() => {
  if (!form.type || !form.classification || !defaultClassification.value) return false
  return isLooserThan(form.classification, defaultClassification.value)
})

watch(
  () => form.type,
  (type) => {
    if (!type) return
    if (!manualClassification.value) {
      form.classification = defaultClassificationOf(type)
    }
    if (!loosensVisibility.value) form.reason = ''
  },
)

watch(
  () => form.classification,
  () => {
    if (!loosensVisibility.value) form.reason = ''
  },
)

function openUpload() {
  form.projectId = query.projectId || projects.value[0]?.id || ''
  form.type = ''
  form.title = ''
  form.classification = ''
  form.reason = ''
  form.file = null
  manualClassification.value = false
  uploadVisible.value = true
}

function onFileChange(file: UploadFile) {
  form.file = (file.raw as File) ?? null
  if (form.file && !form.title) {
    form.title = form.file.name.replace(/\.[^.]+$/, '')
  }
}

function onFileRemove() {
  form.file = null
}

function onClassificationChange() {
  manualClassification.value = true
}

async function submitUpload() {
  if (!form.projectId) {
    ElMessage.warning('请选择所属项目')
    return
  }
  if (!form.type) {
    ElMessage.warning('请选择材料类型')
    return
  }
  // PRD 2.2：未定级不得入库
  if (!form.classification) {
    ElMessage.warning('未定级材料不得入库：请选择密级')
    return
  }
  if (!form.file) {
    ElMessage.warning('请选择要上传的文件')
    return
  }
  if (form.file.size > MAX_FILE_SIZE) {
    ElMessage.warning('文件超过 20MB 上限')
    return
  }
  if (loosensVisibility.value) {
    if (!isTeacherOrAbove.value) {
      ElMessage.warning('只有教师可以放宽材料密级')
      return
    }
    if (!form.reason.trim()) {
      ElMessage.warning('放宽密级必须填写理由（将记入留痕）')
      return
    }
  }

  const payload = new FormData()
  payload.append('projectId', form.projectId)
  payload.append('type', form.type)
  payload.append('title', form.title.trim())
  payload.append('classification', form.classification)
  if (form.reason.trim()) payload.append('reason', form.reason.trim())
  payload.append('file', form.file)

  uploadSubmitting.value = true
  try {
    await materialApi.upload(payload)
    ElMessage.success('已入库，正在解析；解析完成后才可被检索')
    uploadVisible.value = false
    query.page = 1
    await load()
  } finally {
    uploadSubmitting.value = false
  }
}

// ---------------------------------------------------------------- 预览与版本
type PreviewKind = 'pdf' | 'image' | 'text' | 'unsupported'

const previewVisible = ref(false)
const previewLoading = ref(false)
const previewUrl = ref('')
const previewKind = ref<PreviewKind>('unsupported')
const previewTitle = ref('')

/** inline=1 让后端返回 Content-Disposition: inline，PDF/文本才能在弹窗内展示 */
const previewInlineUrl = computed(() =>
  previewUrl.value
    ? `${previewUrl.value}${previewUrl.value.includes('?') ? '&' : '?'}inline=1`
    : '',
)

/** 浏览器能直接内嵌渲染的格式；Office/压缩包只能下载后本地打开 */
function previewKindOf(fileName: string): PreviewKind {
  const ext = fileName.split('.').pop()?.toLowerCase() ?? ''
  if (ext === 'pdf') return 'pdf'
  if (ext === 'png' || ext === 'jpg' || ext === 'jpeg') return 'image'
  if (ext === 'txt' || ext === 'md') return 'text'
  return 'unsupported'
}

async function openPreview(row: Material) {
  previewTitle.value = row.title
  previewKind.value = previewKindOf(row.fileName)
  previewUrl.value = ''
  previewVisible.value = true
  previewLoading.value = true
  try {
    const { url } = await materialApi.download(row.id)
    previewUrl.value = url
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '获取预览链接失败')
    previewVisible.value = false
  } finally {
    previewLoading.value = false
  }
}

function downloadPreview() {
  if (!previewUrl.value) return
  window.open(previewUrl.value, '_blank', 'noopener')
}

const router = useRouter()

/** 打开独立的材料详情页（可分享链接，也是问答引用的落点） */
function openPage(row: Material) {
  void router.push(`/materials/${row.id}`)
}

/**
 * 整行可点：用户很少恰好点中标题。
 * 行内还有按钮/链接/下拉，点到它们时不能再触发跳转（否则会双跳或误跳）。
 */
function onRowClick(row: Material, _column: unknown, event: MouseEvent) {
  const target = event.target as HTMLElement | null
  if (target?.closest('button, a, .el-link, .el-select, input')) return
  openPage(row)
}

const versionVisible = ref(false)
const versionFile = ref<File | null>(null)
const versionSubmitting = ref(false)
const versionTarget = ref<Material | null>(null)

function openVersion(row: Material) {
  versionTarget.value = row
  versionFile.value = null
  versionVisible.value = true
}

function onVersionFileChange(file: UploadFile) {
  versionFile.value = (file.raw as File) ?? null
}

async function submitVersion() {
  if (!versionTarget.value) return
  if (!versionFile.value) {
    ElMessage.warning('请选择新版本文件')
    return
  }
  const payload = new FormData()
  payload.append('file', versionFile.value)
  versionSubmitting.value = true
  try {
    await materialApi.uploadVersion(versionTarget.value.id, payload)
    ElMessage.success('新版本已上传，正在重新解析')
    versionVisible.value = false
    await load()
  } finally {
    versionSubmitting.value = false
  }
}

function canAddVersion(row: Material): boolean {
  return row.uploaderId === auth.user?.id || isTeacherOrAbove.value
}
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h2>材料库</h2>
        <p class="sub">
          类型决定默认密级，密级决定可见范围；未定级不得入库。解析完成后（可检索）才进入问答检索范围。
        </p>
      </div>
      <div>
        <el-button v-if="canUpload" type="primary" :icon="Cloudy" @click="openUpload">上传材料</el-button>
      </div>
    </div>

    <div class="card">
      <div class="card-body">
        <div class="toolbar">
          <el-select v-model="query.projectId" placeholder="全部项目" clearable style="width: 200px" @change="search">
            <el-option v-for="p in projects" :key="p.id" :label="p.name" :value="p.id" />
          </el-select>
          <el-select v-model="query.type" placeholder="全部类型" clearable style="width: 130px" @change="search">
            <el-option v-for="opt in MATERIAL_TYPE_OPTIONS" :key="opt.value" :label="opt.label" :value="opt.value" />
          </el-select>
          <el-select v-model="query.classification" placeholder="全部密级" clearable style="width: 120px" @change="search">
            <el-option v-for="opt in CLASSIFICATION_OPTIONS" :key="opt.value" :label="opt.label" :value="opt.value" />
          </el-select>
          <el-select v-model="query.parseStatus" placeholder="全部状态" clearable style="width: 130px" @change="search">
            <el-option v-for="(meta, key) in PARSE_STATUS_META" :key="key" :label="meta.label" :value="key" />
          </el-select>
          <el-input
            v-model="query.keyword"
            placeholder="搜索标题 / 文件名"
            clearable
            style="width: 200px"
            @keyup.enter="search"
            @clear="search"
          />
          <el-button type="primary" plain @click="search">查询</el-button>
          <el-button @click="resetQuery">重置</el-button>
        </div>

        <el-table
          v-loading="loading"
          :data="rows"
          border
          stripe
          class="clickable-rows"
          @row-click="onRowClick"
        >
          <el-table-column label="材料" min-width="170">
            <template #default="{ row }">
              <div class="mat-title">
                <el-link type="primary" :underline="false" @click="openPage(row)">{{ row.title }}</el-link>
                <span class="muted">{{ row.fileName }}</span>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="所属项目" min-width="146" show-overflow-tooltip>
            <template #default="{ row }">{{ row.projectName || `项目 #${row.projectId}` }}</template>
          </el-table-column>
          <el-table-column label="类型" width="96">
            <template #default="{ row }">{{ typeLabel(row.type) }}</template>
          </el-table-column>
          <el-table-column label="密级" width="112">
            <template #default="{ row }">
              <el-tooltip v-if="row.classificationReason" :content="`调整理由：${row.classificationReason}`" placement="top">
                <el-tag :type="classMeta(row.classification).type" size="small">
                  {{ classMeta(row.classification).label }} *
                </el-tag>
              </el-tooltip>
              <el-tag v-else :type="classMeta(row.classification).type" size="small">
                {{ classMeta(row.classification).label }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="版本" width="62" align="center">
            <template #default="{ row }">v{{ row.currentVersion }}</template>
          </el-table-column>
          <el-table-column prop="uploaderName" label="上传人" width="88" />
          <el-table-column label="解析状态" width="92">
            <template #default="{ row }">
              <el-tag :type="parseMeta(row.parseStatus).type" size="small">
                {{ parseMeta(row.parseStatus).label }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="大小" width="80" align="right">
            <template #default="{ row }">{{ formatBytes(row.sizeBytes) }}</template>
          </el-table-column>
          <el-table-column label="上传时间" width="104">
            <template #default="{ row }">{{ dayjs(row.createdAt).format('YYYY-MM-DD') }}</template>
          </el-table-column>
          <el-table-column label="操作" width="156" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="openPage(row)">详情</el-button>
              <el-button link @click="openPreview(row)">预览</el-button>
              <el-button
                v-if="row.parseStatus === 'failed'"
                link
                type="danger"
                @click="retryParse(row)"
              >
                重试
              </el-button>
              <el-button v-else-if="canUpload && canAddVersion(row)" link type="warning" @click="openVersion(row)">
                新版本
              </el-button>
            </template>
          </el-table-column>
          <template #empty>
            <el-empty description="没有可见的材料" />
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

    <!-- 上传 -->
    <el-dialog v-model="uploadVisible" title="上传材料" width="580px">
      <el-form label-width="88px">
        <el-form-item label="所属项目" required>
          <el-select v-model="form.projectId" placeholder="选择项目" style="width: 100%">
            <el-option v-for="p in projects" :key="p.id" :label="`${p.name}（${p.code}）`" :value="p.id" />
          </el-select>
        </el-form-item>

        <el-form-item label="材料类型" required>
          <el-select v-model="form.type" placeholder="选择类型（决定默认密级）" style="width: 100%">
            <el-option v-for="opt in MATERIAL_TYPE_OPTIONS" :key="opt.value" :label="opt.label" :value="opt.value">
              <span>{{ opt.label }}</span>
              <span class="muted" style="margin-left: 10px">{{ opt.hint }}</span>
            </el-option>
          </el-select>
        </el-form-item>

        <el-form-item label="标题">
          <el-input v-model="form.title" placeholder="留空则使用文件名" maxlength="120" show-word-limit />
        </el-form-item>

        <el-form-item label="密级" required>
          <el-select v-model="form.classification" placeholder="必须选择密级" style="width: 100%" @change="onClassificationChange">
            <el-option v-for="opt in CLASSIFICATION_OPTIONS" :key="opt.value" :label="opt.label" :value="opt.value">
              <span>{{ opt.label }}</span>
              <span class="muted" style="margin-left: 10px">{{ opt.hint }}</span>
            </el-option>
          </el-select>
          <div v-if="defaultClassification" class="muted mt-8">
            该类型默认密级为「{{ CLASSIFICATION_META[defaultClassification].label }}」
          </div>
        </el-form-item>

        <el-form-item v-if="loosensVisibility" label="调整理由" required>
          <el-input
            v-model="form.reason"
            type="textarea"
            :rows="2"
            maxlength="200"
            show-word-limit
            placeholder="放宽可见性必须说明理由，将记入留痕（仅教师可操作）"
          />
        </el-form-item>

        <el-form-item label="文件" required>
          <el-upload
            :auto-upload="false"
            :limit="1"
            :on-change="onFileChange"
            :on-remove="onFileRemove"
            drag
            style="width: 100%"
          >
            <el-icon class="el-icon--upload"><upload-filled /></el-icon>
            <div class="el-upload__text">拖拽文件到此处，或<em>点击选择</em></div>
            <template #tip>
              <div class="muted mt-8">
                支持 {{ ALLOWED_EXTENSIONS.join(' / ') }}，单文件 ≤ 20MB。上传后自动触发解析，解析完成才可被检索。
              </div>
            </template>
          </el-upload>
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="uploadVisible = false">取消</el-button>
        <el-button type="primary" :loading="uploadSubmitting" @click="submitUpload">入库</el-button>
      </template>
    </el-dialog>

    <!-- 预览：PDF/图片/文本内嵌展示，Office/压缩包提示下载 -->
    <el-dialog
      v-model="previewVisible"
      :title="`预览：${previewTitle}`"
      width="880px"
      top="5vh"
      @closed="previewUrl = ''"
    >
      <div v-loading="previewLoading" class="preview-body">
        <template v-if="previewUrl">
          <iframe
            v-if="previewKind === 'pdf' || previewKind === 'text'"
            :src="previewInlineUrl"
            class="preview-frame"
            :title="previewTitle"
          />
          <img v-else-if="previewKind === 'image'" :src="previewInlineUrl" class="preview-image" :alt="previewTitle" />
          <el-empty v-else description="Office 文档和压缩包无法在浏览器中直接预览，请下载后用本地应用打开">
            <el-button type="primary" @click="downloadPreview">下载文件</el-button>
          </el-empty>
        </template>
      </div>
      <template #footer>
        <el-button @click="downloadPreview">下载原件</el-button>
        <el-button @click="previewVisible = false">关闭</el-button>
      </template>
    </el-dialog>

    <!-- 新版本 -->
    <el-dialog v-model="versionVisible" title="上传新版本" width="480px">
      <p class="muted">
        材料：{{ versionTarget?.title }}（当前 v{{ versionTarget?.currentVersion }}）。上传后版本号 +1，
        并重新触发解析；旧版本保留可追溯。
      </p>
      <el-upload :auto-upload="false" :limit="1" :on-change="onVersionFileChange" drag style="width: 100%">
        <div class="el-upload__text">拖拽新版本文件到此处，或<em>点击选择</em></div>
      </el-upload>
      <template #footer>
        <el-button @click="versionVisible = false">取消</el-button>
        <el-button type="primary" :loading="versionSubmitting" @click="submitVersion">上传新版本</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.mat-title {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.preview-body {
  min-height: 240px;
}

.preview-frame {
  width: 100%;
  height: 70vh;
  border: 0;
}

.preview-image {
  display: block;
  max-width: 100%;
  max-height: 70vh;
  margin: 0 auto;
}
</style>
