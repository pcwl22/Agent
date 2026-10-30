# 构建缓存、身份凭据与 CI 分工

构建缓存仅用于复用未变化的构建层。真实镜像仍需构建、加载、验证运行布局，随后按源码清单与镜像 ID 执行恢复和准入验收。
不使用推送 registry 的方式交付测试镜像，不清理工作站的全局 Docker 缓存。

## 构建入口与凭据

```powershell
.\.venv\Scripts\python.exe -m scripts.build_images --backend-image contract-agent-backend:verified --frontend-image contract-agent-frontend:verified --receipt artifacts/build-local.json
.\.venv\Scripts\python.exe -m scripts.verify_delivery --skip-build --build-receipt artifacts/build-local.json --backend-image contract-agent-backend:verified --frontend-image contract-agent-frontend:verified
.\.venv\Scripts\python.exe -m scripts.verify_admission --skip-build --build-receipt artifacts/build-local.json --backend-image contract-agent-backend:verified --frontend-image contract-agent-frontend:verified
```

`build_images` 实际调用 Buildx build/load，记录每个镜像的真实 ID、平台、依赖输入指纹、原始日志、BuildKit vertex 缓存命中/耗时，
以及独立的运行布局校验耗时。后端校验非 root、脚本白名单、依赖一致性、NLTK 精确源码补丁及回归、API/worker 导入和版本文件；
前端校验非 root 与静态资源/模板。校验容器无外网且用完即删。

`--cold` 禁用构建层缓存；`--require-dependency-cache` 则要求依赖安装 vertex 被观测为 CACHED，两者不能同时使用。
源码变化、命令失败或运行布局校验失败不会产生 passed 凭据。冷构建指无构建层复用，基础镜像可能已在本机，并不等同于冷网络或冷操作系统缓存。

凭据绑定实际构建时的 Git HEAD、源码字节清单与两份镜像 ID；版本文件、Dockerignore、Dockerfile、补丁与前端构建配置纳入清单。
该 JSON 用于同一受控构建/验收流程的身份核对，不提供签名证明。
交付/准入入口在创建隔离网络前验证凭据。源码或标签被替换、构建失败、缺少任何一个组件、未运行镜像校验都会拒绝使用。

验收阶段因为复用刚构建的镜像而保留 `build_skipped=true`，同时记录已校验的 `build_receipt` 和 `build_verified=true`。
这与未提供凭据的任意 `--skip-build` 不同；后者仍只说明验证所给镜像，不能证明它来自当前源码。

## 缓存内容与发布边界

后端 VERSION 移到昂贵的依赖安装/补丁验证层之后。版本变更不再重新安装依赖；锁文件、基础镜像、平台、Dockerfile、
安全补丁或补丁验证脚本变化仍影响依赖缓存身份。前端构建上下文只保留构建必需输入，测试、截图、本地配置和输出不会使源代码复制层失效。
前端测试与完整 TypeScript 构建仍在 CI 的源码 checkout 中执行。

Dockerignore 采用构建输入白名单，避免把工作站运行数据、备份、输出和凭证目录发送到 builder；递归排除 `.env*` 与 Python 字节码。
后端仍使用锁文件哈希安装、固定基础镜像、NLTK 补丁验证与回归、pip check；运行镜像脚本白名单和非 root 用户保持。

可选 `--cache-root` 采用组件独立的 OCI 本地缓存目录：`backend/input`、`frontend/input` 是可选导入，
`backend/output`、`frontend/output` 必须是新目录，用于导出；构建期间不改动输入缓存，缺少输入时正常执行构建。主分支在验证后显式使用 `--promote-cache` 将 output 发布至同一个 input 路径，原 input 改名备份，不做递归删除。restore 与 save 使用相同路径以保持缓存版本一致。

Release Quality 使用固定提交的官方 Buildx Action 与 actions/cache 的独立 restore/save Action。
缓存 key 包含 OS、平台、组件、依赖输入指纹及提交；fallback 只匹配同一组依赖输入。PR 仅恢复并在自己的临时目录构建，使用 `--cache-read-only` 禁用目录导出，
只有非 PR 的 `refs/heads/main` 运行在完整恢复和准入验收通过后才执行远端 save。没有新增 pull_request_target 或 registry 写权限。
缓存传输失败允许退回构建路径，构建/布局/恢复/准入门禁仍要求成功。

当前 PR 不能为默认分支写入新缓存；合并后首次 main 验收通过才生成默认分支缓存。
本地新 builder 导入导出可证明缓存复用机制；不能把它说成该 PR 已获得跨 runner 的默认分支热缓存。
缓存层与 OCI 目录语义参考 [Docker 本地缓存](https://docs.docker.com/build/cache/backends/local/)，
缓存版本包含路径，见 [actions/cache 的版本说明](https://github.com/actions/cache/blob/v4/README.md#cache-version)。层顺序与上下文规则参考 [Docker 缓存优化](https://docs.docker.com/build/cache/optimize/)。

## 检查职责

| 检查 | 负责内容 | 保留原因 |
| --- | --- | --- |
| CI / verification-core | 独立哈希锁定的最小 venv、环境检查及 verification 全套 | 避免实验依赖从部署依赖中偶然获得 |
| CI / backend-unit-and-evaluation | 应用核心测试、覆盖率、mypy/Ruff、评估与告警规则 | 应用/治理反馈；明确忽略 tests/verification，由同 workflow 的独立 job 承担 |
| CI / postgres-integration | 应用 PostgreSQL/RLS/事务/并发/迁移回归 | 同样忽略已独立执行的 verification 套件 |
| CI / frontend、visual-regression | 单元、完整类型/构建、E2E、Windows 截图基线 | 布局和交互均保留 |
| CI / real-user-workflow | 真实登录、租户、审查与布局流程 | 不由静态或 mock 检查替代 |
| CI / supply-chain | 哈希依赖审计、SBOM、npm audit | 与构建缓存命中无关，仍独立运行 |
| Release Quality / public-quality | 完整测试、真实镜像构建凭据、配套恢复及租户准入 | workflow_dispatch 可独立运行，故有意保留完整测试而不依赖另一个 workflow 的结果 |
| Release Quality / governed-release-gate | 授权私有 holdout、复核与正式发布门禁 | 仍仅手动触发；合成或烟雾样本不能替代 |

CI 在所有 PR、main push、v* tag 及手动触发时执行；普通 feature push 由其 PR 检查负责，未创建 PR 时可手动运行。
这样消除同一 feature commit 的 push/PR 双跑，保留七个 CI job 名称与 PR 检查。main 的完整 CI 与独立发布验收保持。
事件过滤行为参考 [GitHub workflow 触发规则](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow)。

## 计时解释

固定 Git 快照、同一机器和相同构建顺序下，冷/热分别至少三次。分别报告依赖安装及补丁校验、COPY、基础镜像查询/解析、
缓存导入/导出与运行布局验证；并行 vertex 耗时不能简单相加为总时间。保留每次原始结果，不只挑选最快样本。

缓存命中用 BuildKit 的 CACHED 证据判定，不根据“这次很快”推断。网络或 registry 查询可能成为热构建的主要耗时，
因此不为总墙钟设置敏感时间门禁，也不把本机结果当作 GitHub runner 或生产环境的性能承诺。
