# 项目团队智能化知识库平台 · 前端

W1 交付范围：**脚手架 + 登录/JWT + 三角色 + permissions.json + can() 策略层 + FR-01 立项审批**，并预留与乙（后端）的完整对接面。

技术栈：Vue 3.5 + TypeScript + Vite 6 + Element Plus + Pinia + Vue Router 4 + Axios。

## 快速开始

```bash
cd frontend
npm install          # 或 pnpm install
npm run dev          # 打开 http://localhost:5173
```

> 用 pnpm 的话，装完先跑一次 `pnpm approve-builds` 并勾上 `esbuild`、`vue-demi`（pnpm 10+ 默认不跑依赖的构建脚本）。用 npm 不用管。

默认走 **mock 模式**，不启动后端也能跑通全部页面。

### 改完代码必跑：`npm run check`

**这是唯一的门禁命令。** 每次改完代码（哪怕只改一行样式）都跑它，全绿再提交：

```bash
npm run check
```

它按顺序做 6 件事，任何一步失败都会中止：

| 步骤 | 检查什么 | 失败通常意味着 |
|---|---|---|
| `vue-tsc --noEmit` | 类型 + **契约漂移断言** | 手写类型与 `openapi.yaml` 不一致，或改坏了类型 |
| `verify-contract` | 契约码→内部码、分页、id、枚举、DTO 适配（6 条） | 适配层翻译规则错了 |
| `verify:w1` | 登录/权限/立项审批（7 条） | 权限策略或流程被改坏 |
| `verify:w2` | 材料库/密级/版本（6 条） | 密级规则或解析状态机被改坏 |
| `verify:w3` | 任务清单/解析重试/问答引用（5 条） | W3 功能或引用裁剪被改坏 |
| `vite build` | 生产构建 | 动态导入路径错、循环依赖 |

当前基线（2026-11-27）：**24 条断言全绿，构建 6.7s**。

> 想单独跑某一套：`npm run verify:w1` / `verify:w2` / `verify:w3` / `verify:contract`。
> `verify:sse` 需要先 `npm run qa:stub` 起本地桩，所以不在 `check` 里。

### 已验证状态

- `npm run check`：**24 条断言全绿**（契约 6 + W1 7 + W2 6 + W3 5），构建通过
- `npm run verify:sse`：4 条流式协议断言（需本地 SSE 桩）
- `npm run gen:api`：契约（v1.0.0，37 个路径）生成 `src/types/api.generated.ts`（2500+ 行）
- `npm run dev`：所有页面模块按需编译返回 200

> 注意：mock 数据在浏览器内存里，**刷新页面会回到种子状态**（改了、审批了都会重置）。这是有意的，方便答辩前反复演示同一套流程。

### 演示账号（mock，密码均为 `123456`）

| 账号 | 角色 | 能做什么 |
|---|---|---|
| `principal` | 院长 | 看全院项目、审批立项、看审计（W5） |
| `teacher` | 教师 | 发起立项、提交审批、看自己参与的项目 |
| `student` | 学生/项目成员 | 发起立项（受限，需教师确认）、看自己参与的项目 |

登录页有三个"一键填充"按钮，就是为了答辩时快速切换三个身份 —— AC-01（三角色差异化）现场演示靠它。

### 开发期快捷登录（省掉手点登录）

任意地址后面加 `?as=<账号>`，启动时会自动以该账号登录（**仅 DEV 构建**，正式包不生效）：

```
http://localhost:5173/materials?as=teacher      # 直接看教师的材料库
http://localhost:5173/approvals?as=principal   # 直接看院长审批
```

改界面时不用每次都登录一遍；做角色对照时也方便左右两个窗口对比。

## 与乙的对接（重点）

前端**只有一个 HTTP 出口**：`src/api/http.ts`。切换真实后端只改 `.env.development`：

```ini
VITE_USE_MOCK=false
VITE_API_BASE=/api/v1            # 契约 v1.0.0 的 base
VITE_PROXY_TARGET=http://127.0.0.1:8000
```

> ⚠️ **当前处于契约迁移中间态**：契约已换成乙维护的 v1.0.0（37 个路径），传输层与适配层已迁完，
> 但 `api/*.ts` 与 `mock/*` 仍在用旧路径与旧结构。**所以现在把 `VITE_USE_MOCK` 改成 false 会全部 404**。
> 进度与待确认项见 [docs/契约对照表-甲vs乙.md](docs/契约对照表-甲vs乙.md) 与
> [docs/给乙的9个确认项.md](docs/给乙的9个确认项.md)。

对接面分四层：

