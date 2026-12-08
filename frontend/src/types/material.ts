/**
 * 材料相关的类型与枚举映射。
 * 与 docs/openapi.yaml 的 Material / MaterialVersion / MaterialType / Classification / ParseStatus 一一对应，
 * 由 src/types/contract.check.ts 在编译期双向校验。
 */

/** 材料类型：决定默认密级（PRD 3.2 表 5） */
export type MaterialType = 'requirement' | 'meeting' | 'process' | 'result'

/**
 * 后端（以及 openapi 契约）用的类型名与前端枚举不一致：
 *   后端：requirement / minutes / process / deliverable
 *   前端：requirement / meeting / process / result
 * 两边语义相同，但枚举名不同，必须在边界做双向映射，否则界面会显示原始英文值
 * （材料列表"类型"列、材料就绪度卡片都踩过这个坑）。
 */
const CONTRACT_TO_INTERNAL: Record<string, MaterialType> = {
  minutes: 'meeting',
  deliverable: 'result',
}

const INTERNAL_TO_CONTRACT: Record<MaterialType, string> = {
  requirement: 'requirement',
  meeting: 'minutes',
  process: 'process',
  result: 'deliverable',
}

/** 后端类型名 → 前端枚举（认不出的原样保留，避免静默丢数据） */
export function fromContractMaterialType(raw: string): MaterialType {
  return CONTRACT_TO_INTERNAL[raw] ?? (raw as MaterialType)
}

/** 前端枚举 → 后端类型名（上传/过滤时用） */
export function toContractMaterialType(type: MaterialType | string): string {
  return INTERNAL_TO_CONTRACT[type as MaterialType] ?? String(type)
}

/** 密级：公开 / 项目内 / 受限。未定级不得入库（PRD 2.2） */
export type Classification = 'public' | 'project' | 'restricted'

/** 解析状态机：uploading → parsing → searchable / failed；只有 searchable 才进检索范围 */
export type ParseStatus = 'uploading' | 'parsing' | 'searchable' | 'failed'

export interface MaterialVersion {
  id: string
  versionNo: number
  fileName: string
  sizeBytes: number
  uploaderName: string
  isCurrent: boolean
  createdAt: string
}

export interface Material {
  id: string
  projectId: string
  projectName: string
  type: MaterialType
  classification: Classification
  /** 偏离"类型默认密级"时的理由，用于留痕（PRD 3.2：上调需说明理由） */
  classificationReason?: string
  title: string
  fileName: string
  mime?: string
  sizeBytes: number
  storageKey: string
  uploaderId: string
  uploaderName: string
  currentVersion: number
  versionCount: number
  parseStatus: ParseStatus
  parseError?: string
  ragflowDocId?: string
  createdAt: string
  updatedAt: string
}

export interface MaterialDetail extends Material {
  versions: MaterialVersion[]
}

export interface MaterialQuery {
  projectId?: string
  type?: MaterialType | ''
  classification?: Classification | ''
  parseStatus?: ParseStatus | ''
  keyword?: string
  page?: number
  size?: number
}

/** 上传表单（multipart）：项目、类型、标题、密级、可选理由、文件 */
export interface MaterialUploadForm {
  projectId: string
  type: MaterialType | ''
  title: string
  classification: Classification | ''
  reason?: string
  file?: File | null
}

export const MATERIAL_TYPE_META: Record<
  MaterialType,
  { label: string; defaultClassification: Classification; hint: string }
> = {
  requirement: {
    label: '需求类',
    defaultClassification: 'project',
    hint: '需求说明、任务书、验收标准',
  },
  meeting: {
    label: '会议纪要',
    defaultClassification: 'project',
    hint: '例会记录、评审意见、决策结论',
  },
  process: {
    label: '过程产物',
    defaultClassification: 'restricted',
    hint: '设计稿、代码文档、测试记录、周报',
  },
  result: {
    label: '成果与结项',
    defaultClassification: 'public',
    hint: '成果包、评审结论、结项报告',
  },
}

export const CLASSIFICATION_META: Record<
  Classification,
  { label: string; rank: number; type: 'success' | 'primary' | 'warning'; hint: string }
> = {
  // rank 越小越开放；用于判断"是否放宽了可见性"
  public: { label: '公开', rank: 0, type: 'success', hint: '全院可查（成果类默认）' },
  project: { label: '项目内', rank: 1, type: 'primary', hint: '项目成员可见（需求/纪要默认）' },
  restricted: { label: '受限', rank: 2, type: 'warning', hint: '仅提交人与教师可见（过程产物默认）' },
}

export const PARSE_STATUS_META: Record<
  ParseStatus,
  { label: string; type: 'info' | 'warning' | 'success' | 'danger' }
> = {
  uploading: { label: '上传中', type: 'info' },
  parsing: { label: '解析中', type: 'warning' },
  searchable: { label: '可检索', type: 'success' },
  failed: { label: '解析失败', type: 'danger' },
}

export const MATERIAL_TYPE_OPTIONS = (Object.keys(MATERIAL_TYPE_META) as MaterialType[]).map((value) => ({
  value,
  label: MATERIAL_TYPE_META[value].label,
  hint: MATERIAL_TYPE_META[value].hint,
}))

export const CLASSIFICATION_OPTIONS = (Object.keys(CLASSIFICATION_META) as Classification[]).map((value) => ({
  value,
  label: CLASSIFICATION_META[value].label,
  hint: CLASSIFICATION_META[value].hint,
}))

/** 类型 → 默认密级 */
export function defaultClassificationOf(type: MaterialType): Classification {
  return MATERIAL_TYPE_META[type].defaultClassification
}

/** 是否为"放宽可见性"（例如把 process 的默认 restricted 改成 project/public） */
export function isLooserThan(target: Classification, base: Classification): boolean {
  return CLASSIFICATION_META[target].rank < CLASSIFICATION_META[base].rank
}

export function formatBytes(size: number): string {
  if (!size) return '—'
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(1)} MB`
}

/** 允许上传的扩展名（与后端保持一致；改这里必须同步 ERROR-CODES 与校验脚本） */
export const ALLOWED_EXTENSIONS = ['doc', 'docx', 'pdf', 'md', 'txt', 'xlsx', 'pptx', 'png', 'jpg', 'zip']

/** 单文件上限 20MB */
export const MAX_FILE_SIZE = 20 * 1024 * 1024
