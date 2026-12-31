"""Notifications and the live-update stream."""
import asyncio

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from ..db import tx
from ..events import hub
from ..security import COOKIE, User, current_user, load_user

router = APIRouter()
HEARTBEAT = 20


@router.get("/notifications")
def notifications(user: User = Depends(current_user)):
    with tx() as conn:
        rows = conn.execute("""SELECT id, kind, params, read_at, created_at FROM notifications
                               WHERE user_id=%s ORDER BY id DESC LIMIT 50""", (user.id,)).fetchall()
        unread = conn.execute("SELECT count(*)::int AS n FROM notifications WHERE user_id=%s AND read_at IS NULL",
                              (user.id,)).fetchone()["n"]
    return {"notifications": rows, "unread": unread}


@router.post("/notifications/read")
def mark_read(user: User = Depends(current_user)):
    with tx() as conn:
        conn.execute("UPDATE notifications SET read_at=now() WHERE user_id=%s AND read_at IS NULL", (user.id,))
    return {"ok": True}


@router.get("/events")
async def events(request: Request, _: User = Depends(current_user)):
    token = request.cookies.get(COOKIE)

    async def stream():
        queue = hub.add()
        try:
            yield ": connected\n\n"
            while True:
                try:
                    yield f"data: {await asyncio.wait_for(queue.get(), HEARTBEAT)}\n\n"
                except asyncio.TimeoutError:
                    # An open stream must not outlive a logout or a disabled account.
                    if not await run_in_threadpool(load_user, token):
                        return
                    yield ": heartbeat\n\n"
        finally:
            hub.remove(queue)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
