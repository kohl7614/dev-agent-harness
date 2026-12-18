from types import SimpleNamespace

import pytest

from eval import exec_scorer


def test_sandbox_agent_binds_the_sandbox_as_backend(monkeypatch):
    sandbox = object()
    captured = {}

    monkeypatch.setattr(exec_scorer, "build_model", lambda: object())

    def fake_create_deep_agent(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(exec_scorer, "create_deep_agent", fake_create_deep_agent)

    exec_scorer.build_sandbox_agent(sandbox)

    assert captured["backend"] is sandbox
    assert captured["skills"] == ["/home/agent/skills"]
    assert captured["memory"] == ["/home/agent/AGENTS.md"]


@pytest.mark.asyncio
async def test_score_by_execution_uses_agent_bound_to_fresh_sandbox(monkeypatch):
    class FakeSandbox:
        workdir = "/home/agent"

        def __init__(self):
            self.uploads = []
            self.commands = []

        def upload_files(self, files):
            self.uploads.extend(files)

        def execute(self, command):
            self.commands.append(command)
            return SimpleNamespace(output="1 passed")

        def download_files(self, paths):
            return [SimpleNamespace(content=b"def calc_total():\n    pass\n")]

    class FakeAgent:
        def __init__(self, record):
            self.record = record

        async def ainvoke(self, *args, **kwargs):
            self.record.append("invoked")
            return {"messages": []}

    sandbox = FakeSandbox()
    used = {}
    sandbox_agent = FakeAgent(used.setdefault("sandbox_agent", []))
    host_agent = FakeAgent(used.setdefault("host_agent", []))

    async def fake_create():
        return sandbox

    async def fake_seed(_sandbox):
        return None

    async def fake_destroy(_sandbox):
        used["destroyed"] = True

    def fake_build(sb):
        used["bound_sandbox"] = sb
        return sandbox_agent

    monkeypatch.setattr(exec_scorer, "create_one_sandbox", fake_create)
    monkeypatch.setattr(exec_scorer, "seed_project", fake_seed)
    monkeypatch.setattr(exec_scorer, "destroy_sandbox", fake_destroy)
    monkeypatch.setattr(exec_scorer, "build_sandbox_agent", fake_build)

    case = {
        "id": "exec-test",
        "issue": "implement calc_total",
        "test_file": "/home/agent/tests/test_calc.py",
        "test_code": "def test_ok(): assert True",
        "target_file": "app/calc.py",
    }

    result = await exec_scorer.score_by_execution(host_agent, case)

    assert used["bound_sandbox"] is sandbox
    assert used["sandbox_agent"] == ["invoked"]
    assert used["host_agent"] == []
    assert result["score"] == 1.0
    assert sandbox.uploads[0][0] == "/home/agent/tests/test_calc.py"
    assert used["destroyed"] is True
