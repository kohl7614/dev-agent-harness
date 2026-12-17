"""tools/test_tools.py —— 跑测试的封装工具

⚠️ 重要：本地开发阶段这里用 subprocess 跑 pytest 只是过渡。
让 DevMate 执行模型生成的测试命令应在沙箱内进行，避免在宿主环境直接运行不受信任的命令。
"""
import asyncio
from langchain.tools import tool


@tool
async def run_pytest(path: str = "tests/") -> str:
    """运行 pytest 跑测试，返回测试结果摘要。path 指定测试目录/文件。
    用于在改完代码后验证是否通过测试。"""
    proc = await asyncio.create_subprocess_exec(
        "pytest", path, "-q",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    out, _ = await proc.communicate()
    return out.decode()[-3000:]
