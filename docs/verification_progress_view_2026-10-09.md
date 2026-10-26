# 本地评测进度页

为正在采集的三轮配对开发回归提供只读页面，每10秒从本地账本刷新一次，无需反复发送消息才能查看进度。访问地址为`http://127.0.0.1:8768`。本页用于运行观察，P5效果评测与P6完整产品仍待验收。

页面显示批次/轮次状态，以及初稿、自查、独立审查各自的已保存终态、成功判断/失败/待复核计数、已返回及在途请求、未知usage、已知token和接口错误码。成功判断指协议终态有效，不表示标签或证据正确。所有重复使用相同案例；轮次数不增加不同案例数量。

页面从`batch.json`、`plan.json`及每轮SQLite读取数据，每个数据库采用只读事务快照，不打开gold、模型输入文件、环境密钥，也不返回合同文本、预测标签或提示轨迹。监控没有发起模型请求、恢复或改写实验的入口。正常采集中在途请求单独显示，不能直接将其称为未知usage；批次中断时也不会自动重发。

实现为`scripts/serve_verification_progress.py`，仅绑定`127.0.0.1`，提供固定GET路由`/`和`/api/progress`；其他文件路径不提供服务。浏览器刷新只请求本地状态接口。它与冻结的推理/评测源码分离，不修改运行中的协议、预算或收尾流程。

```powershell
& ./.venv/Scripts/python.exe -u -m scripts.serve_verification_progress --batch artifacts/verification/p4-durable-dev13-16-20261009 --port 8768
```

当前已用隐藏进程启动，PID保存在`work/verification-progress-20261009.pid`，日志为相邻`.stdout.log`/`.stderr.log`。该端口已有服务时勿重复启动。重新启动或停止时先核对PID对应的进程仍为本次服务。

新增3项离线测试通过，验证查询前后实验文件字节不变、缺少gold仍可读取、不返回合同文本/标签/轨迹、不会追加模型请求、正常在途与未知usage区分、停止原因显示，以及HTTP固定路由和Host限制。Ruff与内嵌JavaScript语法检查通过；已通过真实HTTP接口读取当前批次数据，服务器没有错误日志。测试记录为`artifacts/verification/p4-progress-view-tests-20261009.xml`。

已向Codex右侧浏览器面板提交打开请求。浏览器自动检查受环境`helper_unknown_error: setup refresh had errors`阻塞，本轮未取得页面视觉验证；不将HTTP测试与脚本语法检查写成浏览器端到端验收。

每个SQLite快照内部一致，但批次JSON与多个数据库之间不是一个全局事务，轮次切换时可能暂时看到不同时间点的数据。页面不承担完整审计，最终质量与消耗结论以整批结束后的独立审计和`report/report.json`为准；页面只显示报告文件是否已生成，不重新评分或验证报告内容。

当前三轮采集、独立审计及自动导出已经完成；进度页仍提供本机查看，状态应为采集结束，全部分支各34条终态，累计930条已返回请求、164条usage未知、0条在途。质量结果见 [完整报告](verification_durable_repeated_2026-10-09.md)。
