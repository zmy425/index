# RagFlow 1.0.0 本地部署（乙）

- 镜像：`infiniflow/ragflow:v1.0.0`
- digest：`sha256:ed8dff41a7530ed8fb037fe7479a7c535429d42fa8d00aec28b54bcbc056934d`（linux/amd64）
- Compose：`docker-compose.yml` + `docker-compose-base.yml`（官方 v1.0.0）
- 依赖：Elasticsearch 8.11.3 / MySQL 8.0.40 / MinIO 兼容存储 / Kvrocks / NATS

## 启停

```powershell
cd E:\kb-platform\infra\ragflow
docker compose up -d
docker compose ps
docker compose logs -f ragflow-cpu
# 停止
docker compose down
```

首次启动会跑数据库迁移，约 1–2 分钟。健康检查：

```powershell
curl http://localhost:9380/api/v1/system/healthz
# {"db":"ok","redis":"ok","doc_engine":"ok","storage":"ok","message_queue":"ok","status":"ok"}
```

## 端口

| 服务 | 宿主机 | 容器 | 说明 |
|---|---|---|---|
| RagFlow API | 9380 | 9380 | 平台 Adapter 调用 |
| Web UI | 8088 | 80 | `http://localhost:8088` |
| Web HTTPS | 18443 | 443 | 自签证书 |
| Admin API | 19381 | 9381 | 初始化超管/运维 |
| MySQL | 13306 | 3306 | 仅调试用，平台**不直连** |
| Elasticsearch | 19200 | 9200 | 文档引擎 |
| MinIO | 19000 / 19001 | 9000 / 9001 | 对象存储/控制台 |
| Kvrocks | 16379 | 6379 | Go 服务缓存 |
| NATS | 14222 / 18222 | 4222 / 8222 | 消息队列 |

> 宿主机已有的 `redis7:6379`、`minio:9000`、`elasticsearch:9200` 属于其他项目，本栈已避开这些端口。

## 账号与密钥

- 超管（仅 Admin/初始化用）：`admin@ragflow.io`，密码见 `.env` 的 `ADMIN_DEFAULT_PASSWORD`。
- **平台不得使用超管 Key 调租户 API**：`AuthMiddleware` 会直接拒绝 superuser。
- 平台服务账号必须走公开流程获取 Key：
  1. `POST /api/v1/users` 注册普通账号（v1.0.0 接受明文密码）。
  2. `POST /api/v1/auth/login`，从响应头 `Authorization` 或 `ragflow_auth` Cookie 取签名用户令牌。
  3. 用该令牌 `POST /api/v1/system/tokens` 创建 API Key。
  4. 平台把 Key 用 AES-GCM 加密后写入 `api_key_vault`；**不要直连/写 RagFlow 数据库**。

脚本化（首次注册加 `--register`）：

```powershell
cd E:\kb-platform\backend
.\.venv\Scripts\python.exe scripts\ragflow_provision_key.py `
  --email kb-service2@example.com `
  --password '<本机密码>' `
  --register
```

- 本地开发账号见 `local-accounts.md`（已 gitignore，不提交）。

## 已验证结论（2026-11-18）

见 `docs/decisions.md` ADR-001 与 `contracts/error-codes.md`，九步 **11/11 PASS**：

- 数据集/上传/解析/向量+关键词检索/带引用问答/越权拒绝/鉴权拒绝均通过。
- 已配置模型 provider：
  - Embedding：SiliconFlow `BAAI/bge-m3`（OpenAI 兼容，`https://api.siliconflow.cn/v1`）。
  - Chat：DeepSeek `deepseek-v4-flash`（`https://api.deepseek.com`）。
  - 配置入口：`PUT /api/v1/providers` → `POST /api/v1/providers/{name}/instances` → `PATCH /api/v1/models/default`。
- API Key 只放 `backend/.env`（gitignore）与 RagFlow 实例表，不写入仓库/日志。
- `backend/.env` 的 `RAGFLOW_EMBEDDING_MODE` 已改回 `auto`；新建项目数据集会使用默认 embedding。
- 问答引用包含 `document_id`、chunk `id`、`content`、`positions`、`similarity`，可直接支撑 FR-15 引用定位。

## 九步回归

```powershell
cd E:\kb-platform\backend
.\.venv\Scripts\python.exe scripts\ragflow_nine_steps.py --check-106
```

报告：`infra/ragflow/smoke/nine_steps_report.json`。
