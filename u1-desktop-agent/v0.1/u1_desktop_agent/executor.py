from __future__ import annotations

import importlib.util
import webbrowser

class ExecutionUnavailable(RuntimeError):
    pass

def execute(action: dict) -> str:
    kind = action["kind"]
    if kind == "open_url":
        opened = webbrowser.open(action["url"], new=2)
        if not opened:
            raise ExecutionUnavailable("The operating system did not confirm that a browser opened.")
        return "Requested URL opened in the default browser. Verify the destination before entering information."
    if kind in {"type_text", "press_key"}:
        if importlib.util.find_spec("pyautogui") is None:
            raise ExecutionUnavailable("Desktop input adapter is not installed. Install with: pip install -e '.[desktop]'")
        import pyautogui
        if kind == "type_text":
            # Operator must focus and verify the target field before approving.
            pyautogui.write(action["text"], interval=0.01)
            return "Text typed into the currently focused window. No content was submitted."
        pyautogui.press(action["key"])
        return f"Pressed {action['key']}."
    raise ExecutionUnavailable("Unsupported action.")
