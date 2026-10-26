# 验证实验子系统（app/verification）

本包是一套**离线**的合同命题核验实验装置：给定合同与待核验命题，产出「支持 / 矛盾 / 未提及」判定及原文证据，用于对比不同 prompt、工具协议、控制器和模型的表现。

它不属于产品运行链路：

- `app/api.py`、`app/routers/`、`app/services/` 不 import 本包，服务启动与请求处理都不依赖它。
- 本包只被三类入口使用：`tests/verification/`（单元与契约测试）、`eval/contract_nli/`（评估与打分）、`scripts/probe_*` / `run_*_pilot`（一次性探针）。
- 依赖与版本单独锁定在根目录 `requirements-verification.txt` / `requirements-verification.lock.txt`，与生产 `requirements.txt` 分离。
- CI 由 `.github/workflows/ci.yml` 的 `verification-core` job 单独执行：安装验证锁文件 → `pip check` → 环境自检 → 锁文件可重建校验 → ruff → `pytest tests/verification`。

## 入口

```powershell
python -m pytest tests/verification -q
python -m eval.contract_nli.score --help
```

## 已知边界

- 现在仍位于 `app/` 包内，因此会随 `COPY app ./app` 进入生产镜像。迁到顶层 `verification/` 需要同步修改 134 个 import 引用（包内 40、测试 60、eval 19、scripts 15），列为 `docs/optimization_plan_20261026.md` 的 Phase 1.3。
- 本包的运行记录（pilot / smoke / 阶段报告）归档在 `docs/archive/2026/`，不要新增到 `docs/` 顶层。
- 这些实验的分数只用于方法对比，不代表中文法律风险的准确率，也不能替代私有 holdout 评估。
