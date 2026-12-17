"""HITL（人在回路）最小示例：危险工具执行前暂停，等待人工批准后 resume。

运行：uv run python -m examples.hitl_demo
"""
import asyncio

from deepagents import create_deep_agent
from langchain.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from agent.main import build_model


@tool
async def delete_database(db_name: str) -> str:
    """删除指定的数据库（危险操作，不可逆）。"""
    return f"数据库 {db_name} 已删除。"


async def main():
    checkpointer = InMemorySaver()
    agent = create_deep_agent(
        model=build_model(),
        system_prompt="你是运维助手，按用户要求操作。",
        tools=[delete_database],
        checkpointer=checkpointer,
        interrupt_on={"delete_database": True},
    )
    config = {"configurable": {"thread_id": "hitl-demo-1"}}

    result = await agent.ainvoke(
        {"messages": [{"role": "user", "content": "请删除名为 prod 的数据库。"}]},
        config=config,
    )
    if "__interrupt__" not in result:
        print("没有触发中断：确认 interrupt_on 和模型是否真的调用了 delete_database")
        return

    print("已暂停，等待人工审批：")
    for item in result["__interrupt__"]:
        print("  待批准动作：", getattr(item, "value", item))

    result2 = await agent.ainvoke(
        Command(resume={"decisions": [{"type": "approve"}]}),
        config=config,
    )
    print("批准后执行结果：", result2["messages"][-1].content[:200])


if __name__ == "__main__":
    asyncio.run(main())
