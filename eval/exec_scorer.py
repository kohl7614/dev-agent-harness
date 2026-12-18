"""eval/exec_scorer.py —— 客观评分：沙箱 pytest 通过率 + 规范静态检查

复用 Docker 沙箱（create_one_sandbox / seed_project / destroy_sandbox）。
客观评分结果是 0/1（测试过则 1）——能运行验证的任务结果是确定的，不需要模糊打分。
"""
import ast

from deepagents import create_deep_agent

from agent.main import DEVMATE_SYSTEM_PROMPT, build_model
from sandbox.docker_manager import create_one_sandbox, seed_project, destroy_sandbox


def build_sandbox_agent(sandbox):
    """为代码题构建一个文件后端绑定在当前沙箱的 Agent。

    不能复用调用方传进来的 build_agent()：它的 FilesystemBackend 指向宿主项目根目录，
    agent 改的文件不会落进这个新沙箱，后面的 pytest 也就验证不到真实产物。
    """
    workdir = (getattr(sandbox, "workdir", None) or "/home/agent").rstrip("/")
    return create_deep_agent(
        model=build_model(),
        system_prompt=DEVMATE_SYSTEM_PROMPT + (
            f"\n\n【Eval 沙箱】项目位于 `{workdir}/`。"
            f"所有读写和命令都必须以 `{workdir}/` 开头。"
        ),
        backend=sandbox,
        skills=[f"{workdir}/skills"],
        memory=[f"{workdir}/AGENTS.md"],
    )


def _sandbox_path(path: str, workdir: str) -> str:
    """把代码题里的 /home/agent 路径映射到当前沙箱的工作目录。"""
    if path.startswith("/home/agent/"):
        return workdir + path[len("/home/agent"):]
    if path.startswith("/"):
        return path
    return f"{workdir}/{path}"


async def score_by_execution(agent, case: dict) -> dict:
    """让 agent 在沙箱里实现，写入隐藏测试，跑 pytest，按通过情况打分。"""
    sandbox = await create_one_sandbox()
    try:
        await seed_project(sandbox)
        workdir = (getattr(sandbox, "workdir", None) or "/home/agent").rstrip("/")
        # ① 代码题必须用绑定到该沙箱的 agent；传进来的 agent 是开放题用的宿主 agent
        sandbox_agent = build_sandbox_agent(sandbox)
        await sandbox_agent.ainvoke(
            {"messages": [{"role": "user", "content": case["issue"]}]},
            config={"configurable": {"thread_id": f"eval-{case['id']}"}},
        )
        # ② 写入隐藏测试（覆盖 agent 可能写的同名测试）
        sandbox.upload_files([(
            _sandbox_path(case["test_file"], workdir),
            case["test_code"].encode("utf-8"),
        )])
        # ③ 跑 pytest 看通过
        r = sandbox.execute(f"cd {workdir} && python -m pytest -q 2>&1 | tail -5")
        passed = ("passed" in r.output
                  and "failed" not in r.output and "error" not in r.output.lower())
        # ④ 静态检查：取回代码验规范（货币没用 float、函数有类型注解）
        target = case.get("target_file", "")
        code = b""
        if target:
            dl = sandbox.download_files([f"{workdir}/{target}"])
            code = dl[0].content if dl and dl[0].content else b""
        static = _static_checks(code)
        return {
            "id": case["id"], "category": "exec",
            "score": 1.0 if passed else 0.0,
            "static": static,
            "detail": r.output[-200:],
        }
    finally:
        await destroy_sandbox(sandbox)


def _static_checks(code: bytes) -> dict:
    """AST 静态检查：量化 AGENTS.md 铁律有没有被遵守。

    简化版：出现 float( 调用就算违规（真实项目要更精细判断是否用于金额，
    比如只在金额相关变量/函数里查；这里粗判，作为示意）。
    """
    out = {"no_float_money": True, "has_type_hints": True}
    try:
        tree = ast.parse(code.decode("utf-8", errors="replace"))
    except SyntaxError:
        return {"no_float_money": False, "has_type_hints": False, "parse_error": True}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "float":
            out["no_float_money"] = False
        if isinstance(node, ast.FunctionDef):
            if node.returns is None or any(a.annotation is None for a in node.args.args):
                out["has_type_hints"] = False
    return out