| 层 | 文件 | 作用 |
|---|---|---|
| 契约 | `docs/openapi.yaml` | **由乙维护**（v1.0.0，37 路径，base `/api/v1`），我们只消费 |
| 约定 | `docs/ERROR-CODES.md` | 内部码 1001~1012；后端 5 位码在 `http.ts` 里翻译，不透传到页面 |
| 适配 | `src/api/adapters.ts` + `src/api/endpoints.ts` | DTO 翻译（整数 id↔字符串、`active`↔`approved`、`items`↔`list`）与 37 个路径构造器 |
| 兜底 | `src/api/mock/*` | axios adapter 实现的假服务端，行为与内部类型一致 |

**契约是编译期约束，不是文档**：`src/types/contract.check.ts` 断言"契约里我们依赖的字段仍然存在"
（信封、分页、User、Task、Material、Citation 等）。乙把字段改名或删掉，`npm run typecheck` 立刻报错。

其余交接材料：

- `docs/给乙的接口清单.md` —— 按优先级排的接口清单 + 每条验收标准
- `docs/ragflow-integration.md` —— 引擎侧 6 类接口的**实测**字段与 4 个坑
- `docs/backend-handoff.md` —— 早期交接清单（部分内容已被上面两份取代）

## 目录结构

```
src/
├── api/
│   ├── http.ts          # axios 实例：令牌注入、信封解包、5 位码→内部码、401 跳转
│   ├── endpoints.ts     # 契约 37 个路径的构造器（改路径只改这里）
│   ├── adapters.ts      # DTO 适配层：整数 id↔字符串、枚举、分页、嵌套字段展开
│   ├── sse.ts           # SSE 帧解析（纯函数，可在 Node 里直接测）
│   ├── qa.ts            # 流式问答客户端（fetch + ReadableStream）
│   ├── auth.ts          # 登录 / me / 登出
│   ├── project.ts       # 项目列表 / 详情 / 创建 / 修改 / 提交 / 审批 / 任务
│   ├── material.ts      # 材料列表 / 详情 / 上传（multipart）/ 追加版本 / 解析重试
│   ├── token.ts         # 令牌存取（localStorage）
│   └── mock/            # mock adapter + 数据种子 + handlers（假服务端）
├── policy/              # 同下
├── auth/providers.ts    # 登录方式抽象（账号密码 / SSO 预留）
├── router/index.ts      # 路由 + 登录守卫 + 动作权限守卫 + 标题
├── stores/auth.ts       # 登录态（token + user）
├── layouts/DefaultLayout.vue  # 侧边菜单（按权限过滤）+ 顶栏（返回/主页/面包屑）
├── views/
│   ├── login/           # 登录
│   ├── dashboard/       # 工作台（统计卡可点、按角色给提示）
│   ├── project/         # 列表 / 立项表单 / 详情（含任务清单）/ 审批
│   ├── material/        # 材料库：上传、密级校验、解析轮询与重试、版本
│   ├── qa/              # 智能问答（真 SSE 流式 + 引用卡片 + 按角色裁剪）
│   ├── ComingSoonView.vue     # W5 模块占位
│   └── error/           # 403 / 404
├── types/               # 类型四件套
│   ├── api.generated.ts # 由契约生成（npm run gen:api，禁止手改）
│   ├── contract.check.ts# 编译期断言：契约里我们依赖的字段必须仍在
│   ├── common.ts        # 信封、内部错误码、5 位码映射、分页、id 转换
│   ├── auth.ts / project.ts / material.ts / router.d.ts
└── styles/index.css     # 设计令牌（浅色暖调）+ 基础样式

scripts/
├── verify-contract.mjs  # 契约适配层（6 条）
├── verify-w1/w2/w3.mjs  # 三周业务验收（7 + 6 + 5 条）
├── verify-qa-sse.mjs    # SSE 协议（4 条，需桩）
├── qa-sse-stub.mjs      # 本地 SSE 桩（8787）
└── clean-cache.mjs      # 清 Vite 缓存
```

## 权限怎么用（三条）

```ts
import { can, canFull, isLimited, grantOf } from '@/policy/can'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
can(auth.user, 'project:create')        // 有没有入口
canFull(auth.user, 'project:approve')   // 是否"完全"
isLimited(auth.user, 'project:create')  // 是否"受限"（学生发起立项就是受限）
grantOf(auth.user, 'material:edit')     // 'none' | 'limited' | 'full'
```

模板里用指令：

```html
<el-button v-can="'project:create'">新建立项</el-button>
<el-button v-can.disable="'project:approve'">审批</el-button>
```

路由级：在 `meta.action` 写动作名，守卫会自动拦到 `/403`。

### 多角色取严

`permissions.json` 里 `multiRoleStrategy: "strictest"`：一人多角色时**取更严的一方**（PRD 2.2）。
副作用要提前知道：一个同时是「院长 + 教师」的账号，会**因为教师没有审批权而无法审批**。
这在 PRD 里是明文规定的，但如果院办确认"院长兼教师应保留审批权"，就把它改成 `"widest"` —— 只改这一个字段，全站行为一致。

