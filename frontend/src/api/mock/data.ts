import type { User } from '@/types/auth'
import type { Project } from '@/types/project'
import type { MaterialDetail } from '@/types/material'

/** 演示账号统一密码（仅 mock 阶段使用） */
export const DEMO_PASSWORD = '123456'

export interface MockUser extends User {
  password: string
}

export const users: MockUser[] = [
  { id: 'u1', name: '张明远', account: 'principal', password: DEMO_PASSWORD, roles: ['principal'], title: '学院院长' },
  { id: 'u2', name: '李文博', account: 'teacher', password: DEMO_PASSWORD, roles: ['teacher'], title: '副教授 / 项目负责人' },
  { id: 'u3', name: '王雨菲', account: 'student', password: DEMO_PASSWORD, roles: ['student'], title: '2023 级本科生' },
  { id: 'u4', name: '陈静', account: 'teacher2', password: DEMO_PASSWORD, roles: ['teacher'], title: '讲师 / 项目负责人' },
]

/** token → userId，mock 阶段的内存会话表 */
export const tokens = new Map<string, string>()

const now = Date.now()
const DAY = 86_400_000
const iso = (offsetDays: number) => new Date(now + offsetDays * DAY).toISOString()
const dateOnly = (offsetDays: number) => new Date(now + offsetDays * DAY).toISOString().slice(0, 10)

export const projects: Project[] = [
  {
    id: 'p1',
    name: '智慧校园访客管理系统',
    code: 'XY-2026-001',
    background: '校园访客仍靠纸质登记，进出记录无法追溯，安全责任难以界定。',
    goal: '实现访客线上预约、二维码核验、进出留痕与异常告警，覆盖三个校门。',
    stage: 'materials',
    status: 'approved',
    ownerId: 'u2',
    ownerName: '李文博',
    memberIds: ['u2', 'u3'],
    memberNames: ['李文博', '王雨菲'],
    milestones: [
      { id: 'm1', title: '需求确认与原型评审', dueDate: dateOnly(-20), status: 'done' },
      { id: 'm2', title: '核心预约流程开发完成', dueDate: dateOnly(10), status: 'doing' },
      { id: 'm3', title: '试运行与验收', dueDate: dateOnly(45), status: 'todo' },
    ],
    createdAt: iso(-60),
    submittedAt: iso(-58),
    approval: { status: 'approved', comment: '目标清晰，同意立项，注意与保卫处数据打通。', reviewerName: '张明远', reviewedAt: iso(-56) },
    history: [
      { at: iso(-60), action: '创建立项申请', actorName: '李文博' },
      { at: iso(-58), action: '提交审批', actorName: '李文博' },
      { at: iso(-56), action: '院长审批通过', actorName: '张明远', comment: '目标清晰，同意立项，注意与保卫处数据打通。' },
    ],
  },
  {
    id: 'p2',
    name: '实验室设备预约平台',
    code: 'XY-2026-002',
    background: '实验室设备靠微信群接龙预约，冲突频繁，设备利用率无法统计。',
    goal: '提供在线排期、冲突检测、使用登记与利用率报表，先覆盖两个实验室。',
    stage: 'initiation',
    status: 'pending',
    ownerId: 'u2',
    ownerName: '李文博',
    memberIds: ['u2'],
    memberNames: ['李文博'],
    milestones: [
      { id: 'm4', title: '需求调研与排期规则确认', dueDate: dateOnly(14), status: 'todo' },
      { id: 'm5', title: '第一版上线试用', dueDate: dateOnly(50), status: 'todo' },
    ],
    createdAt: iso(-6),
    submittedAt: iso(-2),
    approval: { status: 'pending' },
    history: [
      { at: iso(-6), action: '创建立项申请', actorName: '李文博' },
      { at: iso(-2), action: '提交审批', actorName: '李文博' },
    ],
  },
  {
    id: 'p3',
    name: '学院项目知识库平台',
    code: 'XY-2026-003',
    background: '项目材料散落在群文件和个人电脑，交接与复盘都靠口头回忆。',
    goal: '以项目为主线沉淀材料，按项目、角色、密级三层受控检索与问答。',
    stage: 'initiation',
    status: 'draft',
    ownerId: 'u3',
    ownerName: '王雨菲',
    mentorId: 'u2',
    mentorName: '李文博',
    memberIds: ['u3', 'u2'],
    memberNames: ['王雨菲', '李文博'],
    milestones: [
      { id: 'm6', title: '需求文档评审', dueDate: dateOnly(7), status: 'todo' },
      { id: 'm7', title: 'MVP 演示', dueDate: dateOnly(42), status: 'todo' },
    ],
    createdAt: iso(-3),
    approval: { status: 'none' },
    history: [
      { at: iso(-3), action: '创建立项申请', actorName: '王雨菲' },
      { at: iso(-3), action: '学生发起，待指导教师确认后提交', actorName: '系统' },
    ],
  },
  {
    id: 'p4',
    name: '校园二手交易小程序',
    code: 'XY-2026-004',
    background: '毕业季物品流转靠群消息，信息易沉底，交易缺乏信用约束。',
    goal: '做轻量发布与检索，接入学号实名以降低诈骗风险。',
    stage: 'materials',
    status: 'approved',
    ownerId: 'u4',
    ownerName: '陈静',
    memberIds: ['u4'],
    memberNames: ['陈静'],
    milestones: [{ id: 'm8', title: '小程序审核上线', dueDate: dateOnly(20), status: 'doing' }],
    createdAt: iso(-40),
    submittedAt: iso(-38),
    approval: { status: 'approved', comment: '同意，注意个人信息最小必要。', reviewerName: '张明远', reviewedAt: iso(-36) },
    history: [
      { at: iso(-40), action: '创建立项申请', actorName: '陈静' },
      { at: iso(-38), action: '提交审批', actorName: '陈静' },
      { at: iso(-36), action: '院长审批通过', actorName: '张明远', comment: '同意，注意个人信息最小必要。' },
    ],
  },
  {
    id: 'p5',
    name: '毕业设计选题系统',
    code: 'XY-2026-005',
    background: '选题靠 Excel 汇总，教师与学生的志愿匹配效率低。',
    goal: '双选匹配、志愿统计与结果公示。',
    stage: 'initiation',
    status: 'rejected',
    ownerId: 'u2',
    ownerName: '李文博',
    memberIds: ['u2'],
    memberNames: ['李文博'],
    milestones: [{ id: 'm9', title: '与原教务系统对接方案', dueDate: dateOnly(30), status: 'todo' }],
    createdAt: iso(-20),
    submittedAt: iso(-18),
    approval: { status: 'rejected', comment: '与教务处现有系统功能重叠，请先补充差异说明与对接方案。', reviewerName: '张明远', reviewedAt: iso(-15) },
    history: [
      { at: iso(-20), action: '创建立项申请', actorName: '李文博' },
      { at: iso(-18), action: '提交审批', actorName: '李文博' },
      { at: iso(-15), action: '院长驳回', actorName: '张明远', comment: '与教务处现有系统功能重叠，请先补充差异说明与对接方案。' },
    ],
  },
]

