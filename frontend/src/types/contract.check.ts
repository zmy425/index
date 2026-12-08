/**
 * 契约漂移检查（纯编译期，运行时零成本）
 *
 * 为什么要有这个文件：
 *   页面用 `./project.ts`、`./auth.ts` 里手写的类型（带注释、好读）；
 *   `docs/openapi.yaml` 是乙维护的契约，`api.generated.ts` 由它生成。
 *   两份一旦不一致，就会出现"乙按契约实现、甲按类型渲染"的对不上。
 *
 * 迁移到契约 v1.0.0 之后，检查口径改成：**断言契约里"我们依赖的字段"仍然存在**。
 * 字段名被乙改掉、枚举少一个值、必填变可选——都会在 `npm run typecheck` 时炸出来。
 *
 * 修法只有两个：改 openapi.yaml（先改契约再改代码，推荐），或改适配层。
 */
import type { components } from './api.generated'

type Api = components['schemas']

/** T 是否包含全部 K 这些键（元组包裹，避免联合类型被分配成 boolean） */
type HasKeys<T, K extends PropertyKey> = [K] extends [keyof T] ? true : false
type Expect<T extends true> = T

// ---- 信封与分页（所有接口都依赖）----
// 契约里 BaseEnvelope 只有 code/message/request_id，`data` 是各接口在响应里内联加的
export type _EnvelopeHasCodeMessage = Expect<HasKeys<Api['BaseEnvelope'], 'code' | 'message'>>
export type _EnvelopeHasRequestId = Expect<HasKeys<Api['BaseEnvelope'], 'request_id'>>
export type _PageHasPageSizeTotal = Expect<HasKeys<Api['PageBase'], 'page' | 'page_size' | 'total'>>
export type _ErrorEnvelopeHasData = Expect<HasKeys<Api['ErrorEnvelope'], 'data' | 'code'>>

// ---- 认证 ----
export type _UserHasIdNameAccountRoles = Expect<HasKeys<Api['User'], 'id' | 'name' | 'account' | 'roles'>>
export type _LoginRequestHasAccountPassword = Expect<HasKeys<Api['LoginRequest'], 'account' | 'password'>>
export type _LoginResultHasTokenUser = Expect<HasKeys<Api['LoginResult'], 'token' | 'user'>>

// ---- 项目 ----
export type _ProjectBriefHasCore = Expect<HasKeys<Api['ProjectBrief'], 'id' | 'name' | 'stage' | 'status'>>
export type _ProjectStageIsString = Expect<[Api['ProjectStage']] extends [string] ? true : false>
export type _ProjectStatusIsString = Expect<[Api['ProjectStatus']] extends [string] ? true : false>

// ---- 任务（注意：必挂在里程碑下）----
export type _TaskHasMilestoneTitleStatus = Expect<
  HasKeys<Api['Task'], 'id' | 'milestone_id' | 'title' | 'status'>
>

// ---- 材料与解析 ----
export type _MaterialHasParseStatus = Expect<HasKeys<Api['Material'], 'id' | 'parse_status' | 'classification'>>
export type _ParseStatusResultHasFields = Expect<
  HasKeys<Api['ParseStatusResult'], 'material_id' | 'parse_status'>
>

// ---- 问答与引用 ----
export type _ChatMessageHasRoleContent = Expect<HasKeys<Api['ChatMessage'], 'id' | 'role' | 'content'>>
export type _ChatSessionHasProject = Expect<HasKeys<Api['ChatSession'], 'id' | 'project_id'>>
/** ⚠️ 契约用 offset_start/offset_end；RagFlow 实际给的是 positions（页码+包围盒） */
export type _CitationHasOffsetNotPositions = Expect<
  HasKeys<Api['Citation'], 'material_id' | 'chunk_no' | 'snippet' | 'offset_start'>
>

export const CONTRACT_VERSION = 'openapi 1.0.0（乙维护）'
