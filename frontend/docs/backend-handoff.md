# 前端交接说明（给乙：后端同学）

> 你只需要按 `docs/openapi.yaml` 实现接口，前端**不需要你确认任何页面细节**。
> 我这边全用 mock 在跑，你把接口做出来，我改一个开关就切过去。

## 1. 切换方式（你落地后我需要做的唯一一件事）

`.env.development`：

```ini
VITE_USE_MOCK=false
VITE_PROXY_TARGET=http://127.0.0.1:8000   # 你的服务地址
```

前端所有请求都走 `src/api/http.ts` 这一个出口，`baseURL` 是 `/api`，vite 会把 `/api/*` 代理到 `VITE_PROXY_TARGET`。
页面代码一行都不用改。

> 生产部署时用 nginx 反代 `/api`，并给前端加 `try_files $uri $uri/ /index.html;`（history 路由需要）。

## 2. 你要实现的 11 个端点（W1 全部在此）

| # | 方法 | 路径 | 权限 | 要点 |
|---|---|---|---|---|
| 1 | POST | `/api/auth/login` | 公开 | 校验账号密码，返回 `{ token, user }` |
| 2 | GET | `/api/auth/me` | 登录 | 刷新页面靠它恢复登录态 |
| 3 | POST | `/api/auth/logout` | 登录 | 无状态实现可直接返回成功 |
| 4 | GET | `/api/teachers` | 登录 | 教师列表（学生发起立项选指导教师用），返回 `User[]` |
| 5 | GET | `/api/projects` | 登录 | **按可见性过滤**（院长全院 / 其余只看 member_ids 含本人），支持 keyword/status/stage/分页 |
| 6 | GET | `/api/projects/pending` | 仅院长 | 非院长返回 `1004` |
| 7 | POST | `/api/projects` | 教师/学生 | 院长返回 `1004`；创建为 `draft`；**学生必须带 `mentorId`**，否则 `1001` |
| 8 | GET | `/api/projects/{id}` | 登录 | 不可见 → `1005`（不是 1004） |
| 9 | PUT | `/api/projects/{id}` | 仅负责人 | 状态不是 `draft`/`rejected` → `1007` |
| 10 | POST | `/api/projects/{id}/submit` | 见下方 ADR-003 | `draft`/`rejected` → `pending`；重复提交 → `1007` |
| 11 | POST | `/api/projects/{id}/approve` | 仅院长 | `pending` → `approved`/`rejected`；驳回必须带 `comment`，否则 `1001` |

### 第 10 条的特殊规则（ADR-003，最容易写错）

**学生不能自己提交审批**，由指导教师提交：

```
owner 是教师 → 只有 owner 本人能 submit
owner 是学生 → 只有 project.mentor_id 那个教师能 submit
其他人       → 不可见 1005（不是成员）；可见但无提交权 → 1004
```

判定顺序必须是：**先可见性（1005）→ 再状态机（1007）→ 再提交权（1004）**。
顺序反了会把"这个项目存在"泄露给无权的人。

### 材料库（W2，和 W1 一起实现）

| 方法 | 路径 | 权限 | 要点 |
|---|---|---|---|
| GET | `/api/materials` | 登录 | 可见性：院长全部 / 教师本项目含受限 / 学生仅「非受限 + 本人上传的受限」；支持 projectId、type、classification、parseStatus、keyword、分页 |
| POST | `/api/materials` | 教师/学生 | **multipart/form-data**：`projectId`、`type`、`classification`、`title`?、`reason`?、`file` |
| GET | `/api/materials/{id}` | 登录 | 不可见 → `1005`；返回 `versions` |
| POST | `/api/materials/{id}/versions` | 提交人或教师 | multipart，只有 `file`；版本 +1、解析重跑、清空 `ragflow_doc_id` |

**上传校验顺序（不能换，换了错误码含义就变了）**：

```
1. 项目可见性               → 1005
2. type 合法                → 1001
3. classification 必填      → 1001   ← "未定级不得入库"
4. 文件：存在/非空/≤20MB/扩展名 → 1012
5. 放宽密级：仅教师 1004，且必须带 reason 1001
6. 通过 → parse_status=parsing；解析成功置 searchable 并写 ragflow_doc_id
```

