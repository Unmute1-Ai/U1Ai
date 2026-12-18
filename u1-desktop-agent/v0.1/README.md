# U1 Desktop Agent v0.1

**Local-first, accessibility-aware desktop action runner with explicit per-action authority.**

This is the first runnable foundation for GraceOS1 / U1bella computer use. It is deliberately not a general-purpose autonomous agent yet.

## What works in this slice
- Local web control panel served at `http://127.0.0.1:8765`.
- Open an HTTP(S) URL in the operating system's default browser.
- Type text into the currently focused field and use a restricted non-submitting navigation-key allowlist.
- Every action is previewed and requires a separate human approval.
- One-time approval tokens; no batch execution or background autonomy.
- Hash-chained local receipts. Typed content is not stored; only its SHA-256 and character count are recorded.
- Emergency pause switch blocks new actions.
- PyAutoGUI's corner-triggered emergency fail-safe remains enabled.
- No shell execution, arbitrary file access, clicking, form submission, payments, account changes, messaging, or emergency-service actions.

## Important limitations
- This v0.1 slice does **not** interpret arbitrary natural-language tasks or call an LLM.
- Desktop input uses PyAutoGUI. Windows, macOS, and Linux X11 are supported by PyAutoGUI; Linux Wayland support is not guaranteed.
- Opening a URL uses the operating system's default browser.
- Typing goes to the currently focused window. The operator must select and verify the target before approving.
- PyAutoGUI text entry is keyboard simulation, not semantic UI Automation. Non-ASCII text entry may vary by platform and keyboard layout.
- The web UI is a local control surface, not an installed desktop shell.
- No claim of production readiness, independent security certification, or full accessibility conformance is made.

## Run on Windows 10/11
Install Python 3.11+ from python.org and enable **Add Python to PATH**.

Open PowerShell in the repository:
```powershell
cd u1-desktop-agent/v0.1
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[desktop,dev]"
pytest -q
python -m u1_desktop_agent
```

If PowerShell blocks activation, use the environment's interpreter directly:
```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[desktop,dev]"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m u1_desktop_agent
```

Open http://127.0.0.1:8765.

## Run on Linux / macOS
```bash
cd u1-desktop-agent/v0.1
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[desktop,dev]'
pytest -q
python -m u1_desktop_agent
```

## Verify
```bash
pytest -q
```

## Security model
1. Interpretation is not authorization.
2. Each action is independently previewed and approved.
3. Approval is single-use and expires after 60 seconds.
4. The executor accepts only the typed action schemas in `policy.py`.
5. No model output can directly invoke an executor.
6. Receipts are append-only JSONL records chained with SHA-256. This detects edits within the local chain but is not a digital signature, remote attestation, or tamper-proof storage.
7. The service binds only to loopback and rejects state-changing requests without the expected same-origin header.
8. PyAutoGUI's emergency fail-safe remains enabled; moving the pointer to a screen corner interrupts PyAutoGUI actions.

## Architecture
- `app.py`: local API and static UI.
- `policy.py`: action allowlist and approval lifecycle.
- `executor.py`: constrained OS effects and platform adapter status.
- `receipts.py`: local hash-chain evidence.
- `static/`: keyboard-operable, high-contrast responsive interface.

## Next engineering gates
- Add native Windows UI Automation and semantic element targeting.
- Add Linux Wayland portal and macOS Accessibility API adapters.
- Add a browser automation adapter with per-origin and per-action permissions.
- Integrate GraceOS1 intent interpretation as proposal-only input.
- Connect U1Si-Q as an external pre-effect authority gate; do not duplicate or bypass its policy.
- Connect Agent Watchtower for runtime monitoring and Glass Box for independently verifiable receipts.
- Run threat-model tests, accessibility testing with disabled users, and a controlled-group test before making broader release claims.
