# 本地发布候选工程验收

这是阶段 15 的本机工程验证，不是正式质量发布。使用合成合同、隔离数据库和关闭外部模型/RAG/OCR 的配置，
验证固定源码/镜像在持续负载、故障、恢复和准入下的一致性。真实私有 holdout 和目标环境仍按[后续计划](optimization_next_20261029.md)准备。

## 冻结与执行顺序

先提交源码、工具和测试，记录 Git HEAD、版本、迁移 head 及参数；再通过[构建入口](build_verification.md)实际构建并生成凭据。
所有场景复用同一凭据和镜像 ID，测量期间不编辑软件源码或提交新 HEAD，不同时运行其他压力测试或全量回归。
即使文件内容没变，HEAD 改变也会使负载验收失败。结果中的 `database_revision` 必须等于源码的 Alembic head。

每次输出使用新目录，保留失败与中止记录。命令创建随机项目、数据库、卷、租户和本地端口，不连接既有部署。
工具结束后按项目标签复查所有 profile 的容器、网络和卷；既有 `agent-local-rc` 不参与测试。

```powershell
$candidate = 'local-candidate-' + [guid]::NewGuid().ToString('N').Substring(0, 12)
$evidence = Join-Path $PWD ('artifacts/candidates/' + $candidate)
$backend = 'contract-agent-backend:' + $candidate
$frontend = 'contract-agent-frontend:' + $candidate

python -m scripts.build_images --backend-image $backend --frontend-image $frontend --output-dir "$evidence/build" --receipt "$evidence/build.json"
```

先运行 60 秒延迟故障冒烟，确认工具、格式、真实租约重领和旧 owner 拒绝路径工作正常，再执行长场景。
以下三组顺序运行，每条命令成功后才进入下一组：

```powershell
python -m scripts.verify_load --skip-build --build-receipt "$evidence/build.json" --backend-image $backend --frontend-image $frontend --output-dir "$evidence/smoke" --batch-limits 10 --tenants 6 --workers 2 --formats txt pdf docx --long-clauses 20 --arrival-rate 0.5 --duration-seconds 60 --processing-delay 3 --sample-seconds 30 --fault worker-restart --fault-after-seconds 15 --review-timeout 600

python -m scripts.verify_load --skip-build --build-receipt "$evidence/build.json" --backend-image $backend --frontend-image $frontend --output-dir "$evidence/steady-20m" --batch-limits 10 --tenants 10 --workers 2 --formats txt pdf docx --long-clauses 20 --arrival-rate 0.5 --duration-seconds 1200 --processing-delay 3 --sample-seconds 30 --review-timeout 600

python -m scripts.verify_load --skip-build --build-receipt "$evidence/build.json" --backend-image $backend --frontend-image $frontend --output-dir "$evidence/recovery-60m" --batch-limits 10 --tenants 20 --workers 4 --formats txt pdf docx --long-clauses 20 --arrival-rate 1 --duration-seconds 3600 --processing-delay 3 --sample-seconds 30 --fault worker-restart --fault-after-seconds 1800 --review-timeout 900
```

最后使用同一凭据运行配套恢复与双租户准入：

```powershell
python -m scripts.verify_delivery --skip-build --build-receipt "$evidence/build.json" --backend-image $backend --frontend-image $frontend --output-dir "$evidence/delivery"
python -m scripts.verify_admission --skip-build --build-receipt "$evidence/build.json" --backend-image $backend --frontend-image $frontend --output-dir "$evidence/admission"
```

## 长时与故障口径

`--fault-after-seconds` 从持续到达开始后的单调时钟计时，达到指定时间后，才选择仍持有审查结果的活跃 worker 暂停。
它必须搭配持续到达及故障类型，且小于到达窗口；无参数时保留原来的即时故障行为。
结果保留到达起点、触发的 elapsed、实际暂停/恢复时间及旧 owner 拒绝与重启证据。

无故障或故障已完成时不再反复读取整份事件历史，避免长时验证的观测流量随历史增长。
停止 worker 后仍完整读取事件，核对所有已接收任务、每次尝试、唯一有效报告、成功审计、租户隔离和数据库时间线。
队列与资源按采样间隔观测；采样本身、HTTP 轮询与解析仍有开销，不能视为无扰动性能测量。

20 分钟组为 600 个计划提交，60 分钟组为 3600 个计划提交。重试和预期死信仍按固定规则注入，
二者分别统计；“完整终态”不等于全部成功。任何拒绝、不确定响应、任务丢失、重复有效报告、
非预期终态、源码/镜像/迁移错配或清理失败都会使该场景失败，不能只筛选成功子集宣称通过。

0.5/1 任务每秒、3 秒受控延迟、测试连接池和租约均为本机固定输入点，不是最大容量、业务 SLO 或生产默认参数。
20/60 分钟指预定到达窗口；最终排空、对账与清理在窗口后继续执行，其时长单独解释。

## 交付记录与正式发布条件

交付记录汇总冻结计划、构建凭据、所有场景的源码和镜像 ID、迁移版本、任务/尝试/死信计数、
排队和完成分布、资源采样、恢复和准入、清理状态；正文与凭证只留在本次隔离证据目录，不混入 CI 公开制品。

本地全部通过仍记录 `formal_release_ready=false`。以下条件需要真实输入后单独验收：

- 获准使用、未参与调优、完整人工标注且由独立人员复核的[真实私有 holdout](private_holdout.md)，以及正式发布质量门禁。
- 目标部署的资源、数据库连接预算、租户/峰值量、时延目标和相应容量/恢复验证。
- 真实模型的数据边界、调用/费用预算及必要的 OCR 覆盖。本地合成记录不能替代这些结果。

工程状态与正式发布资格分别记录，不从“本地通过”推导已允许上线，也不自动改变生产额度与默认调度。

冻结提交 `506fdac` 的三组负载、恢复、准入与清理均已完成，全部条件和原始证据索引见[2026-10-30 工程验收记录](archive/2026/local_candidate_validation_20261030.md)。
