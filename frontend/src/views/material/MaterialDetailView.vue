<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import dayjs from 'dayjs'
import { materialApi } from '@/api/material'
import { projectApi } from '@/api/project'
import { useAuthStore } from '@/stores/auth'
import { can } from '@/policy/can'
import {
  CLASSIFICATION_META,
  CLASSIFICATION_OPTIONS,
  MATERIAL_TYPE_META,
  PARSE_STATUS_META,
} from '@/types/material'
import type { Classification, MaterialDetail } from '@/types/material'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const detail = ref<MaterialDetail | null>(null)
const loading = ref(false)
const retrying = ref(false)
const downloading = ref(false)

/** 打开原文：后端返回签名 URL，新标签页打开即可预览/下载 */
async function downloadCurrent() {
  if (!detail.value) return
  downloading.value = true
  try {
    const { url } = await materialApi.download(detail.value.id)
    window.open(url, '_blank', 'noopener')
    ElMessage.success('已打开原文（签名链接，有效期有限）')
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '获取下载链接失败')
  } finally {
    downloading.value = false
  }
}

async function downloadVersion(versionNo: number) {
  if (!detail.value) return
  try {
    const { url } = await materialApi.download(detail.value.id, versionNo)
    window.open(url, '_blank', 'noopener')
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '获取该版本链接失败')
  }
}

const materialId = computed(() => String(route.params.id ?? ''))

const parseMeta = computed(() =>
  detail.value ? PARSE_STATUS_META[detail.value.parseStatus] : null,
)

const canManageClassification = computed(() => can(auth.user, 'material:classification:manage'))

const classificationVisible = ref(false)
const classificationSubmitting = ref(false)
const classificationForm = reactive<{ classification: Classification | ''; reason: string }>({
  classification: '',
  reason: '',
})

const targetRank = computed(() =>
  classificationForm.classification
    ? CLASSIFICATION_META[classificationForm.classification].rank
    : null,
)
const currentRank = computed(() =>
  detail.value ? CLASSIFICATION_META[detail.value.classification].rank : null,
)
/** 上调（受限程度变高）才必须写理由；放宽只提示风险，理由不会入库 */
const isEscalation = computed(
  () => targetRank.value !== null && currentRank.value !== null && targetRank.value > currentRank.value,
)
const isDowngrade = computed(
  () => targetRank.value !== null && currentRank.value !== null && targetRank.value < currentRank.value,
)

function openClassification() {
  if (!detail.value) return
  classificationForm.classification = ''
  classificationForm.reason = ''
  classificationVisible.value = true
}

async function submitClassification() {
  if (!detail.value) return
  const target = classificationForm.classification
  if (!target) {
    ElMessage.warning('请选择目标密级')
    return
  }
  if (target === detail.value.classification) {
    ElMessage.warning('与当前密级相同，无需调整')
    return
  }
  const reason = classificationForm.reason.trim()
  if (isEscalation.value && !reason) {
    ElMessage.warning('上调密级必须说明理由')
    return
  }
  classificationSubmitting.value = true
  try {
    await materialApi.updateClassification(detail.value.id, target, isEscalation.value ? reason : undefined)
    ElMessage.success('密级已更新')
    classificationVisible.value = false
    await load()
  } catch {
    // 错误提示已由请求层统一弹出（如 40003 上调未说明理由），这里吞掉避免全局重复提示
  } finally {
    classificationSubmitting.value = false
  }
}

async function load() {
  if (!materialId.value) return
  loading.value = true
  try {
    detail.value = await materialApi.detail(materialId.value)
    // 契约的材料对象不带项目名，补一次项目详情（失败不影响主信息）
    if (detail.value && !detail.value.projectName) {
      const projectId = detail.value.projectId
      void projectApi
        .detail(projectId)
        .then((project) => {
          if (detail.value && detail.value.projectId === projectId) {
            detail.value.projectName = project.name
          }
        })
        .catch(() => {
          /* 没权限或不存在的项目：保留 #id 兜底 */
        })
    }
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '加载材料详情失败')
    detail.value = null
  } finally {
    loading.value = false
  }
}

async function retryParse() {
  if (!detail.value) return
  retrying.value = true
  try {
    await materialApi.parse(detail.value.id)
    ElMessage.success('已提交重新解析')
    await load()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '重试失败')
  } finally {
    retrying.value = false
  }
}

