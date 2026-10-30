# 阶段 14：CI 与镜像构建效率验收

日期：2026-10-30。使用方式与信任边界见[构建验证](../../build_verification.md)。
本阶段调整构建上下文、缓存及 CI 分工，不更改运行调度参数、依赖版本或数据库 schema。

## 固定样本与测量条件

- 原版从 `c2f5bc451d5471f0f2599edee5538eb2d87010e4` 的 Git archive 提取 1038 个受版本控制的文件，不使用本机运行目录。
- 优化版复制同一快照，仅覆盖本阶段的 `Dockerfile`、`.dockerignore`、`frontend/.dockerignore`；业务源码与锁文件相同。两份快照均在测量前后逐文件校验 SHA-256。
- Windows Docker Desktop，原生 linux/amd64，20 CPU、约 7.57 GiB 引擎内存；Buildx v0.37.2、desktop-linux docker driver、BuildKit v0.33.1。
- 原版全部完成后运行优化版。每版每组件连续执行三组 `docker build --no-cache` 和紧接的普通热构建，串行共 24 次。未清理用户全局缓存；冷构建禁用构建层缓存，基础镜像/网络/宿主文件缓存可能已有。
- 初始构建矩阵只测 build/load，运行布局验证在后续构建凭据中单独计时；不把后者混入矩阵总耗时。

所有原始日志保留在 gitignored 的 `artifacts/stage14-baseline/`、`artifacts/stage14-optimized/`；
各目录含 `snapshot.json`、`results.json`、每次构建日志。统一解析为 `artifacts/stage14-measurements.json`。

## 全部冷/热测量

单位为秒；三次值全部列出，p50 为中位数。

| 版本 | 组件 | 缓存 | 第一次 | 第二次 | 第三次 | 总时间 p50 | 依赖步骤 p50 | 依赖命中 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 原版 | 后端 | 冷 | 281.792 | 278.825 | 297.144 | 281.792 | 169.2 | 0/3 |
| 原版 | 后端 | 热 | 85.146 | 85.249 | 85.583 | 85.249 | 0 | 3/3 |
| 原版 | 前端 | 冷 | 107.679 | 103.783 | 102.783 | 103.783 | 11.1 | 0/3 |
| 原版 | 前端 | 热 | 85.108 | 85.135 | 85.382 | 85.135 | 0 | 3/3 |
| 优化版 | 后端 | 冷 | 297.738 | 231.614 | 240.506 | 240.506 | 185.6 | 0/3 |
| 优化版 | 后端 | 热 | 11.008 | 11.148 | 10.751 | 11.008 | 0 | 3/3 |
| 优化版 | 前端 | 冷 | 28.984 | 28.103 | 28.857 | 28.857 | 9.0 | 0/3 |
| 优化版 | 前端 | 热 | 10.973 | 10.830 | 10.684 | 10.830 | 0 | 3/3 |

依赖步骤为后端 pip 安装、补丁/回归及 pip check 所在 RUN，前端为 npm ci。
冷/热状态按命令及实际 vertex 的 DONE/CACHED 判定，24 次均 exit 0。

| 版本/组件 | 冷 COPY 合计 p50 | 热 COPY 合计 p50 | 热 registry metadata p50 | 热 FROM resolve p50 |
| --- | ---: | ---: | ---: | ---: |
| 原版后端 | 0.1 | 0 | 42.2 | 42.1 |
| 原版前端 | 0.1 | 0 | 42.1 | 42.1 |
| 优化版后端 | 0.3 | 0 | 5.0 | 4.9 |
| 优化版前端 | 0.4 | 0 | 4.8 | 4.9 |

热构建总时间约从 85 秒变为 11 秒，但 registry 查询/解析同时由约 42 秒降为约 5 秒，
这是明确的外部网络混杂因素。后端冷依赖步骤中位数还从 169.2 秒增加到 185.6 秒；
因此不将总时间差归因为 Dockerfile 优化，不宣称依赖安装获得固定百分比提速。
各 vertex 可能并行，分项不可简单求和当作总时间。总墙钟没有新增敏感超时门禁。

## 结构变化与验收范围

- 后端 VERSION 移至依赖验证之后；固定基础镜像、锁文件哈希安装、补丁/回归/pip check 保留。
- 构建上下文采用白名单；前端测试、截图、输出不进入镜像 COPY。源码 checkout 中的单元测试及完整类型检查仍独立执行。
- 构建凭据绑定 HEAD、源码清单及两个真实 image ID；缺失/失败/源码或镜像不匹配时，在创建验收网络前拒绝。
- CI 的 feature push 交由 PR 触发，保留 main、tag、手动运行；应用核心和 PG job 不再重复执行已由最小独立 venv 承担的 verification 套件。
- Release Quality 保留完整测试、真实构建、运行布局、配套恢复和双租户准入。PR 只读缓存；main 验收成功后才发布，restore/save 路径一致。

## 真实失效探针与回归

在新的私有快照副本中分别修改 VERSION 和新增 `src/stage14-cache-probe.test.ts`，不改工作区产品文件。
探针以真实 BuildKit vertex 为判据，记录在 `artifacts/stage14-proof-final/result.json`：

| 输入变更 | 原版 | 优化版 |
| --- | --- | --- |
| 仅 VERSION | 依赖 RUN 重新执行 | 依赖 RUN CACHED |
| 仅前端测试文件 | npm ci CACHED，npm run build 重新执行 | npm ci 与 npm run build 均 CACHED |

