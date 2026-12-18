import pytest

from agent import dispatcher


@pytest.mark.asyncio
async def test_run_issue_downloads_artifacts_with_backend_and_closes_sandbox(monkeypatch):
    backend = object()
    sandbox = object()
    client = object()
    events = []

    class FakeAgent:
        async def ainvoke(self, *args, **kwargs):
            return {"messages": []}

    async def fake_build(thread_id, user_id="anonymous", channel="cli"):
        events.append(("build", thread_id))
        return FakeAgent(), sandbox, client, backend

    def fake_download(sb, paths):
        events.append(("download", sb, paths))
        return {"/home/agent/app/x.py": b"x"}

    async def fake_close(sb):
        events.append(("close", sb))

    monkeypatch.setattr(dispatcher, "build_team_agent", fake_build)
    monkeypatch.setattr(dispatcher, "download_artifacts", fake_download)
    monkeypatch.setattr(dispatcher, "close_sandbox", fake_close)

    result = await dispatcher.run_issue("do the task", fetch_paths=["/home/agent/app/x.py"])

    assert result["artifacts"] == {"/home/agent/app/x.py": b"x"}
    assert ("download", backend, ["/home/agent/app/x.py"]) in events
    assert ("close", sandbox) in events
