# Performance Testing

## 使用 Locust 运行性能测试

### 安装依赖

```powershell
python -m pip install -r requirements-performance.txt
```

### 基础负载测试

```bash
# 启动 Locust Web UI
locust -f tests/performance/locustfile.py --host=http://localhost:18081

# 访问 http://localhost:8089 进行测试配置
```

### 命令行模式 (无 UI)

```bash
# 模拟 10 个用户,每秒增加 1 个用户,运行 60 秒
locust -f tests/performance/locustfile.py \
    --host=http://localhost:18081 \
    --users 10 \
    --spawn-rate 1 \
    --run-time 60s \
    --headless

# 高负载测试
locust -f tests/performance/locustfile.py \
    --host=http://localhost:18081 \
    --users 100 \
    --spawn-rate 10 \
    --run-time 300s \
    --headless
```

### 测试场景

#### 1. 合同审查用户 (ContractReviewUser)
- 70% 合同审查任务
- 20% 规则管理
- 10% 评估查询
- 等待时间: 1-5 秒

#### 2. 高负载用户 (HighLoadUser)
- 100% 合同审查
- 等待时间: 0.1-1 秒
- 用于压力测试

#### 3. 管理员用户 (AdminUser)
- 50% 规则管理
- 50% 评估管理
- 等待时间: 2-8 秒

### 性能验收目标

以下数值是发布前需要在目标硬件、目标 PostgreSQL 规模和隔离压测租户上验证的
SLO 候选，不代表当前版本已经达到：

| 指标 | 目标值 |
|------|--------|
| P50 响应时间 | < 200ms (查询) |
| P95 响应时间 | < 1000ms (查询) |
| P99 响应时间 | < 3000ms (查询) |
| 合同审查 P95 | < 30s |
| 吞吐量 | > 50 req/s (单实例) |
| 错误率 | < 1% |

### 结果分析

Locust 会输出以下指标:
- **RPS (Requests Per Second)**: 每秒请求数
- **Response Time**: 响应时间百分位
- **Failures**: 失败率
- **Users**: 并发用户数

### 与 Prometheus 结合

性能测试期间,可以通过 Prometheus 监控:

```promql
# 请求速率
rate(http_requests_total[1m])

# P95 响应时间
histogram_quantile(0.95, rate(http_request_duration_seconds_bucket[5m]))

# 错误率
rate(http_requests_total{status_code=~"5.."}[1m]) / rate(http_requests_total[1m])
```

### 注意事项

1. **数据准备**: 测试前先创建测试报告和规则
2. **认证配置**: 生产环境需要在 `on_start()` 中配置 API Key
3. **数据库清理**: 测试后清理生成的测试数据
4. **资源监控**: 同时监控 CPU、内存、数据库连接池

### 分布式测试

多机器分布式压测:

```bash
# Master 节点
locust -f tests/performance/locustfile.py \
    --master \
    --expect-workers 3

# Worker 节点 (在其他机器上运行)
locust -f tests/performance/locustfile.py \
    --worker \
    --master-host <master-ip>
```
