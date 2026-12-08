# RagFlow v1.0.0 集成说明（给乙 · W3 对接依据）

> 依据：本机部署的 `infiniflow/ragflow:v1.0.0` + 该版本源码自带 `docs/references/http_api_reference.md`（240 KB）。
> 不是按 PRD 猜的，也不是按 0.x 的记忆写的 —— 每一条路径都能在这份文档里对上行号。

## 0. 部署事实

| 项 | 值 |
|---|---|
| 版本 | v1.0.0（镜像 tag 与容器内 `/ragflow/VERSION` 一致） |
| API base | `http://127.0.0.1:9380`，**所有路径前缀是 `/api/v1`**（写 `/v1` 一律 404） |
| 健康探针 | `GET /api/v1/system/version`（200）、`GET /api/v1/system/healthz` |
| 鉴权 | `Authorization: Bearer <API_KEY>`，Key 在 Web UI（http://localhost:8090）右上角生成 |
| Web UI | http://localhost:8090 |

## 1. 三处和 PRD 不一致的地方（**必须先改文档**）

| # | PRD 的说法 | v1.0.0 的实际情况 | 影响 |
|---|---|---|---|
| 1 | 错误码「108 权限错误、109 认证错误、106 任务仍在执行」 | 本节错误码表只有 **100 / 101 / 102 / 103 / 105 / 106 / 109 / 401**，**没有 108**（代码里 `106 = Operation still running`、`109 = Authentication error`、`102 = Invalid or missing data`） | 我们的 `ERROR-CODES.md` 里那条「108 → 1009」要改成 102/103 兜底 |
| 2 | 「上传即触发解析」 | v1.0.0 把**上传**和**解析**拆成两步：`POST /datasets/{id}/documents` 只上传；解析要另调 `POST /api/v1/documents/ingest` | 解析状态机要把"已上传未解析"当成独立状态，不能靠上传成功就以为在解析 |
| 3 | 「引用要存 chunk 序号/偏移」 | 引擎给的**不是字符 offset**，而是 `positions: [[page, x0, x1, top, bottom]]` —— **页码 + 包围盒**，且纯文本类文件可能为空数组 | `citation` 表要存 `page_no` + `positions`(JSON)，而不是 `offset_start/offset_end` |

## 2. 响应包络：注意 `code` 语义

```json
// 成功
{ "code": 0, "data": { ... } }
// 失败
{ "code": 102, "message": "`dataset_ids` is required." }
```

- **`code: 0` 才是成功**，不是 200，也不是 `true`。
- HTTP 状态码可能是 200 而 `code` 非 0 —— 必须两个都判断（这正是我们 `ERROR-CODES.md` 里「HTTP + 业务码双校验」那条的现实依据）。
- 引擎侧错误码表（完整）：

| code | 含义 | 映射到平台 |
|---|---|---|
| 0 | 成功 | — |
| 100 | Exception error | 1011 |
| 101 | Invalid request argument | 1001 |
| 102 | Invalid or missing data | 1001 / 1005（视上下文） |
| 103 | Operation error | 1011 |
| 105 | Connection error | 1010（引擎不可用） |
| **106** | **Operation still running** | **1006（调用方轮询，不重复提交）** |
| **109** | **Authentication error** | **1008** |
| 401 | Unauthorized（HTTP 层） | 1008 |

> 没有 108。平台侧原计划的 1009（引擎权限错误）暂时用不上，保留定义但不要指望引擎会返回它。

## 3. 六类接口（v1.0.0 实际路径）

