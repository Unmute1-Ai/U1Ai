"""Loopback-only U1 desktop control-plane dashboard.

The server exposes durable task/notification metadata and per-chat model
selection. It does not run model inference or desktop actions in this milestone.
"""
from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from .desktop_control import DesktopControlStore

DEFAULT_DB = Path(os.environ.get("U1_DESKTOP_DB", "~/.u1/desktop/control.sqlite3")).expanduser()
STORE: DesktopControlStore | None = None

def get_store() -> DesktopControlStore:
    global STORE
    if STORE is None:
        STORE = DesktopControlStore(DEFAULT_DB)
    return STORE

HOST = "127.0.0.1"
PORT = int(os.environ.get("U1_DESKTOP_PORT", "8765"))
CONVERSATION_ID = "desktop-default"

HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark"><title>U1 | Desktop Orchestrator</title>
<style>
:root{color-scheme:dark;--bg:#080d18;--panel:#101a2b;--panel2:#14223a;--line:#203550;--cyan:#42d9ef;--blue:#477cff;--text:#edf5ff;--muted:#9aacc5;--gold:#e7bd69;--red:#ff737d}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 20% -20%,#173052 0,transparent 42%),var(--bg);color:var(--text);font:14px/1.5 Inter,Segoe UI,system-ui,sans-serif}
button,input,select{font:inherit}button{cursor:pointer;border:1px solid var(--line);background:#172942;color:var(--text);padding:9px 13px;border-radius:9px}button:hover{border-color:var(--cyan)}button:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid var(--cyan);outline-offset:2px}
.shell{max-width:1440px;margin:auto;padding:24px}.top{display:flex;justify-content:space-between;align-items:center;gap:20px;margin-bottom:22px}.brand{display:flex;align-items:center;gap:12px}.mark{width:42px;height:42px;border:1px solid #277c9b;border-radius:13px;display:grid;place-items:center;color:var(--cyan);font-weight:800;font-size:20px;background:#10263b}.eyebrow{color:var(--cyan);font-size:10px;letter-spacing:.18em;font-weight:800;margin:0 0 5px}.top h1{font-size:22px;margin:0}.sub{color:var(--muted);margin:2px 0 0}.online{border:1px solid #30536c;color:#a8e8f2;padding:7px 11px;border-radius:99px;font-size:12px}
.layout{display:grid;grid-template-columns:210px minmax(0,1fr);gap:18px}.nav,.panel{background:linear-gradient(145deg,#111d30,#0d1727);border:1px solid var(--line);border-radius:15px}.nav{padding:12px;height:max-content}.nav button{display:block;width:100%;text-align:left;background:transparent;border:0;color:var(--muted);margin:3px 0}.nav button.active{background:#18304a;color:var(--cyan)}.nav small{display:block;color:#7186a2;margin:22px 8px 5px;font-size:10px;letter-spacing:.14em}
.content{min-width:0}.hero{padding:22px;background:linear-gradient(115deg,#142b46,#101b2d 65%,#14243d);border:1px solid #254462;border-radius:15px;margin-bottom:16px}.hero h2{margin:0 0 5px;font-size:20px}.hero p{margin:0;color:var(--muted)}.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}.panel{padding:17px;min-width:0}.panel h3{margin:0 0 12px;font-size:15px}.panelhead{display:flex;align-items:center;justify-content:space-between;gap:10px}.count{font-size:11px;color:var(--cyan);background:#123044;border-radius:99px;padding:3px 8px}
.item{border-top:1px solid var(--line);padding:11px 0}.item:first-of-type{border-top:0}.item strong{display:block}.meta{font-size:11px;color:var(--muted)}.empty{color:var(--muted);padding:22px 4px;text-align:center}.pill{display:inline-block;border-radius:99px;padding:2px 8px;font-size:10px;background:#1c3552;color:#a9dfff}.pill.warning{background:#49391d;color:#f1d18c}.pill.error{background:#49252c;color:#ff9aa1}.pill.success{background:#173d42;color:#8de5dc}
.formrow{display:flex;gap:8px;margin-top:10px}.formrow input,.formrow select{min-width:0;flex:1;background:#091322;border:1px solid var(--line);border-radius:8px;padding:10px;color:var(--text)}.primary{background:linear-gradient(110deg,#116d91,#315ac3);border-color:#287ba4}.wide{width:100%;margin-top:10px}.device{min-height:135px;display:grid;place-items:center;text-align:center;color:var(--muted);border:1px dashed #35506d;border-radius:11px;padding:15px}.device b{display:block;color:var(--gold);margin-bottom:4px}.small{font-size:11px;color:var(--muted)}.foot{color:#70849f;font-size:11px;margin:18px 2px}
@media(max-width:820px){.layout{grid-template-columns:1fr}.nav{display:flex;gap:5px;overflow:auto}.nav button{white-space:nowrap;width:auto}.nav small{display:none}.grid{grid-template-columns:1fr}.shell{padding:14px}.top{align-items:flex-start}.online{white-space:nowrap}}
</style></head>
<body><main class="shell">
<header class="top"><div class="brand"><div class="mark">U1</div><div><p class="eyebrow">UNMUTE1AI · UNIVERSAL CONTROL PLANE</p><h1>Desktop Orchestrator</h1><p class="sub">One control surface. Models stay replaceable. Authority stays human.</p></div></div><div class="online" id="connection">● Local service starting</div></header>
<div class="layout"><nav class="nav" aria-label="Workspace sections"><button class="active" data-tab="overview">◈ Overview</button><button data-tab="tasks">▤ Tasks</button><button data-tab="notifications">◉ Notifications</button><button data-tab="models">◇ Models</button><button data-tab="skills">⌘ Skills</button><button data-tab="devices">▣ Devices</button><small>GOVERNANCE</small><button data-tab="authority">⬡ Authority & receipts</button></nav>
<section class="content"><div class="hero"><p class="eyebrow">SHARED AI WORKSPACE</p><h2>Run work across models without handing models the keys.</h2><p>Task state and notifications are local and persistent. Every consequential action remains behind host authorization and human approval.</p></div>
<div class="grid">
<section class="panel"><div class="panelhead"><h3>Task queue</h3><span class="count" id="taskCount">0 tasks</span></div><div id="tasks"><div class="empty">No tasks yet.</div></div><div class="formrow"><input id="taskTitle" maxlength="240" placeholder="Describe a task…" aria-label="New task title"><button class="primary" id="addTask">Queue task</button></div></section>
<section class="panel"><div class="panelhead"><h3>Needs attention</h3><span class="count" id="noticeCount">0 unread</span></div><div id="notices"><div class="empty">Nothing needs attention.</div></div></section>
<section class="panel"><h3>Model for this chat</h3><p class="small">Selection is saved per conversation. A model is usable only after its provider endpoint is configured.</p><div class="formrow"><select id="modelSelect" aria-label="Choose model"><option value="astra">Astra · not connected</option></select><button id="saveModel">Save</button></div><p class="small" id="modelStatus">Checking model configuration…</p></section>
<section class="panel"><h3>Connected desktop</h3><div class="device"><div><b id="deviceState">No device paired</b><span>Live screen observation and remote takeover are not enabled in this build.</span></div></div></section>
<section class="panel"><h3>Reusable skills</h3><div class="device"><div><b>Skill runner not connected</b><span>Repeatable skills will use versioned contracts and the same authority gate as interactive tasks.</span></div></div></section>
<section class="panel"><h3>Authority & evidence</h3><div class="item"><strong>Interpretation ≠ authorization</strong><span class="meta">Provider output cannot approve its own tool calls.</span></div><div class="item"><strong>Human approval</strong><span class="meta">Consequential desktop actions require an explicit, scoped approval.</span></div><div class="item"><strong>Glass Box</strong><span class="meta">Signed receipt persistence is not yet connected to this dashboard.</span></div></section>
</div><p class="foot">U1 Desktop Orchestrator · Loopback only · No telemetry · Tasks are queued as records and are not executed by this milestone.</p>
</section></div></main>
<script>
const $=id=>document.getElementById(id);
async function api(path,method='GET',body){const r=await fetch(path,{method,headers:body?{'Content-Type':'application/json'}:{},body:body?JSON.stringify(body):undefined});const d=await r.json();if(!r.ok)throw new Error(d.detail||'Request failed');return d}
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
async function refresh(){try{const s=await api('/api/status');$('connection').textContent='● Local · '+s.runtime;$('modelStatus').textContent=s.model_configured?'Provider endpoint configured. Runtime execution is a separate integration gate.':'Astra is selected as the requested model label; configure a verified provider endpoint and model ID before inference.';const t=await api('/api/tasks');$('taskCount').textContent=t.length+' tasks';$('tasks').innerHTML=t.length?t.map(x=>'<div class="item"><strong>'+esc(x.title)+'</strong><span class="meta">'+esc(x.model_id)+' · '+esc(x.status)+' · '+new Date(x.updated_at).toLocaleString()+'</span></div>').join(''):'<div class="empty">No tasks yet.</div>';const n=await api('/api/notifications');const unread=n.filter(x=>!x.read_at);$('noticeCount').textContent=unread.length+' unread';$('notices').innerHTML=n.length?n.map(x=>'<div class="item"><strong>'+esc(x.title)+' <span class="pill '+esc(x.severity)+'">'+esc(x.severity)+'</span></strong><span class="meta">'+esc(x.message)+'</span>'+(x.read_at?'':' <button data-read="'+esc(x.notification_id)+'">Mark read</button>')+'</div>').join(''):'<div class="empty">Nothing needs attention.</div>';const m=await api('/api/models');$('modelSelect').innerHTML=m.map(x=>'<option value="'+esc(x.id)+'">'+esc(x.label)+(x.configured?'':' · not connected')+'</option>').join('');$('modelSelect').value=s.selected_model||m[0]?.id||'astra'}catch(e){$('connection').textContent='● '+e.message}}
$('addTask').onclick=async()=>{const title=$('taskTitle').value.trim();if(!title)return;try{await api('/api/tasks','POST',{title,model_id:$('modelSelect').value||'astra'});$('taskTitle').value='';refresh()}catch(e){alert(e.message)}};
$('saveModel').onclick=async()=>{try{await api('/api/chat/model','POST',{conversation_id:'desktop-default',model_id:$('modelSelect').value});refresh()}catch(e){alert(e.message)}};
$('notices').addEventListener('click',async e=>{const b=e.target.closest('[data-read]');if(b){await api('/api/notifications/read','POST',{notification_id:b.dataset.read});refresh()}});
document.querySelectorAll('[data-tab]').forEach(b=>b.addEventListener('click',()=>{document.querySelectorAll('[data-tab]').forEach(x=>x.classList.toggle('active',x===b));if(b.dataset.tab!=='overview')alert('This section is represented in the current control-plane build; its live integration is still being implemented.')}));refresh();setInterval(refresh,5000);
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "U1Desktop/0.1"

    def log_message(self, fmt: str, *args: object) -> None:
        # No request bodies, query strings, or user content are written to logs.
        return

    def _json(self, status: int, payload: object) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length < 2 or length > 16_384:
            raise ValueError("Request body must be between 2 and 16384 bytes.")
        data = json.loads(self.rfile.read(length))
        if not isinstance(data, dict):
            raise ValueError("Request body must be a JSON object.")
        return data

    def do_GET(self) -> None:
        host = self.headers.get("Host", "").split(":")[0]
        if host not in {"127.0.0.1", "localhost"}:
            self._json(403, {"detail": "Loopback host required."})
            return
        path = urlparse(self.path).path
        if path == "/":
            body = HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        elif path == "/api/status":
            configured = bool(os.environ.get("U1_BASE_URL") and os.environ.get("U1_MODEL"))
            self._json(200, {
                "runtime": "control-plane only",
                "model_configured": configured,
                "selected_model": get_store().get_chat_model(CONVERSATION_ID) or "astra",
                "device_connected": False,
                "desktop_observation": False,
                "human_takeover": False,
            })
        elif path == "/api/tasks":
            self._json(200, get_store().list_tasks())
        elif path == "/api/notifications":
            self._json(200, get_store().list_notifications())
        elif path == "/api/models":
            model_id = os.environ.get("U1_MODEL", "astra")
            configured = bool(os.environ.get("U1_BASE_URL") and os.environ.get("U1_MODEL"))
            self._json(200, [{"id": model_id, "label": "Astra" if model_id == "astra" else model_id, "configured": configured}])
        elif path == "/api/skills":
            self._json(200, {"skills": [], "status": "not_connected"})
        else:
            self._json(404, {"detail": "Not found."})

    def do_POST(self) -> None:
        host = self.headers.get("Host", "").split(":")[0]
        if host not in {"127.0.0.1", "localhost"}:
            self._json(403, {"detail": "Loopback host required."})
            return
        if self.headers.get("Origin") != f"http://{HOST}:{PORT}":
            self._json(403, {"detail": "Same-origin request required."})
            return
        try:
            body = self._body()
            path = urlparse(self.path).path
            if path == "/api/tasks":
                task = get_store().create_task(
                    str(body.get("title", "")),
                    str(body.get("description", "")),
                    str(body.get("model_id", "astra")),
                )
                self._json(201, task)
            elif path == "/api/chat/model":
                get_store().set_chat_model(str(body.get("conversation_id", "")), str(body.get("model_id", "")))
                self._json(200, {"saved": True})
            elif path == "/api/notifications/read":
                get_store().mark_notification_read(str(body.get("notification_id", "")))
                self._json(200, {"read": True})
            else:
                self._json(404, {"detail": "Not found."})
        except KeyError as exc:
            self._json(404, {"detail": str(exc)})
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._json(400, {"detail": str(exc)})


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"U1 Desktop Orchestrator listening at http://{HOST}:{PORT}")
    print("Loopback only. Task records are not executed in this milestone.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