function formatSize(bytes: number) {
  if (!bytes) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`
}

watch(materialId, () => void load())
onMounted(() => void load())
</script>

<template>
  <div class="page" v-loading="loading">
    <div class="page-header">
      <div>
        <h2>{{ detail?.title ?? '材料详情' }}</h2>
        <p class="sub">
          <template v-if="detail">
            {{ detail.fileName }} · {{ formatSize(detail.sizeBytes) }} · 上传于
            {{ dayjs(detail.createdAt).format('YYYY-MM-DD HH:mm') }}
          </template>
          <template v-else>按材料 ID 查看详情与版本历史</template>
        </p>
      </div>
      <div class="header-actions">
        <el-button :loading="downloading" type="primary" plain @click="downloadCurrent">打开原文 / 下载</el-button>
        <el-button
          v-if="detail && canManageClassification"
          type="primary"
          plain
          @click="openClassification"
        >
          调整密级
        </el-button>
        <el-button @click="router.back()">返回</el-button>
      </div>
    </div>

    <template v-if="detail">
      <div class="card">
        <div class="card-body">
          <div class="meta-grid">
            <div class="meta-item">
              <div class="meta-label">类型</div>
              <div class="meta-value">{{ MATERIAL_TYPE_META[detail.type]?.label ?? detail.type }}</div>
            </div>
            <div class="meta-item">
              <div class="meta-label">密级</div>
              <div class="meta-value">
                <el-tag size="small" :type="CLASSIFICATION_META[detail.classification].type">
                  {{ CLASSIFICATION_META[detail.classification].label }}
                </el-tag>
              </div>
            </div>
            <div class="meta-item">
              <div class="meta-label">所属项目</div>
              <div class="meta-value">{{ detail.projectName || `#${detail.projectId}` }}</div>
            </div>
            <div class="meta-item">
              <div class="meta-label">上传人</div>
              <div class="meta-value">{{ detail.uploaderName || '—' }}</div>
            </div>
            <div class="meta-item">
              <div class="meta-label">当前版本</div>
              <div class="meta-value">v{{ detail.currentVersion }}（共 {{ detail.versionCount }} 个版本）</div>
            </div>
            <div class="meta-item">
              <div class="meta-label">解析状态</div>
              <div class="meta-value">
                <el-tag v-if="parseMeta" size="small" :type="parseMeta.type">{{ parseMeta.label }}</el-tag>
                <el-button
                  v-if="detail.parseStatus === 'failed'"
                  link
                  type="primary"
                  :loading="retrying"
                  @click="retryParse"
                >
                  重试
                </el-button>
              </div>
            </div>
          </div>

          <div v-if="detail.parseStatus === 'failed'" class="hint-block mt-16">
            解析失败{{ detail.parseError ? `：${detail.parseError}` : '' }}。
            可以点「重试」重新入队；若持续失败，请检查文件是否为扫描版 PDF（需要 OCR）。
          </div>
          <div v-else-if="detail.parseStatus === 'searchable'" class="hint-block mt-16">
            已可检索：这份材料已经切块入库，能在问答里被引用。密级为
            <b>{{ CLASSIFICATION_META[detail.classification].label }}</b>，
            访问范围见系统权限策略。
          </div>
          <div v-else class="hint-block mt-16">
            解析中：切块与向量化完成后才能进入问答检索范围，通常需要几秒到几十秒。
          </div>
        </div>
      </div>

      <div class="card mt-16">
        <div class="card-body">
          <div class="section-title">版本历史</div>
          <el-table :data="detail.versions" border stripe size="small">
            <el-table-column prop="versionNo" label="版本" width="80">
              <template #default="{ row }">v{{ row.versionNo }}</template>
            </el-table-column>
            <el-table-column prop="fileName" label="文件名" min-width="220" />
            <el-table-column label="大小" width="110">
              <template #default="{ row }">{{ formatSize(row.sizeBytes) }}</template>
            </el-table-column>
            <el-table-column prop="uploaderName" label="上传人" width="120" />
            <el-table-column label="时间" width="170">
              <template #default="{ row }">{{ dayjs(row.createdAt).format('YYYY-MM-DD HH:mm') }}</template>
            </el-table-column>
            <el-table-column label="当前" width="90">
              <template #default="{ row }">
                <el-tag v-if="row.isCurrent" size="small" type="success">当前</el-tag>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="90" fixed="right">
              <template #default="{ row }">
                <el-button link type="primary" @click="downloadVersion(row.versionNo)">下载</el-button>
              </template>
            </el-table-column>
            <template #empty>
              <el-empty description="没有版本记录" />
            </template>
          </el-table>
        </div>
      </div>
    </template>

    <el-empty v-else-if="!loading" description="材料不存在，或你没有访问权限" />

    <el-dialog v-model="classificationVisible" title="调整密级" width="480px">
      <el-form label-width="88px">
        <el-form-item label="当前密级">
          <el-tag v-if="detail" size="small" :type="CLASSIFICATION_META[detail.classification].type">
            {{ CLASSIFICATION_META[detail.classification].label }}
          </el-tag>
        </el-form-item>
        <el-form-item label="目标密级" required>
          <el-radio-group v-model="classificationForm.classification">
            <el-radio-button
              v-for="opt in CLASSIFICATION_OPTIONS"
              :key="opt.value"
              :value="opt.value"
              :disabled="detail?.classification === opt.value"
            >
              {{ opt.label }}
            </el-radio-button>
          </el-radio-group>
          <div class="muted mt-8">
            <template v-if="isEscalation">上调后将立即缩小可见范围，必须填写理由并写入审计。</template>
            <template v-else-if="isDowngrade">放宽后将扩大可见范围，请确认无涉密内容。</template>
            <template v-else>受限程度从高到低：受限 → 项目内 → 公开。</template>
          </div>
        </el-form-item>
        <el-form-item v-if="isEscalation" label="调整理由" required>
          <el-input
            v-model="classificationForm.reason"
            type="textarea"
            :rows="2"
            maxlength="200"
            show-word-limit
            placeholder="说明上调原因，将记录到审计日志"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="classificationVisible = false">取消</el-button>
        <el-button type="primary" :loading="classificationSubmitting" @click="submitClassification">
          确定
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.header-actions {
  display: flex;
  gap: 10px;
  flex: none;
}

.meta-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 16px 24px;
}

.meta-label {
  font-size: 12px;
  color: var(--kb-muted);
  margin-bottom: 6px;
}

.meta-value {
  font-size: 14px;
  color: var(--kb-text);
}

.section-title {
  font-size: 14px;
  font-weight: 600;
  margin-bottom: 12px;
}
</style>