### 3.1 数据集管理

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/datasets` | 创建。Body：`name`、`language`、`parse_type`、`parser_id`（基本示例用 `parse_type:1` + `parser_id:"general"`）；可选 `embedding_model`、`permission`、`parser_config` |
| GET | `/api/v1/datasets` | 列表（分页参数 `page`/`page_size`） |
| PUT | `/api/v1/datasets/{dataset_id}` | 更新 |
| DELETE | `/api/v1/datasets` | 批量删除（body 传 `ids`） |

**我们的用法**：一个项目建 3 个数据集（`public` / `project` / `restricted`），命名固定为
`{项目编号}-{密级}`，例如 `XY-2026-001-restricted`，创建后把 `dataset_id` 写进 `dataset_map`。

### 3.2 文档上传

`POST /api/v1/datasets/{dataset_id}/documents`（`Content-Type: multipart/form-data`）

- `type=local`（默认）→ 表单一到多个 `file` 字段
- `type=web` → `name` + `url`
- `type=empty` → JSON `{name}`

响应里带引擎侧文档 id（**要保存到 `material.ragflow_doc_id`**，对接约定 3 的"异步一致"就靠它）。

### 3.3 触发解析（v1.0.0 新增，最容易漏）

`POST /api/v1/documents/ingest`

> ⚠️ 这一条的**请求体字段我还没实跑验证**（等你给 API Key，我用真实文档跑一遍再补）。文档里它属于 "Ingest documents" 一节，位于 `docs/references/http_api_reference.md` 第 1645 行附近。

### 3.4 解析状态

`GET /api/v1/datasets/{dataset_id}/documents` → 每条文档带：

- `run`：`UNSTART` / `RUNNING` / `DONE` / `FAIL`（文档示例里出现过 `UNSTART`、`DONE`）
- `progress`：`0.0` ~ `1.0`
- 文档 id、名称、大小等

**映射到我们的 `parse_status`**：

| 引擎 | 平台 |
|---|---|
| 刚上传、未 ingest | `uploading` |
| `UNSTART` / `RUNNING` | `parsing` |
| `DONE` | `searchable` |
| `FAIL` | `failed`（把引擎 message 存 `parse_error`） |

### 3.5 检索

`POST /api/v1/retrieval`

```json
{
  "question": "验收标准是什么",
  "dataset_ids": ["ds_a", "ds_b"],
  "document_ids": [],
  "page": 1,
  "page_size": 30,
  "similarity_threshold": 0.2,
  "vector_similarity_weight": 0.3,
  "top_k": 1024,
  "keyword": false,
  "highlight": true
}
```

**响应（这就是引用溯源的原始数据）**：

```json
{
  "code": 0,
  "data": {
    "chunks": [{
      "content": "……原文片段……",
      "content_ltks": "……",
      "document_id": "5c5999ec7be811ef9cab0242ac120005",
      "document_keyword": "1.txt",
      "highlight": "<em>ragflow</em> content",
      "id": "d78435d142bd5cf6704da62c778795c5",
      "image_id": "",
      "important_keywords": [""],
      "tag_kwd": [],
      "dataset_id": "c7ee74067a2c11efb21c0242ac120006",
      "positions": [""],
      "similarity": 0.9669,
      "term_similarity": 1.0,
      "vector_similarity": 0.8898
    }],
    "doc_aggs": [{ "count": 1, "doc_id": "5c59...", "doc_name": "1.txt" }],
    "total": 1
  }
}
```

### 3.6 问答

| 方法 | 路径 | 场景 |
|---|---|---|
| POST | `/api/v1/chat/completions` | 直接问答（v1.0.0 支持不预先建 chat） |
| POST | `/api/v1/chats/{chat_id}/completions` | 绑定既有 chat 助手 |
| POST | `/api/v1/agents/chat/completions` | 按项目配置的智能体运行 |
| POST | `/api/v1/agents/{agent_id}/completions` | 指定 agent |

**流式返回里引用的形状（关键）**：

```json
"choices": [{
  "delta": {
    "content": "",
    "reference": {
      "chunks": {
        "20": {
          "id": "4b8935ac0a22deb1",
          "content": "```cd /usr/ports/editors/neovim/…```",
          "document_id": "4bdd2ff65e1511f0907f09f583941b45",
          "document_name": "INSTALL22.md",
          "document_metadata": { "author": "bob", "year": "2023" },
          "dataset_id": "456ce60c…",
          "image_id": "",
          "positions": [[12, 11, 11, 11, 11]],
          "url": null,
          "similarity": 0.5697,
          "vector_similarity": 0.7324,
          "term_similarity": 0.5000,
          "doc_type": ""
        }
      },
      "doc_aggs": { "INSTALL22.md": { "doc_name": "INSTALL22.md", "doc_id": "4bdd…", "count": 3 } }
    }
  }
}]
```

注意两点：
1. `reference.chunks` 在**流式响应里是对象**（key 是序号字符串 `"20"`），在**非流式响应里是数组**。解析时两种都要兼容。
2. `positions[0] = [page, x0, x1, top, bottom]` → `page` 是**从 1 开始的页码**（示例里 12 = 第 12 页）。

## 4. 引用三件套怎么落到我们的表（**必须改表**）

原设计（`citation` 表）：
```
chunk_no, offset_start, offset_end, snippet
```
按 v1.0.0 实际字段改成：
```
chunk_no      -- reference.chunks 的 key（"20"）或数组下标
page_no       -- positions[0][0]，纯文本可能为 NULL
positions     -- positions 原始 JSON（[[page,x0,x1,top,bottom]]），用于画出高亮框
snippet       -- content（或 highlight，取决于是否开启 highlight）
document_id   -- 引擎文档 id（和 material.ragflow_doc_id 对应）
```

对应 SQL（**建议在导入前一起改**，现在库还没建，改起来零成本）：

```sql
ALTER TABLE `citation`
  ADD COLUMN `page_no`   INT  NULL COMMENT '页码，取自 positions[0][0]；纯文本可能为空' AFTER `chunk_no`,
  ADD COLUMN `positions` JSON NULL COMMENT '引擎返回的 positions 原文，用于原文高亮定位' AFTER `page_no`;
