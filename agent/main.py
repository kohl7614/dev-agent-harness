"""DevMate 主 Agent：单 Agent 服务路径与多子代理团队路径。"""
from pathlib import Path

from deepagents import create_deep_agent
from deepagents.backends import FilesystemBackend
from langchain.chat_models import init_chat_model

from infra.fallback import build_fallback_middleware
from infra.logging import get_logger
from infra.settings import get_settings
from middleware.audit import ToolAuditMiddleware
from middleware.concurrency import LLMConcurrencyMiddleware
from middleware.context import RequestContextMiddleware
from middleware.cost import CostMeterMiddleware
from subagents.profiles import build_subagents
from tools.mcp import MCPManager
from tools.registry import get_tools

logger = get_logger()

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEVMATE_SYSTEM_PROMPT = """你是 DevMate，一个严谨的研发助手，服务于一个 Python / FastAPI 订单微服务团队。

工作准则：
- 动手前先用 write_todos 写出清晰的任务清单，并随进展更新它。
- 写代码遵循团队规范（见你已加载的 skills 与 AGENTS.md），不臆测，信息不足先读相关文件。
- 每次改动后，用一两句话说明"改了什么、为什么这么改"。
"""


def build_model():
    s = get_settings()
    return init_chat_model(
        model=s.model_name,
        model_provider=s.model_provider,
        api_key=s.api_key.get_secret_value(),
        base_url=s.base_url,
        temperature=0,
        max_retries=s.max_retries,
        timeout=s.timeout,
    )


def _middleware(user_id: str, channel: str):
    return [
        RequestContextMiddleware(user_id=user_id, channel=channel),
        ToolAuditMiddleware(),
        CostMeterMiddleware(),
        LLMConcurrencyMiddleware(),
        build_fallback_middleware(),
    ]


def build_agent(checkpointer=None, store=None, user_id="anonymous", channel="api"):
    """服务化版本：checkpointer/store 由外部传入并复用，不传时使用进程内默认实现。"""
    backend = FilesystemBackend(root_dir=str(PROJECT_ROOT), virtual_mode=True)
    return create_deep_agent(
        model=build_model(),
        system_prompt=DEVMATE_SYSTEM_PROMPT,
        backend=backend,
        skills=[str(PROJECT_ROOT / "skills")],
        memory=[str(PROJECT_ROOT / "AGENTS.md")],
        tools=get_tools("git", "search"),
        middleware=_middleware(user_id, channel),
        checkpointer=checkpointer,
        store=store,
    )


async def build_agent_with_mcp(
    checkpointer=None,
    store=None,
    user_id="anonymous",
    channel="api",
):
    """带 MCP 工具的构建版本。MCP server 由 settings.mcp_servers 配置。"""
    mcp_tools = await MCPManager.from_settings().get_tools()
    backend = FilesystemBackend(root_dir=str(PROJECT_ROOT), virtual_mode=True)
    return create_deep_agent(
        model=build_model(),
        system_prompt=DEVMATE_SYSTEM_PROMPT,
        backend=backend,
        skills=[str(PROJECT_ROOT / "skills")],
        memory=[str(PROJECT_ROOT / "AGENTS.md")],
        tools=get_tools("git", "search", "test") + mcp_tools,
        middleware=_middleware(user_id, channel),
        checkpointer=checkpointer,
        store=store,
    )


async def build_team_agent(thread_id: str, user_id: str = "anonymous", channel: str = "cli"):
    """五子代理团队 + 沙箱后端（项目会 seed 进沙箱工作目录）。

    返回 (agent, sandbox, client, backend)。按 SYC_SANDBOX_PROVIDER 选择
    Docker 或 Daytona，调用方在任务结束后负责清理沙箱。
    """
    sandbox_backend, sandbox, client, workdir = await build_sandbox_backend(thread_id)

    agent = create_deep_agent(
        model=build_model(),
        system_prompt=DEVMATE_SYSTEM_PROMPT + (
            f"\n\n【执行环境与路径规则——必须严格遵守】"
            f"\n你运行在一个沙箱里，项目代码已位于 `{workdir}/` 下（含 `{workdir}/app/`、`{workdir}/tests/`）。"
            f"\n⚠️ 所有文件操作（write_file/edit_file/read_file）和命令（execute）都【必须】使用以 `{workdir}/` 开头的【绝对路径】。"
            f"\n✅ 正确：写测试到 `{workdir}/tests/test_pricing.py`、改代码 `{workdir}/app/pricing.py`、"
            f"跑测试 `cd {workdir} && python -m pytest -q`。"
            f"\n❌ 错误（会因权限被拒绝，绝不要这样）：`/test_pricing.py`、`test_pricing.py`、`/app/pricing.py` 这类根路径或相对路径。"
            f"\n如果你不确定某文件在哪，先用 `ls {workdir}` 查看，再用绝对路径操作。"
            "\n\n你是团队负责人：对复杂 Issue，先用 task() 委派给 planner 规划，"
            "再依次委派 researcher/coder/tester/reviewer。你只做协调，不亲自写大量代码。"
            "委派时，把上面的【绝对路径规则】一并转达给子代理。"
        ),
        backend=sandbox_backend,
        subagents=build_subagents(workdir),
        skills=[f"{workdir}/skills"],
        memory=[f"{workdir}/AGENTS.md"],
        middleware=_middleware(user_id, channel),
    )
    logger.info("DevMate 团队版构建完成：5 子代理 + 沙箱后端（项目已 seed 到 {}）", workdir)
    return agent, sandbox, client, sandbox_backend


async def build_sandbox_backend(thread_id: str = "default"):
    """按 SYC_SANDBOX_PROVIDER 选用沙箱后端。

    返回 (backend, sandbox, client, workdir)：
      - Docker：backend/sandbox 是同一个 DockerSandbox，client 为 None；
      - Daytona：backend 是 DaytonaSandbox，sandbox/client 用于生命周期管理。
    """
    s = get_settings()
    if s.sandbox_provider == "docker":
        from sandbox.docker_manager import create_one_sandbox, seed_project
        sb = await create_one_sandbox()
        await seed_project(sb)
        return sb, sb, None, s.sandbox_workdir
    from sandbox.manager import get_or_create_sandbox_backend as get_backend
    return get_backend(thread_id)
