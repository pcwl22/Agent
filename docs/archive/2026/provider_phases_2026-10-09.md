# 请求阶段诊断与 Ministral 独立探测

日期：2026-10-09。目标：补齐请求阶段可观测性，独立验证网站1 `ministral-14b-latest`；此前Qwen/Grok停止批次与中断记录保持归档，不补跑，不推导历史超时所处阶段。

## 工程变更

`ChatProvider`新增可选 `observer`。未配置观察器时沿用原参数、输出与错误契约。观察点仅发送事件名、累计经过时间、HTTP状态、读取字节数、错误常量和阶段，不发送提示、回答、请求头、密钥或服务端错误正文。观察器异常只暴露固定错误码，主账本保留未知在途，不自动重发。

- `request_started`：准备调用传输。
- `response_headers`：`open()`返回HTTP响应，记录状态码。
- `response_body`：完整有界正文读取结束；HTTP 400只读取最多4096字节错误片段，标明 `error_excerpt`。
- `decoded`：响应信封解析完成；严格任务JSON评分仍由探测器独立执行。
- `failure`：记录 `awaiting_headers`、`reading_body`、`reading_error_body`、`http_error_status` 或 `decoding` 与错误常量。

HTTP 400错误片段读取遇到超时/连接错误时，现在转换为结构化ProviderError，避免仅留下未知在途。正常HTTP/JSON传输参数、严格任务通过标准及服务停止条件不变。

`scripts/probe_provider_phases.py`使用原持久化探测入口，增加 `provider-phases/v1`冻结与SQLite `transport`表：阶段观察点即时持久化，最终与请求签名、配置超时、清洗后回答/错误哈希关联。阶段记录和主响应分两次提交；若在两次提交之间中断，即使阶段已finished，主响应未提交仍记未知在途，禁止重发，不从阶段哈希恢复或猜测模型回答。

独立审计检查阶段顺序、时间单调性、状态、请求与响应哈希、成功解析/失败边界，并重新审计主账本。没有观察点的旧实验不补造阶段记录；历史审计使用归档代码和副本，不能用当前修改后的源码接续旧冻结实验。

## 冻结探测

候选选择依据是上一轮目录快照中仍存在，以及10月4日严格合成提取的历史通过记录；不证明底层模型身份或当前可用。此次不再次请求目录，不请求网站2/5，也不在失败后切换候选。

使用原 `provider-stability/v1`固定结构：短/长合成输入2975/60767字符，3/48条记录输出，60/120秒配置超时，每单元两轮，共16次，全新随机代码。单并发、最短发送间隔10秒、输出上限4096 token、原发送预算2400秒，不重试。首次429/致命HTTP/凭据回显/输入拒绝/响应超限停止；最近5条记录响应中3条服务错误停止。未知在途不重发；停机终态不重跑。

准备与真实收集均使用新目录；基本计划和阶段计划分别保存哈希及源码副本。阶段诊断不改变请求消息或服务参数。目录快照、旧中断/停止批次的发布结果独立保存，不合并为质量或稳定性排行榜。

## 测试与解释边界

24项新增阶段测试覆盖响应头等待超时、正文读取超时、HTTP错误片段超时、解析/响应上限、观察器异常、凭据回显、429/认证拒绝、持久化重放、未知在途、阶段与响应提交间隙、冻结计划变化及重算哈希后的篡改检测。核验模块全量550项测试通过（144.38秒）；直连配置隔离另有4项测试通过（0.13秒），未再次执行全量。Ruff和改动文件格式检查通过。

等待响应头包含本机处理、DNS、TCP、TLS、上传、网关及远端等待，不能细分为排队或模型推理。它不是首token耗时。非流式完整正文读取也不是模型解码时间；代理可能先缓冲整个回答。累计时间及阶段差值包含观察点SQLite提交开销，主响应总时间还包括外围诊断初始化；不将其当作纯网络或供应商SLA。

