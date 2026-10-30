# RAG 知识检索与风险判断（第三阶段）

风险 Agent 的子图依次执行规则、知识检索、规则依据关联、原有 LLM 审查、依据辅助判断、合并、汇总。检索或模型故障保留原有规则与 LLM 审查结果，并在报告中记录降级状态。新增报告版本为 `1.4`，每条 Finding 的 `legal_basis` 是可选数组，包含 `source`、`section`、`excerpt`；旧报告仍可读取。

## 配置与启动

默认 `RAG_ENABLED=false`、`RAG_LLM_ENABLED=false`。前者允许把合同条款发送给配置的 Embedding 服务检索；后者额外允许把条款与检索片段发送给配置的聊天模型判断风险。两者都遵循 `LLM_TENANT_POLICIES_JSON`，`deny` 租户不会发送文本；生产环境默认 deny。请在确认数据目的地及用途后设置相应开关。

在 `.env` 配置：

```dotenv
EMBEDDING_BASE_URL=https://your-embedding-provider.example/v1
EMBEDDING_API_KEY=your-key
EMBEDDING_MODEL=your-embedding-model
MILVUS_URI=http://milvus-standalone:19530
MILVUS_MINIO_USER=contract-agent
MILVUS_MINIO_PASSWORD=your-strong-object-store-password
RAG_ENABLED=true
RAG_LLM_ENABLED=false
RAG_COLLECTION_NAME=contract_knowledge
RAG_TOP_K=3
RAG_MAX_CLAUSES=50
LLM_TENANT_POLICIES_JSON={"tenant-a":"allow_raw","global":"allow_raw"}
```

Embedding 与聊天模型可以使用不同服务。`global` 授权用于导入共享示例资料；它不代替对实际合同租户的授权。更换 Embedding 模型或维度时使用新 collection，并重新导入，避免混用不同向量空间。

```powershell
docker compose --profile rag up --build -d
docker compose exec backend python -m scripts.ingest_knowledge --directory knowledge --tenant-id global --dry-run
docker compose exec backend python -m scripts.ingest_knowledge --directory knowledge --tenant-id global
```

Milvus、etcd、MinIO 不发布宿主机端口，仅供 Compose 内部服务访问。使用已有向量服务时，可直接设置 `MILVUS_URI` / `MILVUS_TOKEN` 并省略 `--profile rag`。向量数据保存在独立命名卷。

MinIO Community 已改为仅发布源码，原官方预编译镜像不可用。本仓库通过 `deploy/minio/Dockerfile` 从官方 `minio/minio` 固定提交 `7aac2a2c5b7c882e68c1ce017d8256be2feea27f` 构建未修改的源码，并包含其许可证。首次构建需要 Go 模块网络访问和额外时间。可用 `MINIO_IMAGE` 指定已在内部构建的同等镜像。

## 知识库与隔离

`SimpleDirectoryReader` 读取 PDF、DOCX、Markdown，按标题提取章节，使用 LlamaIndex `SentenceSplitter` 以约 512 个字符切分、重叠 64 个字符。文档元数据包括来源相对路径、章节、类别、租户和可选规则 ID。

```powershell
python -m scripts.ingest_knowledge --directory E:/Knowledge/tenant-a --tenant-id tenant-a --dry-run
python -m scripts.ingest_knowledge --directory E:/Knowledge/tenant-a --tenant-id tenant-a
```

`--tenant-id` 必填；只有明确可共享的公开知识才使用 `global`。目录内可放 `manifest.json`，格式见 `knowledge/manifest.json`，其中 `categories` 将相对路径映射到类别，`source_rules` 映射到规则 ID。文件内元数据不能覆盖命令行指定的租户。没有类别配置时使用“通用”；查询会匹配当前条款类别及“通用”。

索引以“租户 + 来源相对路径”为身份。重复导入会替换该来源的旧分块，不重复增加资料；空文件会清空该来源。文件删除后不会自动删除既有索引。不要并发导入相同租户的同一来源；同一租户下不同目录应避免使用相同相对路径。

