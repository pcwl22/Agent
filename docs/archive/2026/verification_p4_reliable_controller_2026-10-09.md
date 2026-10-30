# 控制器结果契约与条件路由：离线验收

本步实现 `reliable-controller/v1`，通过 `--controller reliable` 显式启用，使用独立的 `durable-paired/v3` 协议。默认仍为原严格流程；沿用 v5 初稿、v5.1 assessment/judge 提示和证据约束。本步真实 API 调用为 **0**，未证明协作质量或真实成本改善。

动机来自 [三轮开发回归](verification_durable_repeated_2026-10-09.md) 和 [故障诊断](verification_p4_reliability_diagnosis_2026-10-09.md)：复核失败会让最后终态失去合法初稿；候选完全一致时仍进入裁决，增加请求及失败机会。历史请求只是设计依据，不追认成本节省。

## 实现与边界

`app/verification/reliable_adjudication.py` 保存不可变 `initial_decision`、严格 `strict_decision`、`selected_decision`、交付状态、复核状态和错误详情。`decision` 字段仍用于严格计分，暂定初稿只在单独的 `delivery` 中选择，不覆盖失败。

| 情况 | 严格终态 | 交付状态与选择 |
| --- | --- | --- |
| 合法初稿，复核接口/协议失败 | failed | provisional，选择原初稿，保留失败详情 |
| 初稿本身失败，复核未开始 | failed | failed，无选择结果 |
| 最终模型要求人工复核 | needs_review | needs_review，无选择结果 |
| 初稿与合法候选完整答案一致 | completed，原初稿 | completed / consistent，选择原初稿；不调用裁决 |
| 合法候选改变，经裁决完成 | completed，所选候选 | completed / completed，选择严格结果 |

暂定交付没有通过复核，也不保证初稿语义正确；不能算作协作纠错。最终 `needs_review` 不会被原初稿覆盖。失败/待复核初稿不能凭空产生标签。

条件路由先完成原有协议、原文可见性、精确引文、证据绑定和预算校验，再比较完整答案。只忽略 `reason` 和引用/检查列表顺序；**结论、引用原文或已读检查列表改变都继续裁决**。不做引用文本归一化，不只比较标签或 span ID。跳过时记为 `controller_route=skipped_no_change`，保存两个答案指纹，`adjudication_completed=false`；没有伪造模型阶段。

`eval/contract_nli/validate_reliable.py` 独立重算一致条件，复用工具重放和原严格的阶段约束，不依赖运行时的比较/选择函数。`analyze_durable.py` 对 v3 继续交叉核对 SQLite 响应、消息、原文、共享初稿、预算和导出，同时分别输出：

- `metrics`：新控制器协议下的严格终态，包括按声明策略完成的一致跳过；这与旧 v5.1“必须裁决完成”的协议不同。
- `delivery_metrics.status_counts`：完成、暂定、待复核、失败的独立数量。
- `consistent_skips` 与 `model_adjudications_completed`：分别记录控制器跳过和真正完成的模型裁决。
- `selected_quality_including_provisional`：固定全体分母上的交付标签/证据质量，包含暂定初稿；不替代严格指标。
- 配对纠错/退化指标仍使用严格终态；暂定保留初稿不计为净增益。

未完成、可恢复中断、未知在途或部分分支不打开相应 gold 进行效果比较。429 跨分支及重启保持停止，未知在途不自动重发，已保存响应重放不新增请求额度。

## 离线记录

演示入口：`eval/contract_nli/smoke_reliable.py`。使用三例原创合成输入和确定性模拟 provider，故意给出两个错误判断，证明机械一致不会保证语义正确。归档根目录为 `artifacts/verification/p4-reliable-controller-smoke-20261009-v2/`；无版本后缀目录保留首次演示，不作为最终验收记录。

| 场景 | 已记录模拟请求 | 结果 |
| --- | --- | --- |
| 原严格协议 | 18 | 三分支完成，各正确 1/3 |
| 新控制器，一致候选 | 12 | 每个复核分支跳过 3 次裁决，各正确 1/3 |
| 首个 assessment 超时 | 12 | 自查严格正确 0/3，暂定交付后单独质量 1/3，保留 1 条未知 usage |
| 响应保存后、案例提交前中断 | 12 | 第 7 次响应重放；恢复不重复请求，最终 12 条均关联终态 |
| 首个复核请求 429 | 7 | 停止，自查部分分支不评分；再次恢复无新增请求 |
| 首次发送后未知在途 | 0（另有 1 条未知在途） | 恢复 blocked；不自动重发、不评分 |

中断恢复前的审计另保存在 `replay-before-analysis/`：初稿已完成仍不打开 gold，1 条响应尚未关联案例终态；恢复完成后，该响应进入完整终态轨迹。

18 对 12 仅为确定性路由检查，不能当作真实 token、价格、延迟或效果改善。模拟 usage 同样不能当作真实成本。最终发布摘要：[离线演示 JSON](../../../eval/contract_nli/results/p4_reliable_controller_smoke_20261009.json)。

可复现命令（需选择不存在的输出目录）：

```powershell
.venv/Scripts/python.exe -m eval.contract_nli.smoke_reliable --output artifacts/verification/reliable-controller-new-smoke
.venv/Scripts/ruff.exe check app/verification eval/contract_nli tests/verification
$taskTestTemp = 'E:/Agent/work/pytest-reliable-' + [guid]::NewGuid().ToString('N')
.venv/Scripts/python.exe -m pytest tests/verification --confcutdir=tests/verification --basetemp $taskTestTemp -q
```

新控制器单元测试 20 项、持久化集成测试 9 项；定向合计 47 项通过。全核验回归 **469 项通过，112.86 秒**；Ruff 检查通过，8 个改动 Python 文件格式检查通过。测试报告为 `artifacts/verification/p4-reliable-controller-full-tests-20261009.xml`；演示根目录的 `final-checks.json` 核对发布摘要、源码/评测器快照与历史报告保留情况。默认系统临时目录有权限问题，测试使用工作区内的唯一临时目录；没有删除已有测试产物。

## 下一项

先冻结新的小批真实开发对照，固定输入、来源版本、模型别名、预算、指标、分支顺序和停止规则；用同一份初稿比较原严格路径与条件路由，并保留同预算自查对照。不能把控制器改动与角色分工混为一个收益来源。原 34 例已经观察过，只能作为开发回归，不能成为未观察测试集。

若增加密集服务错误停止规则，也要在新协议中预先声明并验证。本步只实现原有首次 429/致命接口错误停止策略，未新增服务错误熔断。当前尚未冻结或运行新真实对照，尚未接入在线核验 API 或证据交互页面。

旧三轮真实记录、gold 和报告未改动。推理源码变更意味着历史冻结实验必须使用其归档源码环境重新审计或恢复；不能用当前源码接续旧批次。当前代码继续支持新建 v2 严格实验和 v3 控制器实验，两者均独立冻结源码与运行身份。

后续进展：已新增 durable v4 同初稿五组对照及全局服务错误停止规则，冻结6例真实开发回归；第46次请求因密集超时自动停止，独立审计通过，未完成新路由比较。见 [真实对照停止记录](verification_p4_controller_comparison_2026-10-09.md)。上面的“下一项”描述本步离线验收完成时的安排，不代表仍未开始真实验证。
