# 架构决策记录（ADR）

> 三人以内的小团队只记“会被追问、且返工代价高”的决策。每条 3–5 行，答辩被问时直接念。
> 状态：`已定` / `待确认` / `已废弃`。

---

## ADR-001 RagFlow 版本与端面锁定

- **状态**：已定（v1.0.0 已实测，2026-11-18）
- **背景**：RagFlow 不同版本端点与字段差异大；PRD 以 1.0 规范端点为准。
- **决策**：
  1. 只锁定**单一镜像 tag**，记录 tag + digest，禁止 `latest`；写入 `.env` 的 `RAGFLOW_VERSION` 与部署文档。
  2. Adapter 的生产调用只限六类能力，不自造端点：
     - 数据集管理：`GET/POST/PUT/DELETE /api/v1/datasets`
     - 文档上传与解析：`POST /api/v1/datasets/{dataset_id}/documents`
     - 解析状态：`GET /api/v1/datasets/{dataset_id}/documents`
     - 检索：`POST /api/v1/retrieval`
     - 会话问答：`POST /api/v1/chat/completions`
     - 智能体运行：`POST /api/v1/agents/chat/completions`
  3. 文档族允许子操作：`POST /datasets/{id}/chunks` 触发解析、`PUT/DELETE /datasets/{id}/documents` 写元数据/替换旧版本；均视为第 2 类“文档上传与解析”的内部操作。
  4. 生产禁止调用 `/api/v1/chats`、`/api/v1/system/healthz`；`/chats` 与 `apply-parser-config` 仅限测试/兼容性脚本使用。
  5. 兼容性九步作为 Adapter 的回归脚本：`backend/scripts/ragflow_nine_steps.py`。
- **锁定版本**：`infiniflow/ragflow:v1.0.0`，digest `sha256:ed8dff41a7530ed8fb037fe7479a7c535429d42fa8d00aec28b54bcbc056934d`，linux/amd64。
- **后果**：若部署版本不支持六类端点，立即停止 Adapter 开发，由乙在 W1 内换 tag 或调整版本，不带着错误假设往前写。

### 兼容性九步（2026-11-18 实测）

| # | 动作 | 结果 | 实测要点 |
|---|---|---|---|
| 0 | `GET /api/v1/system/healthz` | PASS | db/redis/doc_engine/storage/mq 均 ok |
| 1 | 创建数据集 | PASS | `parse_type=1, parser_id=general` |
| 2 | 上传文档 | PASS | `multipart/form-data`，返回文档 id 与 `UNSTART` |
| 3 | 解析并轮询 | PASS | SiliconFlow `BAAI/bge-m3` 向量化，`COMPLETED`、1 chunk |
| 4 | 检索 | PASS | 向量+关键词混合检索，`vector_similarity≈0.76` |
| 5 | 创建 chat assistant + 问答 | PASS | 回答基于原文（Teacher Zhang / 2026-12-01），`reference_count=1`，引用含 document_id/chunk id/positions |
| 6 | `POST /api/v1/agents/chat/completions` | PASS（端点） | 无 agent 时用 dummy id，返回 `code=103` 权限拒绝，证明端点与鉴权生效 |
| 7 | 错误 Key | PASS | HTTP 401 + body `code=401`（登录失败才是业务码 109） |
| 8 | 无权限 Key 访问他人数据集 | PASS | HTTP 200 + body `code=403`（部分删除接口用 108） |
| 9 | 运行中重复解析 | PASS | body `code=102` + “ingestion task ... is RUNNING”，按 106 语义处理 |

> **关键结论**：v1.0.0 的鉴权/权限错误码与 PRD 的 106/108/109 并非一一对应，Adapter 必须以**语义**分类，不能只按数字映射。九步报告：`infra/ragflow/smoke/nine_steps_report.json`。
>
> **模型 provider（已配置）**：embedding 用 SiliconFlow `BAAI/bge-m3`（OpenAI 兼容，1024 维），chat 用 DeepSeek `deepseek-v4-flash`；通过 `/api/v1/providers` + `/instances` + `/models/default` 配置，Key 只存本地 `.env`（gitignore），不写入仓库。九步报告已 11/11 PASS。