本轮四项探针墙钟分别为 693.45、94.58、91.34、86.06 秒；仅用于追溯，网络条件与上午矩阵不同，
不以它们估计速度收益。锁文件、Dockerfile、补丁/校验脚本及平台改变缓存身份的反向用例也通过。

构建工具修正提交 `3781f5e6ad4233f5c16cdf381e7e476a8e9eaf0c` 上的本地回归：

- 应用核心 933 passed / 104 skipped，覆盖率 75.70%，通过 70% 门槛。
- 随机隔离 PostgreSQL 1033 passed / 4 skipped；其中两项为非 PG/RLS 适配器组合、两项未配置 Milvus，不计为通过。
- 新增构建/凭据定向回归 23 passed，包括源码/镜像错配、失败/不完整凭据、依赖输入失效、缓存同路径发布及缺少输出时不移动旧缓存。
- mypy 56 文件、全量既有范围 Ruff 通过。无需新增迁移，head 仍为 `20261029_0020`。
- 日志为 `artifacts/stage14-core-final.log`、`artifacts/stage14-postgres-final.log`、`artifacts/stage14-{mypy,ruff}-final.log`；临时 PG 容器已按 finally 清理。

首轮新 builder 在 Docker Hub token 连接超时处失败，两实例均清理成功，失败证据保留在上述 probe 目录。
随后仅为本次进程与临时 builder 使用工作站已经配置并确认可达的代理，不修改系统代理或用户默认 builder。
代理已确认可达，但空构建器重复下载依赖过慢，第二次尝试主动结束；其两个临时实例亦清理成功。
最终采用已有 Desktop builder 导出、全空隔离 builder 导入，避免为验证缓存导出重复拉取基础镜像。

## 全空 builder 导入与配套验收

最终证据目录为 `artifacts/stage14-cache-final/`，状态 passed。源码固定于
`3781f5e6ad4233f5c16cdf381e7e476a8e9eaf0c`，字节清单摘要为
`ac3f9281f1cd7e96e1535c6f9bb22365d3452400a8b02f8e0fa5733eff91692d`。
后续文档提交不改变该软件清单；最终远端提交与运行结果以 PR 当前 HEAD 为准。

先通过 `build_images` 构建当前工作区、加载并校验两个镜像，导出本地 OCI 缓存；
再实际调用 `--promote-cache` 将 output 发布到 input 路径，复制到独立导入目录。
新建 `agent-build-stage14-245c347d23-replay`（docker-container，BuildKit v0.33.1），
首次使用即导入该目录，要求 `--require-dependency-cache --cache-read-only`。
前后端均观测到 `importing cache manifest from local` 和依赖 RUN CACHED，运行校验均通过。

| 构建位置 | 组件 | build/load 秒 | 独立运行校验秒 | 依赖 CACHED | OCI 导出 vertex 秒 |
| --- | --- | ---: | ---: | --- | ---: |
| Desktop 导出端 | 后端 | 592.163 | 4.702 | 否 | 5.5 |
| Desktop 导出端 | 前端 | 17.302 | 0.678 | 是 | 6.2 |
| 全空导入端 | 后端 | 78.147 | 4.891 | 是 | 不导出 |
| 全空导入端 | 前端 | 13.984 | 0.840 | 是 | 不导出 |

该组用于验证机制，不加入上午三组矩阵：工作区构建输入与 Git archive 的字节存在差异，后端依赖步骤实际重跑 553.7 秒。
源码清单按各自实际字节记录，不将其算作缓存命中。两组件缓存分别为 285506033 和 126078517 字节；
导入 vertex 为 0 秒不表示后续层传输/解压零开销，其开销包含于 build/load 总时间。

导出端与导入端重新生成的镜像 ID 不同，验收只使用最后一次导入构建的 ID，未混用先前标签所指镜像：

- 后端：`sha256:ca47464d41e76e2e27fd53227d3091d13c38c159009a296c61db99465f2a323d`。
- 前端：`sha256:499f6b1e468b9e776e58f4bc6750147463f6f5fcbca6b2404b63cd4963765250`。
- 交付恢复项目 `agent-verify-7aa51b9e7d244b27`：审查、多格式导出、配套恢复、checkpoint 复用通过；后端换 IP，前端容器及 Nginx worker 不变、无 reload，实测恢复 3.609 秒。恢复前后 Histogram sum/count 均与数据库时间线一致。
- 准入项目 `agent-verify-25e39633528143c5`：2 租户、每租户限 2，16 并发请求为 4 接收 / 12 次 429，API 重启保留额度；释放后接收 2 个，最终 6 任务与报告完成、载荷 0。幂等、RLS 隔离及事务对账通过。
- 两份验收的 HEAD、源码清单、镜像 ID 与 `build-replay.json` 完全一致，均 `build_skipped=true`、`build_verified=true`、`source_unchanged=true`、`cleanup_errors=[]`；实际构建在凭据中记录。
- 默认 builder 前后均为 desktop-linux；两次失败尝试及最终导入端共五个临时 builder 的容器/卷、临时 PG 均已清理，`resource-audit.json` 后置复查通过。未执行全局 prune，既有服务保持运行。

原始日志、构建 metadata 与两份凭据在 `builds/`、`build-source.json`、`build-replay.json`；
配套结果在 `delivery/<项目>/result.json` 和 `admission/<项目>/result.json`。

GitHub 默认分支缓存必须等 main 首次验收成功才能生成；本 PR 的构建成功不代表已测得跨 runner 热缓存。
阶段 12 长时稳定性/目标环境容量及阶段 15 正式 holdout 仍为独立待满足条件。
