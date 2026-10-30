# 一键隔离交付验证

在源码工作区安装锁定的开发依赖、启动 Docker 后执行：

```powershell
.\.venv\Scripts\python.exe -m scripts.verify_delivery
```

工具会构建当前后端和前端镜像，创建随机命名的 Compose 项目，在临时 PostgreSQL、API、
独立 worker 与 Nginx 上验证合成合同上传、四阶段审查和 Markdown/PDF/DOCX 导出。
随后停止写入，备份数据库、复制共享文件到另一数据卷，恢复至独立数据库，重建 API/worker，
在同一网络内临时占用已释放的旧 IP，保证新后端使用不同 IP，保持前端容器与 Nginx worker 不变，检查代理自动恢复、
登录路径、监控端点隔离、排队任务继续执行及已完成 checkpoint 的复用。

本工具使用开发配置，关闭真实 LLM 和 RAG；正式发布还需要业务 holdout、生产配置和真实模型质量验证。
PostgreSQL、Milvus、验证实验和前端完整测试仍按 [测试清单](codex_test_prompt.md) 分层执行。

## 资源与证据

- 每次生成独立项目名、数据库密码、数据卷和本地随机端口。项目名不接受外部指定。
- 由 Docker 选择空闲子网，再以显式 IPAM 配置创建验收网络，以兼容要求用户配置子网的旧版引擎；临时探测网络也纳入失败清理。
- 显式使用空 env 文件及独立配置，不加载工作区部署 `.env`，不接受现有数据库 URL。
- Compose 模板位于 `deploy/compose.verify.yml`；工具脚本从源码工作区运行，不加入生产镜像。
- 默认输出为 `artifacts/delivery/agent-verify-<随机值>/`，包含配置、命令日志、配套数据库备份和 `result.json`。
- `result.json` 包含源码 HEAD、源文件摘要、镜像 ID、审查/恢复结果、查询测量和清理结果。源码在运行期间变化时本次验证失败。
- `backend_recovery` 记录旧/新 IP、前端容器和 Nginx worker 是否保持不变以及恢复耗时；恢复过程不执行 Nginx reload。
- `job_timing` 与 `restored_job_timing` 记录任务的本轮时间；从真实 worker 私有端口抓取 Histogram 的 sum/count，与数据库时间线对账。恢复后已完成任务时间保持不变，排队任务形成有效时间线，指标在新进程重新产生。
- 无论成功或失败均尝试收集日志并清理本次创建的容器、网络和卷；日志采集失败不阻止清理。清理失败也返回非零状态，并记录在 `cleanup_errors`。
- 清理启用全部 Compose profile，随后按项目标签复查容器、卷和网络；已停止且隐藏在 profile 中的服务也必须移除，不能只依据 Compose 命令退出码判断成功。
- 输出文件与新镜像保留以供审阅。备份仅包含本次合成数据；仍应按本地证据保留策略管理这些文件。

成功退出码为 0。失败时先查看控制台给出的 `result.json`，再读取对应 `command-*.log`。
若清理失败，按证据中的随机项目名检查残留资源；不要用无项目限定的批量删除命令。

## 可选参数

```powershell
# 自定义日志目录、超时和每档查询次数
python -m scripts.verify_delivery --output-dir artifacts/delivery --query-count 100 --startup-timeout 180 --review-timeout 120 --build-timeout 1200

# 仅验证已明确指定的本地镜像
python -m scripts.verify_delivery --skip-build --backend-image YOUR_BACKEND_IMAGE --frontend-image YOUR_FRONTEND_IMAGE
```

`--skip-build` 必须同时指定两个镜像，且证据明确标记 `build_skipped=true`。前端镜像须包含动态上游解析，旧静态解析镜像会在换 IP 验收时失败。
未提供构建凭据时，这只能验证所给镜像的运行行为。若通过 `scripts.build_images` 实际构建并验证两份镜像，
可附加 `--build-receipt artifacts/build-local.json`，工具会在创建隔离资源前核对当前 HEAD、源码清单、镜像 ID 和运行校验。
此时保留 `build_skipped=true`，另记录 `build_verified=true`，实际构建证据在凭据中；命令见[构建验证说明](build_verification.md)。
默认构建模式仍会记录当前源码与实际构建镜像的身份。

查询基线使用单份合成合同，每档 1/4 并发，记录 P50/P95 和吞吐；该小样本结果不作为生产 SLO。

## 本地验证与 CI

无需 Docker 的失败路径检查：

```powershell
python -m pytest tests/test_delivery_verification.py --allow-missing-postgres --basetemp artifacts/pytest-delivery
```

完整 Docker 验证使用首条命令。`Release Quality / public-quality` 使用同一验收入口，
并在成功或失败时上传 `result.json` 与命令日志为 `delivery-verification` 制品。
该上传清单不包含数据库备份或运行时密钥；勿将生产恢复目录混入公开 CI 制品。

Release Quality 在同一 job 中先通过 `scripts.build_images` 实际构建、加载并校验固定 `delivery-ci` 镜像，
上传 `image-build-verification`。随后交付恢复与准入入口均使用 `--skip-build --build-receipt artifacts/build-ci.json`，
复用前验证同一源码清单和镜像 ID。准入证据单独上传为 `admission-verification`，
包含两租户并发 429、幂等、重启与额度恢复。两份验收均保留复用标记和构建凭据，不能将复用标记成再次构建。