类型 → 默认密级（放宽/收紧都按这个基准判断）：`requirement=project`、`meeting=project`、`process=restricted`、`result=public`。
只有**放宽**（比默认更开放）需要理由与教师身份；**收紧**（比默认更严）谁都能做、不需要理由。

> Material 的字段见 `openapi.yaml` 的 `Material` schema；前端对应类型在 `src/types/material.ts`，两者由 `contract.check.ts` 双向校验。

## 3. 字段对齐（照抄即可）

```ts
// 统一信封
{ code: number, message: string, data: T, traceId?: string }

// User
{ id: string, name: string, account: string, roles: ('principal'|'teacher'|'student')[], title?: string }

// Project
{
  id: string, name: string, code?: string, background: string, goal: string,
  stage: 'initiation'|'materials'|'analysis'|'closing',
  status: 'draft'|'pending'|'approved'|'rejected'|'archived',
  ownerId: string, ownerName: string,
  mentorId?: string, mentorName?: string,   // 学生发起的项目必有值
  memberIds: string[], memberNames: string[],
  milestones: { id?: string, title: string, dueDate: 'YYYY-MM-DD', status?: 'todo'|'doing'|'done'|'overdue' }[],
  createdAt: ISO8601, submittedAt?: ISO8601,
  approval: { status: 'none'|'pending'|'approved'|'rejected', comment?, reviewerName?, reviewedAt? },
  history: { at: ISO8601, action: string, actorName: string, comment?: string }[]
}
```

几个容易踩的点：

- 时间统一 **ISO8601 字符串**（`2026-11-18T02:30:00.000Z`），前端用 dayjs 格式化，不要返回时间戳数字。
- `milestones[].dueDate` 是**日期字符串** `YYYY-MM-DD`，不是时间。
- 列表接口返回 `{ list, total, page, size }`，`list` 不要叫 `records` / `items`。
- 枚举值用小写英文，不要返回中文（中文在前端 `PROJECT_STATUS_META` 里映射）。

## 4. 状态机（服务端必须挡）

```
draft ──submit──> pending ──approve──> approved ──archive(W6)──> archived
  ▲                  │
  │                  └──reject──> rejected
  └─────────submit───────────────┘
```

- 非法流转一律 `1007`，并说明当前状态。
- 只有**负责人**能 submit，只有**院长**能 approve。
- 学生发起的立项：`student` 角色的 `project:create` 是"受限"，W1 可以先按"直接进 pending"实现，但要在 `history` 里记一条"学生发起，待指导教师确认"；具体卡点我们第 2 周再对齐，**先别为它加额外状态**。

## 5. 越权规则（W1 只需前两条，密级在 W2 加）

1. **项目隔离**：不属于该项目 → `1005`。
2. **角色动作**：角色不允许 → `1004`。
3. **密级过滤**（W2 起）：在检索范围里做，前端不参与。

> 提醒：前端 `can()` 只是**界面可见性**，绝不能当安全边界。每个接口都要自己判一遍。

## 6. 联调排错顺序

1. 前端 `VITE_USE_MOCK=false` 后打开页面，看 Network 里 `/api/auth/me` 是否 200。
2. 如果所有请求都 401：检查 `Authorization` 是否带 `Bearer `（注意有个空格）。
3. 如果页面空白但接口 200：多半是信封没套（`data` 里少了 `code`）——前端会把裸对象直接返回，但 `data` 解不出来就会渲染空。
4. 看到 `1005` 但项目确实存在：检查 `member_ids` 是否包含当前用户 id。

## 7. 契约变更流程

改字段前，先在 `docs/openapi.yaml` 里改，再改 `docs/ERROR-CODES.md`（如果涉及码），然后 `@` 我，我同步改 `src/types/*.ts` 与 mock。
**不要先改代码再通知**——我这边 mock 和数据种子会立刻对不上，页面当场白屏。