Milvus 在服务端使用 `tenant_id IN [当前租户, global]` 和类别过滤，返回结果再做本地验证。生产导入账号和执行环境应仅允许可信维护者访问，共享知识的内容及规则映射需人工确认。

## 判断与依据

`RAG_LLM_ENABLED=true` 时启用 `contract-risk-v1` 提示词。每条发现必须包含真实的合同引文与至少一条有效的检索片段引用。来源和章节由系统按文档 ID 填充；模型伪造的 ID、片段或合同引文会被丢弃。引用可追溯不等于法律结论正确，模型发现仍保留人工待复核状态。

模型判断数量受 `RAG_MAX_CLAUSES` 和 `LLM_MAX_REVIEW_CLAUSES` 双重限制，单条合同文本最多发送 4000 字符，每段依据最多 1500 字符。Embedding 查询最多发送条款开头 2000 字符。超出条款数量预算会记录降级。未检索到依据时仅执行原有审查。

常见错误码：`RAG_UNAVAILABLE`（检索故障）、`RAG_BUDGET_EXCEEDED`（检索条款上限）、`RAG_JUDGMENT_FAILED`（模型失败）、`RAG_CITATION_INVALID`（引用校验失败）、`RAG_JUDGMENT_BUDGET_EXCEEDED`（判断条款上限）。Token 统计保存在 `llm_stats.rag`，模型调用同时计入既有 Prometheus 指标。

示例付款制度规定“不超过 90 天”，现有 YAML 规则对“超过 60 天”提示风险。二者独立；制度引用作为补充背景，不把 61–90 天误称为违反制度。示例制度和条款模板不代表企业真实规定，也不属于私有 holdout 数据。

## 验证

```powershell
python -m pytest tests/test_rag.py --allow-missing-postgres
python -m scripts.ingest_knowledge --directory knowledge --tenant-id global --dry-run
```

设置 `TEST_MILVUS_URI` 后会增加真实 Milvus 的租户隔离、来源替换测试，测试使用随机 collection 并在结束时清理。完整回归另需隔离的 `TEST_DATABASE_URL`。所有单元测试使用模拟 Embedding 和模型，不访问真实外部模型。

## 依赖锁与发布门禁

Milvus 客户端在 Linux/macOS 上额外依赖 Milvus Lite。三个锁文件使用 uv 的跨平台解析生成，保留平台条件，避免在 Windows 生成锁后遗漏 Linux 镜像依赖。安装仍使用 `pip install --require-hashes`。重新生成命令：

```powershell
python -m uv pip compile --universal --python-version 3.12 --generate-hashes --output-file requirements.lock.txt requirements.txt
python -m uv pip compile --universal --python-version 3.12 --generate-hashes --output-file requirements-dev.lock.txt requirements-dev.txt
python -m uv pip compile --universal --python-version 3.12 --generate-hashes --output-file requirements-performance.lock.txt requirements-performance.txt
```

LlamaIndex 必需的 NLTK 3.10.3 存在 [GHSA-8mgp-746c-j5xp](https://github.com/advisories/GHSA-8mgp-746c-j5xp)，2026-09-30 上游尚未发布修复版本。项目保留 LlamaIndex，并维护带精确源文件哈希和漏洞回归测试的[安全回移补丁](../security/nltk_backport/README.md)。每次 pip 安装后必须运行 `python scripts/apply_nltk_patch.py`；Docker 和 CI 已自动接入，RAG 入口会拒绝缺失或被修改的补丁。`python scripts/audit_dependencies.py` 保留原始漏洞与 SBOM，仅在补丁完整性和安全测试通过后记录这一项本地修复，其余漏洞继续阻断门禁。

受控发布还需要真实人工完整标注的 `PRIVATE_HOLDOUT_B64`。当前没有合格真实样本；[准备、导出和配置流程](private_holdout.md)已提供，示例知识库不能代替该数据。