`urllib`配置超时作用于阻塞操作，不保证总墙钟截止；发送预算不主动中止已运行的传输。参考 [Python urllib文档](https://docs.python.org/3.12/library/urllib.request.html#urllib.request.urlopen)、[HTTPResponse读取说明](https://docs.python.org/3.12/library/http.client.html#http.client.HTTPResponse.read)。每单元两次观察是探索性探测，不估计P95、生产可用性或合同质量。usage仅服务端返回、金额保持为空。

## 收集状态

真实收集在第3次请求HTTP_401后按规则停止，13次未发送；没有修改鉴权、重试、切换网站或接续停止批次。阶段记录、主账本和两次只读审计一致，3条均关联终态，未知在途、未发送预留和仅响应未关联案例均为0。

冻结目录：`artifacts/verification/provider-phases-ministral14b-20261009/`。基本计划SHA-256 `6030641e6b9dafac4c91cf6265bd366795adc6ad2d4d864cbb496674912cf144`；阶段计划SHA-256 `5668b8e6f3e131469e21e20e677f639adeba730e963b93613989be31752cb7dd`。源码和两个计划的副本随审计保存；之前105份发布/账本/计划产物核对哈希不变，没有用新代码重算旧推理。

| 请求 | 输入字符数 | 输出记录数 | 配置超时秒 | 响应总耗时秒 | 响应头经过秒 | 正文阶段秒 | 结果 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 01 | 2975 | 3 | 60 | 4.141 | 4.109 | 0.016 | JSON合法，3个记录编号错误 |
| 02 | 60767 | 48 | 120 | 24.531 | 24.500 | 0.016 | JSON合法，46个记录编号错误 |
| 03 | 2975 | 48 | 120 | 1.640 | 1.625 | 未读取 | HTTP_401，http_error_status |

前两条回答键、字段和类型符合要求，验证码全部正确、正常结束；错误是原文记录编号不匹配，不是JSON格式或缺少字段。严格任务通过数为0；8个单元均未完成预定两轮，所有通过率为空，不把13次未执行任务计算为模型失败。3个请求usage已知2个、未知1个，已知输入19817、输出1867 token；金额未知。

本机单调时钟在闭合检查时报告 `GetTickCount64()`、分辨率0.015625秒，保存于 `clock-observation.json`。16ms正文差值包含时钟量化与阶段写入开销，不能解释为精确网络读取时间。此次成功获得阶段观测，但没有观察到传输超时；更不能据此确定前几轮Qwen/Grok超时发生在哪一阶段。

发布结果：[阶段审计摘要](../../../eval/contract_nli/results/provider_phases_ministral14b_20261009.json)。本地 `report.md`、`output-diagnostics.json`及 `final-checks.json`分别保存阶段表、编号错误诊断及源码/账本/历史记录/测试/凭据核对。正常回答原文与清洗后usage保存于主账本，HTTP错误正文不保存。

配置决策：该候选未通过接口与任务接入验收，不升级合同效果对照。HTTP401只证明该请求被拒绝，不能仅凭客户端信息确定是账户密钥、权限、配额、网关路由还是上游鉴权问题；前两条成功也不证明持续授权。

用户已选择新增官方/稳定直连，当前转向该路线，不再继续现有中转候选遍历。独立本地profile `.env.direct`已生成且被Git忽略，只缺 `LLM_API_KEY`，本轮官方调用0。参见 [直连接入准备](direct_provider_setup_2026-10-09.md)；填写后先冻结直连模式及小批诊断，再决定新合同对照。

## 复现

使用匹配冻结代码及全新目录；`--prepare`不请求API，`--audit-only`不读取密钥或请求模型。

```powershell
.venv/Scripts/python.exe -m scripts.probe_provider_phases --output artifacts/verification/new-phase-probe --site 1 --model ministral-14b-latest --prepare
.venv/Scripts/python.exe -u -m scripts.probe_provider_phases --output artifacts/verification/new-phase-probe --site 1 --model ministral-14b-latest
.venv/Scripts/python.exe -m scripts.probe_provider_phases --output artifacts/verification/new-phase-probe --audit-only --analysis artifacts/verification/new-phase-probe/new-audit
```