---

## ADR-002 APIKey 隔离与分配

- **状态**：已定（策略 + 公开接口 provisioning 已验证）
- **背景**：PRD 要求“按知识库/项目分配独立 APIKey、只在服务端注入、泄露按域吊销、日志不出现明文”。
- **决策**：
  1. 密钥只存 `api_key_vault(scope_type, scope_id, key_cipher, created_at, revoked_at)`，用 AES-GCM 加密，主密钥来自环境变量/KMS，**不落代码库**。
  2. 默认 `RAGFLOW_KEY_SCOPE=project`：项目审批通过时创建该项目独立 Key；泄露只吊销该项目域。
  3. 过渡/单机模式允许 `RAGFLOW_KEY_SCOPE=platform`（单 Key），隔离完全依赖数据集白名单；上线前必须切回 `project` 或在答辩材料中说明限制。
  4. Key 只出现在服务端出站请求的 `Authorization` 头；日志中间件统一脱敏为 `Bearer ***`；禁止放 URL、禁止下发前端。
  5. 解析/检索/问答共用同一 Key 解析器（`KeyResolver`），业务代码不得直接读环境变量。
  6. **Key  provisioning 只走 RagFlow 公开接口，不共享数据库**：注册一个非超管服务账号 → `POST /api/v1/auth/login` 取签名用户令牌（响应头 `Authorization` 或 `ragflow_auth` Cookie）→ `POST /api/v1/system/tokens` 创建 Key → 平台加密写入 `api_key_vault`。禁止直接 INSERT 引擎库。
- **后果**：若 RagFlow 部署形态不支持“每项目一个 Key”，则降级为 `platform` 模式并在 ADR 末尾登记原因与补偿措施（数据集白名单 + 审计 + 轮换）。

---

## ADR-003 数据集按“项目 × 密级”拆分

- **状态**：已废弃（被 ADR-009 替代；三数据集仍保留为项目粗边界）
- **决策**：
  1. 每个项目固定三个数据集：`kb_{project_id}_public`、`kb_{project_id}_project`、`kb_{project_id}_restricted`，映射存 `dataset_map(project_id, classification, ragflow_dataset_id)`。
  2. 平台检索前计算“当前用户可见数据集白名单”，注入 `dataset_ids`；引擎不做二次业务判断。
  3. 只有 `parse_status=ready` 的文档才进入白名单对应的数据集；解析中/失败不参与检索、不计入齐备度。
- **理由**：把“密级过滤”翻译成“数据集白名单”，撤销授权 = 不再注入该数据集，天然满足 PRD 的 5 分钟失效要求。

---

## ADR-004 权限判定留在平台侧 + 存在性隐藏

- **状态**：已废弃（第 3 条被 ADR-009 替代；第 1/2 条原则保留）
- **决策**：
  1. 检索范围 = 项目授权 ∩ 文档密级 ∩ 角色可见，三者取交集，**服务端计算**，客户端传值一律不采信。
  2. 内容型资源越权统一 `404 + 40400`（见 `contracts/error-codes.md`），不暴露存在性。
  3. 引用二次校验必须**批量回查**（一次 `WHERE id IN (...)` 同时取密级与授权），命中未授权则剔除并重答，**最多重答 1 次**，之后降级为“可回答部分 + 说明缺失”。
- **后果**：业务代码禁止 `if role == 'teacher'`，统一走 `can()`；策略数据源为前后端共用的一份 JSON。

---

## ADR-005 撤销授权用版本号，不逐请求重算

- **状态**：已定
- **决策**：
  1. 每个 `(project_id)` 维护授权版本号，存 Redis，键 `authz:ver:{project_id}`。
  2. 授权/成员/密级变更时版本号 +1；检索前比对本地缓存版本，变化才重算数据集白名单。
  3. 缓存 TTL 固定 ≤ 300s，保证撤权 **5 分钟内**必然失效（满足 AC-03）。