-- offset_start / offset_end 保留但不再写入（引擎不提供字符偏移）
```

> 验收第 4 条「任意结论可点开定位原文」的判定要相应调整：**定位到"文档 + 页码 + 高亮框"**，而不是"字符区间"。这条要写进 `03_checks.sql` 和验收用例。

## 5. 联调检查清单（乙拿到 Key 后按顺序跑）

```powershell
$K = "<API_KEY>"; $B = "http://127.0.0.1:9380/api/v1"

# 1. 服务活着
curl.exe -s -H "Authorization: Bearer $K" "$B/system/version"

# 2. 建数据集（一个项目三个密级）
curl.exe -s -X POST "$B/datasets" -H "Authorization: Bearer $K" -H "Content-Type: application/json" `
  -d '{\"name\":\"XY-2026-001-restricted\",\"language\":\"Chinese\",\"parse_type\":1,\"parser_id\":\"general\"}'

# 3. 传文档
curl.exe -s -X POST "$B/datasets/<DATASET_ID>/documents" -H "Authorization: Bearer $K" -F "file=@test.pdf"

# 4. 触发解析（字段待验证）
curl.exe -s -X POST "$B/documents/ingest" -H "Authorization: Bearer $K" -H "Content-Type: application/json" -d '{...}'

# 5. 看解析状态
curl.exe -s -H "Authorization: Bearer $K" "$B/datasets/<DATASET_ID>/documents"

# 6. 检索（拿到 chunks 与 positions）
curl.exe -s -X POST "$B/retrieval" -H "Authorization: Bearer $K" -H "Content-Type: application/json" `
  -d '{\"question\":\"验收标准\",\"dataset_ids\":[\"<DATASET_ID>\"],\"page_size\":5}'
```

## 6. 实测记录（2026-11-23，用真实 API Key 跑过）

### 6.1 建数据集 ✅

`POST /api/v1/datasets`，body `{"name":"XY-2026-003-restricted","language":"Chinese","parse_type":1,"parser_id":"general"}` → `code:0`，返回完整数据集对象，含 `id`、`parser_config`、`chunk_count`、`document_count`、**`embedding_model`（此时为空串）**。

### 6.2 上传文档 ✅

`POST /api/v1/datasets/{id}/documents`（`-F "file=@prd.pdf"`）→ `code:0`，`data` 是**数组**，每项含：
`id`（引擎文档 id，存进 `material.ragflow_doc_id`）、`name`、`size`、`suffix`、`location`、**`ingestion_status: "UNSTART"`**。

### 6.3 触发解析 ✅（字段已确认）

`POST /api/v1/documents/ingest`，**必须同时传两个字段**：

```json
{ "doc_ids": ["442a14c5..."], "run": "1" }
```

- 缺字段时返回 `{"code":400,"message":"Key: 'IngestDocumentRequest.Run' Error:Field validation ... 'required' tag"}` —— **引擎会把 Go 的结构体字段名直接吐给调用方**，这反而方便我们对齐字段。
- `run: "1"` = 开始解析，`run: "2"` = 停止解析。

### 6.4 解析状态 ❌ 踩到一个真实阻塞

**正确字段是 `ingestion_status` + `progress`，不是 `run`**（`run` 在 v1.0.0 的文档列表响应里是空串）。文档对象实测字段：

| 字段 | 含义 | 用法 |
|---|---|---|
| `ingestion_status` | `UNSTART` / `RUNNING`(推断) / `DONE`(推断) / **`FAILED`** | 映射我们的 `parse_status` |
| `progress` | `0.0 ~ 1.0` | 前端进度条；**卡在 0.8 且 chunk_count=0 就是失败了** |
| `chunk_count` | 已生成块数 | 判断是否真的可检索 |
| `process_begin_at` / `process_duration` | 开始时间 / 耗时 | 排查长尾 |
| `latest_ingestion_event.message` | **失败原因原文** | 直接进 `material.parse_error` |

**本次失败的真实原因（日志原文）**：

```
ingestion_status = FAILED
latest_ingestion_event.message =
  Task failed: pipeline: run canvas workflow: [NodeRunError]
  agent: component "Indexer" invoke: Tokenizer:
  tokenizer: embedding requested but encoder resolution returned nil
