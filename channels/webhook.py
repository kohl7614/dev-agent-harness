"""channels/webhook.py —— 通用 Webhook 接入（含飞书 challenge 验证）

两个工程要点：
① 回调验证：飞书 Webhook 模式首次会发 {"type":"url_verification","challenge":"..."}，
   必须原样返回 challenge（官方要求 1 秒内）；
② 快速返回 + 幂等：外部平台会重试，需立即 200 并对重复事件去重（用事件 id）。
"""
from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import JSONResponse

from channels.base import InboundMessage
from channels.handler import handle_message
from infra.logging import get_logger
from infra.idempotency import seen_before
from obs.metrics import IDEMPOTENCY_HITS

logger = get_logger()

router = APIRouter(prefix="/webhook", tags=["webhook"])


@router.post("/feishu")
async def feishu_webhook(request: Request, background: BackgroundTasks):
    """飞书 Webhook 回调模式入口（与 2.3 长连接二选一）。"""
    body = await request.json()

    # ① challenge 验证:配置回调地址时飞书会先发这个,原样返回 challenge
    if body.get("type") == "url_verification":
        return JSONResponse({"challenge": body.get("challenge", "")})

    # ② 幂等去重:用 Redis(跨副本共享、带 TTL、重启不丢、原子无竞态)
    header = body.get("header", {})
    event_id = header.get("event_id")
    if event_id and await seen_before(request.app.state.redis, event_id, ttl_seconds=3600):
        IDEMPOTENCY_HITS.inc()
        return JSONResponse({"code": 0})

    # ③ 解析消息事件 → 归一化（仅处理 im.message.receive_v1 文本）
    if header.get("event_type") == "im.message.receive_v1":
        import json as _json
        message = body.get("event", {}).get("message", {})
        text = ""
        try:
            text = _json.loads(message.get("content", "{}")).get("text", "").strip()
        except Exception:
            pass
        chat_id = message.get("chat_id", "")
        open_id = body.get("event", {}).get("sender", {}).get("sender_id", {}).get("open_id", "unknown")

        if text:
            inbound = InboundMessage(
                channel="feishu", user_id=open_id, text=text,
                conversation_id=chat_id, raw=body,
            )
            cp = request.app.state.checkpointer
            st = request.app.state.store

            async def _process():
                from channels.feishu import FeishuChannel
                fs = FeishuChannel()
                reply = await handle_message(inbound, cp, st)
                await fs.send(chat_id, reply)

            # 用 FastAPI BackgroundTasks（响应返回后执行）；需要持久化与重试时改用 /jobs。
            background.add_task(_process)

    # ④ 立即 200（飞书 3 秒约束）——不等 agent 跑完
    return JSONResponse({"code": 0})


@router.post("/generic")
async def generic_webhook(request: Request):
    """通用 Webhook：任意外部系统 POST {"text": "...", "source": "..."} 触发 DevMate。

    ⚠️ 注意：本端点是【同步等待】agent 跑完才返回的——适合"任务较快"或调用方
    能接受长等待的场景（如脚本/CI）。一个跑几分钟的 Issue 会让调用方一直阻塞、
    甚至超时。需要"提交即返回、后台异步跑、结果可查"时改用 /tasks 或 /jobs。
    """
    body = await request.json()
    text = (body.get("text") or "").strip()
    if not text:
        return JSONResponse({"code": 1, "msg": "empty text"})

    inbound = InboundMessage(
        channel="webhook", user_id=body.get("source", "external"),
        text=text, conversation_id=body.get("conversation_id", "default"), raw=body,
    )
    reply = await handle_message(
        inbound, request.app.state.checkpointer, request.app.state.store
    )
    return JSONResponse({"code": 0, "reply": reply})