- **后果**：避免每次请求都调用 RagFlow 建/查数据集，保住 P95 ≤ 3s。

---

## ADR-006 密级调整权限独立成函数

- **状态**：已定（2026-11-24）
- **决策**：新增 `material:classification:manage`（院长 `none` / 教师 `full` / 学生 `none`），不复用 `material:edit` 的 `limited` 级别。
- **理由**：PRD 材料分级表明确“教师可在项目内调整”；院长管审批不改稿，学生无入口。独立函数让前端菜单与后端 `can()` 继续同源，上调理由写入 `audit_log.detail` 留痕。
- **后果**：`contracts/permissions.json` 升至 `1.1.0`，甲需同步前端菜单开关；FR-05 不改表结构。

---

## ADR-007 解析状态机与降级口径

- **状态**：已定（2026-11-24）
- **状态迁移**：`uploaded --提交解析--> parsing --COMPLETED--> ready`；`parsing --FAILED/CANCEL--> failed`；`failed --reparse(第 3 次前)--> parsing`。`parsing` 时重复提交不再调用引擎，返回 `202 + engine_code=106`；`ready` 再解析返回 `40901`；`failed` 且重试≥3 返回 `40902`。
- **接口口径**：`GET /materials/{id}/parse-status` 用 `material:view`，`POST /materials/{id}/reparse` 复用 `material:upload` 并要求上传人/项目教师，越权统一 `404`。引擎不可用（含 108/109/超时）时轮询返回 `503 + 50301`，不把材料误标 `failed`；真正的 102/103/5xx 才落 `failed + parse_error`。
- **对外取值**：内部枚举 `READY` 对外统一输出 `searchable`（P0 前端口径），入参也只接受 `searchable`；`uploaded/parsing/failed` 不变。
- **重试上限**：`retry_count=3`，只统计人工重试；`progress` 由引擎实时值换算 0–100，不新增列。
- **后果**：只有 `ready` 文档可进入检索白名单；甲的上传接口需调用 `ingest_material`，前端轮询按 `parse_status/can_reparse` 驱动按钮。

---

## ADR-008 FR-14 问答初版边界（W3）

- **状态**：已定（2026-11-25，真实引擎冒烟通过）
- **检索范围**：W3 只做项目范围门槛，检索注入该项目全部三套数据集；密级白名单与引用二次校验留到 W4 FR-16。
- **回答链路**：先检索并对 `ready` 材料做无依据判定（固定输出“现有材料中没有相关依据。”，不调用 LLM）；有依据时用引擎 chat assistant 流式回答，SSE 顺序 `meta → delta → citation → done`，引擎故障发 `error`（50301）并落 `degraded=true`。
- **Citation 落库**：保存 `doc_id + chunk_no + snippet`（offset 引擎未给则为空）；W3 统一 `verified=false`，W5 起仅落库二次校验通过的片段并置 `verified=true`（见 ADR-010）。`chunk_no` 是本次检索内同文档顺序号，不是引擎全局 chunk 编号。
- **引擎约束**：RagFlow 创建 chat assistant 时要求绑定数据集都已有解析文件；空数据集会返回 `102 doesn't own parsed file`，因此检索用三套数据集、助手只绑定存在 `ready` 材料的数据集。
- **已知限制**：当前 `deepseek-v4-flash` 输出会带思考轨迹，W4 做提示词/模型收敛；回答流中断时保留已输出部分并标注“回答因知识服务异常中断”。

---

## ADR-009 问答检索改用文档级可见白名单