```

即：**v1.0.0 不内置 embedding 模型**（`.env` 里也写了 "v0.22+ doesn't include embedding models"），而数据集的 `embedding_model` 是空串，切完块（进度到 0.8）后无法向量化。

**结论：这是部署配置缺失，不是接口写错。** 上线前必须先在 RagFlow 里配好一个 embedding 模型（本地 TEI 或 API 型 provider），并在建数据集时指定 `embedding_model`，否则解析必然失败。

> 契约层面的影响：`parse_status` 的 `failed` 分支一定要把 `latest_ingestion_event.message` 存下来，否则排查时只能看到"失败了"三个字——这次就是靠它一句话定位的。

### 6.5 打通记录（2026-11-23 实测通过）

**卡点的解法**：v1.0.0 不内置 embedding 模型，必须先配供应商再给数据集指定模型。

| 步骤 | 接口 / 操作 | 说明 |
|---|---|---|
| 1 | `PUT /api/v1/providers` `{"provider_name":"SiliconFlow"}` | **是 PUT 不是 POST**（POST 返回 404）；`provider_name` 必填 |
| 2 | `POST /api/v1/providers/SILICONFLOW/instances` `{"instance_name":"sf-main","api_key":"...","base_url":"https://api.siliconflow.cn/v1"}` | 供应商名是大写 `SILICONFLOW`；实例名自定 |
| 3 | `PUT /api/v1/datasets/{id}` `{"embedding_model":"BAAI/bge-m3@sf-main@SILICONFLOW"}` | **格式是 `模型@实例名@供应商名`**（三者都是名字，不是 id） |
| 4 | `POST /api/v1/documents/ingest` `{"doc_ids":[...],"run":"1"}` | 重新触发解析 |

**第 3 步的格式是最容易踩的坑**：源码里是 `rsplit("@", 2)`，用 **id** 或 **只写两段** 都会报
`model configuration unavailable: provider "..." lookup failed`。必须 `模型@实例名@供应商名`。

**实测结果**：10 页 PDF → 状态 `COMPLETED` → **16 个 chunk**，耗时约 48 秒（含调用硅基流动 embedding）。

> ⚠️ **状态枚举实测是 `UNSTART` / `RUNNING` / `COMPLETED` / `FAILED`** —— 是 `COMPLETED`，**不是 `DONE`**。
> 6.4 表里写的 `DONE` 是文档示例的推断值，以这里为准。

### 6.6 检索接口的真实响应（按这个写 citation 抽取）

> 下列 id 取自新账号（`2484892310@qq.com`）下的实测，换账号后 id 会变，字段结构不变。

`POST /api/v1/retrieval` `{"question":"验收标准是什么","dataset_ids":["..."],"page_size":3}` → `code:0`，`data.total=16`。

**单个 chunk 的真实字段**（比文档示例多了几个）：

```json
{
  "content": "<table><caption>表10待确认事项</caption>…</table>",
  "content_ltks": "tabl caption 表 10 待 确认 事项 …",
  "dataset_id": "598b1873f76743f197082ecf42f72367",
  "doc_type_kwd": "table",
  "document_id": "c80ff23bbfbb4e159f6996ea42c06aa8",
  "document_keyword": "prd.pdf",
  "id": "f09784e3c9488d17",
  "image_id": "598b1873f76743f197082ecf42f72367-f09784e3c9488d17",
  "important_keywords": [],
  "mom_id": "",
  "positions": [[9, 69, 525, 747, 767], [9, 266, 350, 730, 743]],
  "row_id": null,
  "similarity": 0.2186,
  "tag_kwd": [],
  "term_similarity": 0,
  "vector_similarity": 0.7286
}
```

四条必须知道的细节：

1. **`positions` 是"多个框"**，不是一个。上面这个 chunk 在第 9 页上有两个框（`[page, x0, x1, top, bottom]`），因为表格被拆成了两行。
   → `citation` 表的 `positions` 必须存数组，`page_no` 取 `positions[0][0]`；**渲染高亮时要遍历所有框**，只画第一个会漏。
2. **`page` 是从 1 开始的页码**（示例 9 对应 10 页 PDF 的"表10 待确认事项"）。
3. **`content` 可能是 HTML**（表格类 chunk 是 `<table>` 标签）。前端渲染 snippet 要区分纯文本与 HTML，否则会把标签直接显示出来。
4. **没有 `document_name`**，只有 `document_keyword`（= 文件名）；也**没有 `highlight`**（需要请求时显式 `"highlight": true`）。
   → 我们 `citation.snippet` 用 `content`，文档名用 `document_keyword` 反查 `material`。

### 6.7 问答接口（`POST /api/v1/chat/completions`）实测

**同一个端点三种模式**（文档原文）：

| 传入 | 行为 |
|---|---|
| 不传 `chat_id` | 直接用租户**默认 chat 模型**，**不做知识库检索**，`reference` 为空 |
| 传 `chat_id`，不传 `session_id` | 用该助手的配置，**自动新建会话**（返回 `session_id`） |
| 传 `chat_id` + `session_id` | 继续既有会话 |

**要拿到引用（`reference`），必须先建 chat assistant**：

```
POST /api/v1/chats   {"name":"pbl-kb-qa","dataset_ids":["<DSID>"]}
  → data.id = chat_id，data.llm_id 会被填成默认模型
