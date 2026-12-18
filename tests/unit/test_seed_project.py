from types import SimpleNamespace

import pytest

from sandbox import docker_manager


@pytest.mark.asyncio
async def test_seed_project_uploads_through_sandbox_instead_of_docker_cp(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("x = 1\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text("def test_x():\n    assert True\n")
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / "skill.md").write_text("skill\n")
    (tmp_path / "AGENTS.md").write_text("rules\n")
    (tmp_path / ".env").write_text("SECRET=should-not-be-seeded\n")

    uploaded = []

    class FakeSandbox:
        workdir = "/home/agent"
        container_id = "fake"

        def upload_files(self, files):
            uploaded.extend(files)
            return [SimpleNamespace(path=path, error=None) for path, _ in files]

    sandbox = FakeSandbox()

    await docker_manager.seed_project(sandbox, root=tmp_path)

    paths = {path for path, _ in uploaded}
    assert "/home/agent/app/main.py" in paths
    assert "/home/agent/tests/test_x.py" in paths
    assert "/home/agent/skills/skill.md" in paths
    assert "/home/agent/AGENTS.md" in paths
    assert "/home/agent/.env" not in paths
