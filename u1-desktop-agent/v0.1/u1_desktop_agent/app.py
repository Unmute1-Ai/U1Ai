from __future__ import annotations

from pathlib import Path
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .policy import Policy
from .receipts import ReceiptLog
from .executor import execute, ExecutionUnavailable, desktop_adapter_status

BASE = Path(__file__).parent
app = FastAPI(title="U1 Desktop Agent", version="0.1.0", docs_url=None, redoc_url=None)
policy = Policy()
receipts = ReceiptLog()
EXPECTED_ORIGIN = "http://127.0.0.1:8765"

class ActionRequest(BaseModel):
    kind: str
    url: str | None = None
    text: str | None = Field(default=None, max_length=2000)
    key: str | None = None

class ApprovalRequest(BaseModel):
    token: str

@app.middleware("http")
async def local_only(request: Request, call_next):
    host = request.headers.get("host", "").split(":")[0]
    if host not in {"127.0.0.1", "localhost"}:
        from fastapi.responses import JSONResponse
        return JSONResponse({"detail": "Loopback access only"}, status_code=403)
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.headers.get("origin") != EXPECTED_ORIGIN:
        from fastapi.responses import JSONResponse
        return JSONResponse({"detail": "Same-origin request required."}, status_code=403)
    return await call_next(request)

@app.get("/")
def index():
    return FileResponse(BASE / "static" / "index.html")

@app.get("/style.css")
def style():
    return FileResponse(BASE / "static" / "style.css", media_type="text/css")

@app.get("/app.js")
def script():
    return FileResponse(BASE / "static" / "app.js", media_type="text/javascript")

@app.get("/api/status")
def status():
    return {"paused": policy.paused, "execution_scope": ["open_url", "type_text", "press_key"], "approval_required": True, "model_connected": False, "desktop": desktop_adapter_status()}

@app.post("/api/pause")
def pause():
    policy.paused = True
    policy.pending.clear()
    receipts.append({"kind": "system_pause"}, "paused", "Operator activated emergency pause; pending approvals invalidated.")
    return {"paused": True}

@app.post("/api/resume")
def resume():
    policy.paused = False
    receipts.append({"kind": "system_resume"}, "resumed", "Operator explicitly resumed local action runner.")
    return {"paused": False}

@app.post("/api/propose")
def propose(request: ActionRequest):
    try:
        pending = policy.propose(request.model_dump(exclude_none=True))
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    safe = dict(pending.action)
    if safe.get("kind") == "type_text":
        safe = {"kind": "type_text", "character_count": len(safe["text"]), "preview": safe["text"][:80]}
    return {"approval_token": pending.token, "expires_in_seconds": 60, "action": safe, "requires_human_approval": True}

@app.post("/api/approve")
def approve(request: ApprovalRequest):
    try:
        action = policy.consume(request.token)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    try:
        detail = execute(action)
        receipt = receipts.append(action, "executed", detail)
        return {"status": "executed", "detail": detail, "receipt_hash": receipt["hash"]}
    except Exception as exc:
        receipt = receipts.append(action, "failed", str(exc))
        raise HTTPException(status_code=503, detail=f"Action failed; receipt {receipt['hash'][:12]} recorded. {exc}")