## W1 验收

### 一条命令（推荐，每次改动后都跑）

```bash
npm run check                # ★ 全部门禁：类型 + 契约 + W1/W2/W3 + 构建
npm run verify:w1            # 只跑 W1 的 7 条，PASS/FAIL，退出码可直接挂 CI
npm run verify:w1:report     # 同时落一份 w1-report.json 当验收证据
```

覆盖的 7 条（全部自动断言）：

| 编号 | 检查 | 断言要点 |
|---|---|---|
| C1 | 三角色登录 + 菜单/权限差异 | 菜单项数 **8 / 6 / 5** 且三者互不相同；学生无审批权、无提交权 |
| C2 | 教师建立项 → 提交 | `draft → pending`，编号格式 `XY-YYYY-NNN`，`submittedAt` 落库 |
| C3 | 院长待审批 + 驳回校验 | 待审批列表含该条；**空意见驳回被 1001 拦**；驳回人记录正确 |
| C4 | 驳回 → 编辑 → 再提交 → 通过 | 完整状态机；已立项再提交被 `1007` 拦 |
| C5 | 越权探测 | 未登录 `1003` / 无角色权 `1004` / 不可见 `1005`；院长全院可见 |
| C6 | 学生立项卡点（ADR-003） | 无导师 `1001` → 学生提交 `1004` → 非成员 `1005` → 院长 `1004` → 导师提交 `pending` → 院长 `approved` |
| C7 | 路由守卫（纯函数） | 11 条准入断言：公开页放行 / 未登录跳登录 / 令牌过期跳登录 / 各角色 403 与放行 |

脚本的设计是**一套断言、两种传输**：

```bash
npm run verify:w1                                            # 默认 inproc：进程内加载同源 mock handlers
node scripts/verify-w1.mjs --target=http --base=http://127.0.0.1:8000/api
                                                             # 黑盒打乙的真实后端（W7 复用 AC-01/AC-03 用这个）
```

inproc 模式会真的用 esbuild 把 `src/api/mock/handlers.ts` 打包进来跑，**不是复制一份逻辑**——所以它验证的就是浏览器里那颗 mock 内核。

### 只剩 1 项要人眼

- [ ] 三个账号登录后，左侧菜单的**渲染效果**与视觉走查（数字已由 C1 断言，这里只看好不好看）

> 原"学生访问 `/approvals` 被拦到 403"曾经只能手点。把守卫抽成纯函数 `policy/guard.ts` 之后，它变成了 C7 的 11 条断言之一——**授权相关的验收已 100% 自动化**。

其余人工确认：用 `student` 建一个项目 → 退出 → 用 `teacher2`（陈静）登录，列表里能看到它且带「提交审批」；换 `teacher`（李文博）登录，列表里没有它。

### W2 验收：材料库

```bash
npm run verify:w2            # 6 条检查（含 4.5s 解析等待）
npm run verify:w2:report     # 落 w2-report.json
```

| 编号 | 检查 | 断言要点 |
|---|---|---|
| C1 | 上传 → 类型定默认密级 → 解析状态机 | `process` 落到 `restricted`；`parsing` 出现在列表；4s 后变 `searchable` 并写 `ragflowDocId` |
| C2 | 未定级不得入库 | 不传 `classification` → `1001`，且提示指向密级 |
| C3 | 放宽密级的双闸门 | 学生放宽 `1004`；教师放宽无理由 `1001`；带理由通过并留痕；**收紧不需要理由** |
| C4 | 受限材料可见性（AC-02 雏形） | 教师可见；同项目学生 `1005` 且列表不含；非项目教师 `1005`；院长可见 |
| C5 | 追加版本（FR-08） | v1→v2；`isCurrent` 只在 v2；解析状态回退 `parsing` 且清空 docId |
| C6 | 文件校验 | 无文件 / 空文件 / `.exe` / 21MB → 全部 `1012` |

手动看一眼（脚本测不了 DOM）：`student` 登录 → 材料库 → 只看得到 2 份非受限 + 自己那 1 份受限周报；换 `teacher` 能看到全部 3 份含受限纪要。

### W3 验收：任务 / 重试 / 问答引用

```bash
npm run verify:w3            # 5 条检查
```

| 编号 | 检查 | 断言要点 |
|---|---|---|
| C1 | 任务清单 | 列表 ≥3 条；缺标题 `1001`；新建为 `todo` 且责任人是当前用户；切 `doing` 后重新拉取可见 |
| C2 | 解析状态与重试 | `parse-status` 字段齐全；已 `searchable` 再重试 `1001`；幽灵 id `1005` |
| C3 | 问答链路 | 建会话 → 空历史 → 空问题 `1001` → 提问返回答案与引用 → 历史 2 条且顺序 user→assistant |
| C4 | **引用按角色裁剪**（AC-01 雏形） | 学生引用的每一份材料本人都有权访问；教师的受限引用里至少 1 条学生访问不到 |
| C5 | 问答越权面 | 不可见项目建会话 `1005`；会话不存在 `1005`；幽灵项目提问 `1005` |