let seq = 100
export function nextProjectId(): string {
  seq += 1
  return `p${seq}`
}

export function nextProjectCode(): string {
  const n = String(projects.length + 1).padStart(3, '0')
  return `XY-2026-${n}`
}

// -----------------------------------------------------------------------------
// 材料（W2）：与 backend/db/02_seed.sql 的 material / material_version 对齐
// 刻意覆盖三种密级与四个项目，用来验证"按项目隔离 × 密级"的可见性
// -----------------------------------------------------------------------------
const kb = (value: number) => value * 1024
const DOC_MIME = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'

export const materials: MaterialDetail[] = [
  {
    id: 'mat1',
    projectId: 'p1',
    projectName: '智慧校园访客管理系统',
    type: 'requirement',
    classification: 'project',
    title: '需求说明-访客管理系统V1.0',
    fileName: '需求说明V1.0.docx',
    mime: DOC_MIME,
    sizeBytes: kb(180),
    storageKey: 'projects/p1/mat1/v1/需求说明V1.0.docx',
    uploaderId: 'u2',
    uploaderName: '李文博',
    currentVersion: 1,
    versionCount: 1,
    parseStatus: 'searchable',
    ragflowDocId: 'doc-mat1',
    createdAt: iso(-50),
    updatedAt: iso(-50),
    versions: [
      {
        id: 'mv1',
        versionNo: 1,
        fileName: '需求说明V1.0.docx',
        sizeBytes: kb(180),
        uploaderName: '李文博',
        isCurrent: true,
        createdAt: iso(-50),
      },
    ],
  },
  {
    id: 'mat2',
    projectId: 'p1',
    projectName: '智慧校园访客管理系统',
    type: 'meeting',
    classification: 'project',
    title: '第3次例会纪要',
    fileName: '第3次例会纪要.docx',
    mime: DOC_MIME,
    sizeBytes: kb(64),
    storageKey: 'projects/p1/mat2/v1/第3次例会纪要.docx',
    uploaderId: 'u2',
    uploaderName: '李文博',
    currentVersion: 1,
    versionCount: 1,
    parseStatus: 'searchable',
    ragflowDocId: 'doc-mat2',
    createdAt: iso(-30),
    updatedAt: iso(-30),
    versions: [
      {
        id: 'mv2',
        versionNo: 1,
        fileName: '第3次例会纪要.docx',
        sizeBytes: kb(64),
        uploaderName: '李文博',
        isCurrent: true,
        createdAt: iso(-30),
      },
    ],
  },
  {
    // 受限材料：学生上传，只有提交人本人与教师可见 —— AC-02 的核心测试数据
    id: 'mat3',
    projectId: 'p1',
    projectName: '智慧校园访客管理系统',
    type: 'process',
    classification: 'restricted',
    title: '成员周报-王雨菲-第6周',
    fileName: '周报-第6周.docx',
    mime: DOC_MIME,
    sizeBytes: kb(32),
    storageKey: 'projects/p1/mat3/v1/周报-第6周.docx',
    uploaderId: 'u3',
    uploaderName: '王雨菲',
    currentVersion: 1,
    versionCount: 1,
    parseStatus: 'searchable',
    ragflowDocId: 'doc-mat3',
    createdAt: iso(-12),
    updatedAt: iso(-12),
    versions: [
      {
        id: 'mv3',
        versionNo: 1,
        fileName: '周报-第6周.docx',
        sizeBytes: kb(32),
        uploaderName: '王雨菲',
        isCurrent: true,
        createdAt: iso(-12),
      },
    ],
  },
  {
    id: 'mat4',
    projectId: 'p2',
    projectName: '实验室设备预约平台',
    type: 'requirement',
    classification: 'project',
    title: '设备预约规则说明',
    fileName: '预约规则说明.pdf',
    mime: 'application/pdf',
    sizeBytes: kb(420),
    storageKey: 'projects/p2/mat4/v1/预约规则说明.pdf',
    uploaderId: 'u2',
    uploaderName: '李文博',
    currentVersion: 1,
    versionCount: 1,
    parseStatus: 'searchable',
    ragflowDocId: 'doc-mat4',
    createdAt: iso(-5),
    updatedAt: iso(-5),
    versions: [
      {
        id: 'mv4',
        versionNo: 1,
        fileName: '预约规则说明.pdf',
        sizeBytes: kb(420),
        uploaderName: '李文博',
        isCurrent: true,
        createdAt: iso(-5),
      },
    ],
  },
  {
    // 别的教师的项目 + 公开密级：验证"项目隔离"优先于"密级公开"
    id: 'mat5',
    projectId: 'p4',
    projectName: '校园二手交易小程序',
    type: 'result',
    classification: 'public',
    title: '二手交易小程序结项报告',
    fileName: '结项报告.pdf',
    mime: 'application/pdf',
    sizeBytes: kb(880),
    storageKey: 'projects/p4/mat5/v1/结项报告.pdf',
    uploaderId: 'u4',
    uploaderName: '陈静',
    currentVersion: 1,
    versionCount: 1,
    parseStatus: 'searchable',
    ragflowDocId: 'doc-mat5',
    createdAt: iso(-20),
    updatedAt: iso(-20),
    versions: [
      {
        id: 'mv5',
        versionNo: 1,
        fileName: '结项报告.pdf',
        sizeBytes: kb(880),
        uploaderName: '陈静',
        isCurrent: true,
        createdAt: iso(-20),
      },
    ],
  },
  {
    // 受限材料：教师上传，同项目学生看不到 —— AC-02 的核心测试数据（配合 mat3 一起用）
    id: 'mat6',
    projectId: 'p1',
    projectName: '智慧校园访客管理系统',
    type: 'meeting',
    classification: 'restricted',
    classificationReason: '含人事与经费讨论，按 PRD 3.2 标为受限',
    title: '第4次例会纪要-涉经费',
    fileName: '第4次例会纪要.docx',
    mime: DOC_MIME,
    sizeBytes: kb(48),
    storageKey: 'projects/p1/mat6/v1/第4次例会纪要.docx',
    uploaderId: 'u2',
    uploaderName: '李文博',
    currentVersion: 1,
    versionCount: 1,
    parseStatus: 'searchable',
    ragflowDocId: 'doc-mat6',
    createdAt: iso(-8),
    updatedAt: iso(-8),
    versions: [
      {
        id: 'mv6',
        versionNo: 1,
        fileName: '第4次例会纪要.docx',
        sizeBytes: kb(48),
        uploaderName: '李文博',
        isCurrent: true,
        createdAt: iso(-8),
      },
    ],
  },
]

let materialSeq = 100
export function nextMaterialId(): string {
  materialSeq += 1
  return `mat${materialSeq}`
}

let versionSeq = 100
export function nextVersionId(): string {
  versionSeq += 1
  return `mv${versionSeq}`
}