- **状态**：已定（2026-12-01，真实引擎三角色验收通过）；第 3 点与 `verified` 口径部分被 ADR-010 取代
- **背景**：ADR-003 的数据集白名单无法表达 restricted 的上传人归属；ADR-004 的“生成后剔除并重答”会让模型先看到越权片段，且多一次 LLM 调用；元数据条件还依赖标签写入正确性。
- **决策**：
  1. 授权事实源为平台 DB：检索前一次查出该项目 `parse_status=ready` 且带 `ragflow_doc_id` 的材料，按项目授权 ∩ 密级 ∩ 上传人归属计算文档级白名单；多角色逐文档取最严，全部服务端计算。
  2. 白名单为空时直接返回“现有材料中没有相关依据”，不调用引擎；非空时检索注入项目 `dataset_ids`（粗边界）与 `document_ids`（硬边界），引擎只能看到白名单内文档。
  3. 生成前二次校验：批量回查 DB 密级与授权，并强制 `document_id ∈ 白名单`；越权或非 ready 片段全部剔除，模型不会看到越权内容，因此不设“剔除后重答”，全被剔除时按无依据处理。
  4. 元数据标签继续写入引擎，作为防御纵深与回填依据，但不再作为问答权限的主判据；密级调整以 DB 为准即时生效。
- **后果**：ADR-003 的“按密级注入数据集白名单”和 ADR-004 的“剔除并重答”不再执行，存在性隐藏（`404 + 40400`）与服务端交集原则保持不变；每轮问答多一次按项目索引查询，`document_ids` 已在 RagFlow v1.0.0 实测可过滤，大项目需关注列表长度与 P95；撤权因每轮重算即时生效，ADR-005 的版本缓存不再承担检索正确性。

---

## ADR-010 W5 问答收尾与检索范围缓存

- **状态**：已定（2026-12-04）
- **背景**：契约要求“二次校验失败剔除并重答，最多 1 次”；ADR-009 当时未设重答且 `verified=false`。FR-18 要求撤权 5 分钟内失效，ADR-005 只 bump 版本却未读版本，也未缓存检索范围。
- **决策**：
  1. 二次校验失败（白名单外/库内缺失/空片段/密级不可见）触发一次重新检索与校验；仍失败则保留可回答部分并追加缺失说明；重复片段不计入失败。落库引用统一 `verified=true`（仅二次校验通过的片段才会落库）。
  2. 新增 `GET /messages/{message_id}/citations`，按会话可见性鉴权后返回引用列表。
  3. 检索范围缓存（方案 B）：键 `authz:scope:{project_id}:{user_id}`，值 `{v, roles, datasets, docs}`，TTL 取 `authz_cache_ttl_seconds`（300s）。命中要求版本号与角色集合均一致；未命中或 Redis 不可用一律回源 DB 重算，Redis 只做加速，不承担正确性。
  4. 版本 bump 统一在事务提交之后：角色调整、密级调整、数据集映射创建/自愈、材料上传/版本替换、解析转 `ready`。
- **后果**：撤权对角色变化即时生效（每请求从 DB 重载角色，缓存角色比对不命中）；密级/文档变化由版本号立即失效，极端情况下旧缓存存活不超过 300s。Redis 故障时问答仍可用，仅多一次 DB 计算。

---

## 附：PRD 四项待确认事项（W1 必须钉死）

| 事项 | 建议默认值 | 影响 | 负责人 | 截止 |
|---|---|---|---|---|
| RagFlow 版本与许可 | **已锁定 v1.0.0**（digest `ed8dff41…`） | 端点/字段/并发上限 | 乙 | ✅ W1 D1 |
| 统一身份与 SSO | 先本地账号 + JWT，预留 OAuth2 接入点 | 账号与角色同步方式 | 甲/乙 | W1 D1 |
| 三级密级口径 | 公开 / 项目内 / 受限；受限仅上传人与教师可见 | FR-05/16/19 全链路 | 院办确认 | W1 D2 |
| 智能体维护责任 | 教师维护、院级备案；平台只存 agent_id | 问答质量与发布流程 | 教师代表 | W1 D3 |
| 模型 provider（embedding/chat） | **已配置**：SiliconFlow `BAAI/bge-m3` + DeepSeek `deepseek-v4-flash` | FR-14/FR-16 问答与向量检索 | 乙 | ✅ |

> ⚠️ 待确认口径：院长对“受限”材料是否可见。PRD 角色表写院长“查看项目材料=完全”，但业务流程写“受限材料仅教师可见”。当前按**密级优先**处理：院长不可见受限材料内容（可看汇总与分析），需院办最终确认；若改为可见，只调整一处策略，不改表结构。
