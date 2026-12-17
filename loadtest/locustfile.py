"""ShanYangClaw / DevMate 服务压测脚本。

用法：
    uv run locust -f loadtest/locustfile.py --host http://127.0.0.1:18700
"""
from locust import HttpUser, between, task


class LightUser(HttpUser):
    """压轻量端点，测框架吞吐，不触发 agent。"""

    wait_time = between(1, 2)

    @task
    def health(self):
        self.client.get("/readyz")


class JobUser(HttpUser):
    """压 /jobs 端到端。会真实执行 agent，只适合小规模压测。"""

    wait_time = between(2, 5)

    @task
    def submit_job(self):
        self.client.post(
            "/jobs",
            json={"text": "用一句话解释幂等性", "user_id": "lt"},
            headers={"X-API-Key": "key-a"},
        )
