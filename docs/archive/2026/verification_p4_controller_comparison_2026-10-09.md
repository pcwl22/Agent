# 五组控制器与角色对照：冻结开发试验

本步补充 `controller-comparison/v1`、`durable-paired/v4`，比较共用初稿后的原严格自查、新路由自查、新路由独立核查、原严格独立核查。默认严格入口不变。新入口为 `eval/contract_nli/run_controller_comparison.py`，分 prepare / execute 两步，推理和准备不读取 gold，收集结束后再独立审计。

```mermaid
flowchart LR
    P[冻结输入与计划] --> I[一次生成初稿与原文工具轨迹]
    I --> SS[严格自查]
    I --> RS[条件路由自查]
    I --> RR[条件路由独立核查]
    I --> SR[严格独立核查]
    SS --> J[逐请求 SQLite 账本]
    RS --> J
    RR --> J
    SR --> J
    J --> T[收集终止后独立审计]
    G[评测器独占 gold] --> T
    T --> C[控制器比较与角色比较分别报告]
```

## 预先固定的协议

归档根目录：`artifacts/verification/p4-controller-comparison-live-20261009/`。计划 SHA256：`12a37c8f35705438a60016091d9593e258bd7ddb69e8de6863d1dbf7af1f2b88`。`prepared.json` 保存首次计划指纹；开始和恢复前核对计划、模型公开配置、数据、选择的案例及源码快照，收集期间不改推理/评测源码。

输入为已观察 ContractNLI dev 合同13，在准备输入顺序中取前6个命题：nda-1、nda-10、nda-11、nda-12、nda-13、nda-15。每个案例均保留22109字符原文，不截断合同；选择过程不读取 gold。假设子集是小批工程回归，不是完整合同的17项基准，也不是未观察测试集。原三轮34例真实记录保留。

模型使用网站1原别名 `qwen3.8-27b-262k`，别名与真实上游模型身份尚未独立认证；不使用网站5或轮换网站。五组顺序预先固定：initial → strict_self → reliable_self → reliable_reviewer → strict_reviewer。自查先严格后新路由，独立核查顺序反过来，但这种安排不消除服务波动和生成差异。

每组预算：并发1、每请求最多1次尝试、间隔至少10秒、超时60秒、输出4096 token、最多60次请求、最长1200秒。初稿只生成并计费一次，四个分支均引用同一初稿事件指纹；后续 assessment/judge 各自重新请求。角色工具、提示及阶段预算沿用原配置，两个控制器拥有相同组级预算。

新增加的停止规则：所有组共享最近5条已完成的真实请求响应，TIMEOUT、CONNECTION_ERROR、INVALID_PROVIDER_RESPONSE、HTTP 5xx累计达到3次即 `SERVICE_ERROR_CIRCUIT_OPEN`。不把模型协议错误当作服务错误。停止与触发响应在同一 SQLite 事务提交，跨组和重启保持停止，不因重放重复计数。原首次429和致命HTTP错误停止、未知在途禁止自动重发、原时限与额度不重置均保留；不选择性补跑。

## 计分与解释

严格覆盖率、标签正确率、标签与证据联合精确正确率均使用冻结6例分母，失败/人工复核不能从分母移除。新路由额外报告暂定交付、一致跳过和真正完成的模型裁决；暂定初稿不算严格纠错。请求与 usage 来自 SQLite，已知和未知消耗分别列示；没有价格依据时金额为空，不根据输出 token 猜成本。

五组完整结束且可评分时，同时输出控制器比较（同一角色：严格→新路由）和角色比较（同一控制器：自查→独立核查）。未完成对照不报告这两类比较。初稿相同不代表后续候选相同，真实请求量差异还受检索动作、随机生成及服务影响；不能把单次观察当作控制器或角色的因果收益。

工程验收：新增15项五组、假设子集、全局服务窗口、原子停止、恢复、顺序与审计测试；484项全核验回归通过（136.93秒）。新增冻结入口6项测试通过（2.13秒），覆盖准备阶段不读取gold、冻结变化阻止请求和终态禁止重跑。Ruff及7个改动文件格式检查通过。

