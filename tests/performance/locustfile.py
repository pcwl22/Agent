"""性能测试套件 - 使用 Locust 进行负载测试

测试场景:
1. 合同审查端点 (同步和异步)
2. 报告查询
3. 规则测试
4. 认证流程

运行方式:
    locust -f tests/performance/locustfile.py --host=http://localhost:18081

Web UI: http://localhost:8089
"""
from __future__ import annotations

from locust import HttpUser, TaskSet, between, task


class ContractReviewTasks(TaskSet):
    """合同审查相关的性能测试任务。"""

    def on_start(self):
        """每个模拟用户启动时执行,设置认证。"""
        # 开发环境无认证,生产环境需配置 API Key
        self.headers = {}
        # self.headers = {"X-API-Key": "your-api-key-here"}

    @task(3)
    def list_reports(self):
        """查询报告列表 (高频操作)。"""
        self.client.get("/reports", headers=self.headers)

    @task(2)
    def get_report(self):
        """获取单个报告详情。"""
        # 使用固定的测试报告 ID,实际测试时需要先创建
        report_id = "rpt-test-performance-001"
        self.client.get(f"/report/{report_id}", headers=self.headers)

    @task(1)
    def review_contract_async(self):
        """创建异步审查任务 (模拟真实上传)。"""
        # 使用小型测试合同文件
        test_file_content = """
        合同编号: TEST-2024-001

        甲方: 测试公司A
        乙方: 测试公司B

        第一条 合同目的
        本合同用于性能测试,模拟真实合同审查流程。

        第二条 付款条款
        甲方应在收到发票后90日内付款。

        第三条 违约责任
        任何一方违约,应承担违约责任。
        """.encode("utf-8")

        files = {"file": ("test_contract.txt", test_file_content, "text/plain")}
        data = {
            "span_extraction": "false",
            "review_perspective": "neutral",
        }
        self.client.post(
            "/review-jobs",
            files=files,
            data=data,
            headers=self.headers,
        )

    @task(2)
    def test_rules(self):
        """测试规则引擎 (中频操作)。"""
        test_text = "甲方应在收到发票后90日内付款,逾期不支付违约金。"
        self.client.post(
            "/rules/test",
            json={"text": test_text, "contract_type": "auto"},
            headers=self.headers,
        )

    @task(1)
    def health_check(self):
        """健康检查端点 (低频,但应该非常快)。"""
        self.client.get("/health")


class RuleTasks(TaskSet):
    """规则管理相关的性能测试任务。"""

    def on_start(self):
        self.headers = {}

    @task(5)
    def list_rules(self):
        """查询规则列表。"""
        self.client.get("/rules", headers=self.headers)

    @task(1)
    def list_rule_versions(self):
        """查询规则版本历史。"""
        self.client.get("/rules/versions?limit=20", headers=self.headers)


class EvaluationTasks(TaskSet):
    """评估和反馈相关的性能测试任务。"""

    def on_start(self):
        self.headers = {}

    @task(3)
    def evaluation_summary(self):
        """查询评估摘要。"""
        self.client.get("/evaluation/summary", headers=self.headers)

    @task(2)
    def feedback_summary(self):
        """查询反馈摘要。"""
        self.client.get("/feedback/summary", headers=self.headers)

    @task(1)
    def list_real_samples(self):
        """查询真实样本列表。"""
        self.client.get("/evaluation/real-samples?limit=50", headers=self.headers)


class ContractReviewUser(HttpUser):
    """模拟合同审查用户的行为模式。"""

    tasks = {
        ContractReviewTasks: 7,  # 70% 的用户主要做合同审查
        RuleTasks: 2,  # 20% 的用户管理规则
        EvaluationTasks: 1,  # 10% 的用户查看评估
    }

    # 用户在任务之间的等待时间 (模拟真实用户思考时间)
    wait_time = between(1, 5)  # 1-5 秒


class HighLoadUser(HttpUser):
    """高负载场景:模拟压力测试。"""

    tasks = [ContractReviewTasks]
    wait_time = between(0.1, 1)  # 更快的请求频率


class AdminUser(HttpUser):
    """管理员用户:主要操作规则和评估。"""

    tasks = {
        RuleTasks: 5,
        EvaluationTasks: 5,
    }
    wait_time = between(2, 8)
