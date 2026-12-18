from types import SimpleNamespace

import pytest

from agent import main as agent_main
from middleware.concurrency import LLMConcurrencyMiddleware
from middleware.context import RequestContextMiddleware
from middleware.cost import CostMeterMiddleware
from middleware.audit import ToolAuditMiddleware
from langchain.agents.middleware import ModelFallbackMiddleware


@pytest.mark.asyncio
async def test_build_sandbox_backend_uses_docker_when_configured(monkeypatch):
    settings = SimpleNamespace(sandbox_provider="docker", sandbox_workdir="/home/agent")
    monkeypatch.setattr(agent_main, "get_settings", lambda: settings)

    fake_sandbox = object()
    seeded = []

    async def fake_create():
        return fake_sandbox

    async def fake_seed(sandbox):
        seeded.append(sandbox)

    monkeypatch.setattr("sandbox.docker_manager.create_one_sandbox", fake_create)
    monkeypatch.setattr("sandbox.docker_manager.seed_project", fake_seed)

    backend, sandbox, client, workdir = await agent_main.build_sandbox_backend("thread-1")

    assert backend is fake_sandbox
    assert sandbox is fake_sandbox
    assert client is None
    assert workdir == "/home/agent"
    assert seeded == [fake_sandbox]


@pytest.mark.asyncio
async def test_build_sandbox_backend_passes_thread_id_to_daytona(monkeypatch):
    settings = SimpleNamespace(sandbox_provider="daytona", sandbox_workdir="/home/agent")
    monkeypatch.setattr(agent_main, "get_settings", lambda: settings)

    backend, sandbox, client, workdir = object(), object(), object(), "/home/daytona"
    seen = {}

    def fake_get(thread_id):
        seen["thread_id"] = thread_id
        return backend, sandbox, client, workdir

    monkeypatch.setattr("sandbox.manager.get_or_create_sandbox_backend", fake_get)

    got = await agent_main.build_sandbox_backend("thread-2")

    assert seen["thread_id"] == "thread-2"
    assert got == (backend, sandbox, client, workdir)


@pytest.mark.asyncio
async def test_team_agent_wires_all_five_middleware_and_returns_backend(monkeypatch):
    fake_backend, fake_sandbox, fake_client = object(), object(), object()
    captured = {}

    async def fake_sandbox_backend(thread_id):
        captured["thread_id"] = thread_id
        return fake_backend, fake_sandbox, fake_client, "/home/agent"

    def fake_create_deep_agent(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(agent_main, "build_sandbox_backend", fake_sandbox_backend)
    monkeypatch.setattr(agent_main, "build_model", lambda: object())
    monkeypatch.setattr(agent_main, "build_subagents", lambda workdir: [])
    monkeypatch.setattr(agent_main, "create_deep_agent", fake_create_deep_agent)

    agent, sandbox, client, backend = await agent_main.build_team_agent("thread-3")

    assert agent is not None
    assert sandbox is fake_sandbox
    assert client is fake_client
    assert backend is fake_backend
    assert captured["thread_id"] == "thread-3"
    assert captured["backend"] is fake_backend
    assert {type(m) for m in captured["middleware"]} == {
        RequestContextMiddleware,
        ToolAuditMiddleware,
        CostMeterMiddleware,
        LLMConcurrencyMiddleware,
        ModelFallbackMiddleware,
    }