只读报告导出入口 `scripts/report_controller_comparison.py` 核对冻结指纹、收集终态、独立审计副本、数据库响应和案例哈希，报告未评分分支为空，不再次读取原始gold或请求模型；新增3项测试最终通过（4.21秒），部分交付只统计操作状态，不计算质量。模型响应耗时与端到端延迟分别解释，不把只统计响应的耗时当作完整用户等待时间。

## 收集状态

真实收集已按冻结规则停止，并通过独立审计。请求42、43、46均超时，最近5条响应（42—46）出现3次服务错误，触发 `SERVICE_ERROR_CIRCUIT_OPEN`。第46次之后未继续请求；未轮换网站、未恢复已停止批次、未补跑失败项。没有完整五组配对，`policy_comparisons` 和 `role_comparisons` 均为空，新路由效果及请求节省无法比较。

| 分支 | 已保存案例 | 完成判断 | 标签正确（分母6） | 标签与证据联合精确正确（分母6） | 请求 | usage未知 |
| --- | --- | --- | --- | --- | --- | --- |
| 初稿 | 6 | 4 | 4 | 2 | 33 | 2 |
| 严格自查 | 6 | 2 | 2 | 2 | 10 | 2 |
| 新路由自查 | 2 | 未评分 | 未评分 | 未评分 | 3 | 1 |
| 新路由独立核查 | 0 | 未评分 | 未评分 | 未评分 | 0 | 0 |
| 严格独立核查 | 0 | 未评分 | 未评分 | 未评分 | 0 | 0 |

总计46条已记录请求，41条usage已知、5条未知（均TIMEOUT）；已知输入513911 token、输出11079 token，金额为空。46条均关联到终态轨迹，没有仅响应未关联案例、未知在途或未发送预留。初稿/严格自查完整收集后可分别评分，其余分支不评分；未运行案例没有伪造为模型失败。

新路由自查保存的两个案例中，nda-1继承失败初稿，无选择结果；nda-10复核超时后严格终态仍failed，交付标为provisional，选择经过原文与原始响应校验的不可变初稿。本批没有合法一致候选完成跳过裁决；这一条暂定交付是故障处理工程证据，不是新路由纠错或质量收益。

最终报告为 `report-v2/report.json`、`report-v2/report.md`，首次 `report/` 保留为中间版本。发布摘要：[五组试验停止记录](../../../eval/contract_nli/results/p4_controller_comparison_live_20261009.json)。`final-checks.json`保存源码/数据/审计/报告哈希、停止窗口、测试和凭据扫描核对结果。

下一项先做独立接口稳定性验证，区分短/长上下文响应、生成耗时与当前超时配置，再决定是否用新预算或新接口冻结一批对照。不能在这一已停止批次中途放宽阈值或继续请求，也不能从未完成分支得出角色优劣。

后续独立探测（2026-10-09）已完成收集与审计：冻结16次原创合成任务计划，前3次60/120/120秒配置均超时并停止，13次未发送；没有稳定性改善结论。此处五组实验及发布摘要保持不变，不继续或补跑。下一项先选择候选接口/模型做独立验证；详见 [接口探测及配置决策](provider_stability_2026-10-09.md)。

复现需选择全新输出目录；终态不得重跑，recoverable interruption才使用 `--resume`，使用匹配的归档代码环境：

```powershell
.venv/Scripts/python.exe -m eval.contract_nli.run_controller_comparison --dataset data/external/contract_nli/prepared-v1/dev --output artifacts/verification/new-controller-pilot --site 1 --model qwen3.8-27b-262k --prepare
.venv/Scripts/python.exe -u -m eval.contract_nli.run_controller_comparison --dataset data/external/contract_nli/prepared-v1/dev --output artifacts/verification/new-controller-pilot --site 1 --model qwen3.8-27b-262k
```