```

否则检索不会发生，`reference` 永远是 `{}`。

**默认模型要用 `PATCH`**（这一条又是坑）：`PATCH /api/v1/models/default` `{"model_type":"chat","model_id":"<32位id>"}`
—— `POST` 和 `PUT` 都返回 404（路由表 `router.go:563` 写的是 `model.PATCH("/default", ...)`）。

**实测响应结构（非流式）**：

```json
{
  "code": 0,
  "message": "success",
  "data": {
    "answer": "……答案文本……",
    "audio_binary": null,
    "created_at": 1795398733,
    "final": true,
    "id": "8445e9e1fbe449129001a58ac9ea5ac2",
    "prompt": "",
    "reference": {},
    "session_id": "977d7b07d3744d47a31f18f183430798"
  }
}
```

### 6.8 ⚠️ 最重要的一条：引擎可能把错误当成"成功"返回

实测中硅基流动账户余额不足时，接口返回的是：

```json
{
  "code": 0,
  "message": "success",
  "data": {
    "answer": "**ERROR**: search failed: GetVector failed: SILICONFLOW API error: 402 Payment Required, body: {\"code\":30001,...}",
    "final": true,
    "reference": {},
    "session_id": "..."
  }
}
```

**`code` 是 0、`final` 是 true，但答案里是一段错误文本。** 如果我们只看 `code`，就会把这段英文报错原样展示给学生 —— 既难看又违背"不臆造"的承诺。

平台侧必须做的三道防线：

1. **检测 `answer` 是否以 `**ERROR**:` 开头** → 直接判定为引擎错误，走 1006/1010 降级，不透传原文；
2. **`reference` 为空且问题是知识型提问** → 视为"无据"，按 FR-14 回"现有材料中没有相关依据"，而不是把裸答案给出去；
3. **`prompt` 为空** 也是一个可疑信号（正常检索问答会把拼好的提示词放这里），可结合前两条一起判断。

> 这条同时给了 AC-05（引擎不可用要明确降级、不编造）一个**真实可复现的测试场景**：把硅基流动余额耗到 0，就能稳定复现"引擎报错但 HTTP 200"。

### 6.9 问答的 `reference` 结构（2026-11-25 实测通过）

**非流式**（`"stream": false`）返回：

```json
{
  "code": 0,
  "data": {
    "answer": "……答案文本……",
    "final": true,
    "reference": { "chunks": [ /* 数组 */ ], "doc_aggs": [...], "total": 6 },
    "session_id": "bb963ac07eb14fa1804d9d786cc69a87"
  }
}
```

**`reference.chunks` 每一项的字段**（与检索接口不完全一样，注意加粗差异）：

| 字段 | 示例 | 说明 |
|---|---|---|
| `id` | `f09784e3c9488d17` | chunk id，引用三件套之一 |
| `document_id` | `c80ff23bbfbb4e159f6996ea42c06aa8` | **与 `material.ragflow_doc_id` 对应** |
| **`document_name`** | `prd.pdf` | ⚠️ 这里叫 `document_name`；**检索接口里叫 `document_keyword`** |
| **`document_metadata`** | `null` | 文档自定义元数据（检索接口不返回） |
| `dataset_id` | `598b1873…` | 所属数据集 |
| `content` | `<table>…</table>` | 片段原文，**表格类是 HTML** |
| `positions` | `[[9,69,525,747,767],[9,266,350,730,743]]` | 页码 + 包围盒（可能有多个） |
| `similarity` / `vector_similarity` / `term_similarity` | `0.214 / 0.714 / 0` | 相似度三项 |
| `doc_type` | `table` | 片段类型 |
| `image_id` / `row_id` / `url` | … | 图片块 / 表格行 / 原文链接，可能为空 |

> **代码里要写成 `document_name ?? document_keyword`** —— 检索与问答两条链路的字段名不同，写死任何一个都会在另一条链路拿到 `undefined`。

### 6.10 流式（SSE）的实际格式 —— 与官方文档不一致，以实测为准

`POST /api/v1/chat/completions` `{"stream": true}` 返回 **RagFlow 原生 SSE**，不是 OpenAI 格式：

```
data:{"code":0,"message":"success","data":{"answer":"…","final":false,"id":"…","session_id":"…"}}
data:{"code":0,"message":"success","data":{"answer":"… [ID:0] [ID:4]","reference":{"chunks":[…]},"final":true}}
data:{"code":0,"data":true}
```

四点必须知道：

1. **`reference.chunks` 在流式里也是数组**。官方文档说 `/api/v1/openai/{chat_id}/chat/completions`（OpenAI 兼容端点）里它是"以序号为键的对象"——那是**另一个端点**，别混用。
2. 最后一帧是 `data:{"code":0,"data":true}`，**用它判断流结束**；`final:true` 出现在倒数第二帧。
3. **答案里带 `[ID:0] [ID:4]` 标记**，数字即 `reference.chunks` 的下标 → W4 的"句内引用点开定位"就靠它。
4. `data.answer` 每帧是累计还是增量未逐帧比对过；**前端按"覆盖"处理（幂等）最安全**，不要累加。

### 6.11 "查不到"时引擎返回什么（FR-14 要用）

知识库没有依据时，`answer` 字面量是：

```
The answer you are looking for is not found in the dataset! [ID:0] [ID:4]
```

`code` 仍是 0、`final` 仍是 true。平台必须识别这句并替换成产品话术（"现有材料中没有相关依据"），**不能把英文原文甩给学生**。

> 至此引擎侧契约闭环：建库 / 上传 / 解析 / 检索 / 问答 / 引用，每条都有实测依据。

### 6.12 嵌入模型的密钥是"账户级"的（踩过的坑）

硅基流动的余额挂在**账户**上，不在 API Key 上——同一账户新建多个 Key，余额不变（实测：换 Key 后仍 402）。

换 Key 的正确姿势：

```
DELETE /api/v1/providers/SILICONFLOW/instances   body: {"instances":["<实例id>"]}
POST   /api/v1/providers/SILICONFLOW/instances   body: {"instance_name":"sf-main","api_key":"<新key>","base_url":"https://api.siliconflow.cn/v1"}
```

- ⚠️ **不能**用 `PUT .../instances/{id}` 改 Key：该接口要求必填 `model_info`，结构猜不出来
- 实例 id 会变，但数据集引用用的是**名字**（`模型@实例名@供应商名`），所以重建后数据集无需改动 —— 这正是当初坚持用名字而非 id 的原因
- 实例的 `balance` 接口不可用（硅基流动该端点已下线，返回 410），别指望它查余额