## 常见改动

| 想做什么 | 改哪里 |
|---|---|
| 加一个页面 | `views/` 建组件 → `router/index.ts` 加路由（写 `meta.action`）→ `permissions.json` 的 `menus` 加菜单项 |
| 加一个动作权限 | `permissions.json` 的 `actions` 加一行（三种角色各给 `none/limited/full`） |
| 加一个接口 | `docs/openapi.yaml` 加路径 → `src/api/xxx.ts` 加函数 → `src/api/mock/handlers.ts` 加 handler |
| 改错误码 | 先改 `docs/ERROR-CODES.md` → `src/types/common.ts` → mock 里对应返回 |

## 命令

```bash
npm run dev            # 开发（mock 模式）
npm run check          # ★ 改完代码必跑：类型 + 契约 + W1/W2/W3 验收 + 构建
npm run verify:all     # 只跑验收：契约 6 + W1 7 + W2 6 + W3 5
npm run verify:contract# 契约适配层（5 位码 / 分页 / id / 枚举 / DTO）
npm run verify:w1      # 立项审批与权限（7 条）
npm run verify:w2      # 材料库与密级（6 条，含 4.5s 解析等待）
npm run verify:w3      # 任务清单 / 解析重试 / 问答引用（5 条）
npm run verify:sse     # 流式问答协议（需先跑 npm run qa:stub）
npm run verify:p0      # ★ 打真后端的契约冒烟（乙交付当天用它，10 分钟出结论）
npm run qa:stub        # 本地 SSE 桩（8787），问答页 mock 模式会连它
npm run gen:api        # 改了 docs/openapi.yaml 后重新生成类型
npm run typecheck      # 只做类型 + 契约漂移检查
npm run build          # 类型检查 + 生产构建
npm run dev:clean      # 清 Vite 缓存后启动（"改了没反应"时用）
npm run clean          # 只清缓存（node_modules/.vite、dist）
npm run preview        # 预览构建产物
```

### 对真后端验收：`npm run verify:p0`

`verify:w1/w2/w3` 测的是 mock 的内部形状；要判断**乙的实现对不对**，用这个：

```bash
# 乙的后端起在 8000 时
npm run verify:p0

# 换端口 / 换账号
node scripts/verify-p0.mjs --base=http://127.0.0.1:8002/api/v1 --account=teacher --password='Passw0rd!'
```

它只验 P0 那 6 个接口 + 信封 + 字段类型 + 错误语义：

| 编号 | 检查 | 关键断言 |
|---|---|---|
| C0 | 登录与身份 | `/auth/me` 的 `id` 是**整数**、`roles` 非空、信封有 `request_id` |
| C1 | 项目列表 | `data.items` 是数组、`page_size` 存在（不是 `size`）、`owner` 是 `{id,name}` |
| C2 | 创建项目 | 返回整数 id |
| C3 | 项目详情 | 含 `description` / `goals` |
| C4 | 审批 | 空意见驳回 → 参数错误；教师审批 → 无权 |
| C5 | 材料列表 | `items` + `parse_status` + `uploader{id,name}` |
| C6 | 上传材料 | multipart 成功，`parse_status ∈ uploaded/parsing/searchable` |
| C7 | 错误语义 | 不存在的项目 → `40400`；未登录 → 401 |

**依赖前置数据的检查（C3–C6、C7a）在没有项目时会标 `SKIP`，不算通过**——避免"接口没实现也显示全绿"的假阳性。

### 两个排查常识
| 现象 | 原因 | 处理 |
|---|---|---|
| 红色浮层 `[vue/compiler-sfc] Unexpected token`，但 `typecheck` 通过 | Vite 缓存里有坏中间产物 | `npm run dev:clean` 后 **Ctrl+F5** |
| 改了样式/代码但页面没变化 | 同上，CSS HMR 会累积旧 `<style>` | 同上 |

判断是不是真代码问题，看一条命令就够：`npm run typecheck`。它过了，多半是缓存或浏览器。

## 已知边界（W1 有意不做）

- 没有单元测试（两人团队把时间放在验收脚本上：`npm run verify:w1` 就是 W1 的回归测试，W7 会扩成 AC-01/AC-03）；
- 没有设计稿/响应式细节，只保证 1366×768 可用（NFR-06）；
- 学生发起立项的卡点已按 [docs/decisions.md](docs/decisions.md) 的 ADR-003 落地（学生不能提交，由指导教师提交），不再有待办。
