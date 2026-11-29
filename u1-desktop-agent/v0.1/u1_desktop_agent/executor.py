from __future__ import annotations

import importlib.util
import platform
import webbrowser

class ExecutionUnavailable(RuntimeError):
    pass

def desktop_adapter_status() -> dict:
    system = platform.system()
    available = importlib.util.find_spec("pyautogui") is not None
    supported = system in {"Windows", "Darwin", "Linux"}
    return {
        "platform": system,
        "input_adapter_installed": available,
        "input_supported": supported and available,
        "note": (
            "PyAutoGUI desktop input is available on Windows, macOS, and X11 Linux. "
            "Wayland support is not guaranteed."
        ),
    }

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
        # Keep PyAutoGUI's corner-triggered emergency stop enabled.
        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0.08
        try:
            if kind == "type_text":
                # Operator must focus and verify the target before approving.
                pyautogui.write(action["text"], interval=0.01)
                return "Text typed into the currently focused window. No content was submitted."
            pyautogui.press(action["key"])
            return f"Pressed {action['key']}."
        except pyautogui.FailSafeException as exc:
            raise ExecutionUnavailable("PyAutoGUI emergency fail-safe triggered; action stopped.") from exc
    raise ExecutionUnavailable("Unsupported action.")
