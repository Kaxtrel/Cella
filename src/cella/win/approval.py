"""Ask the local Windows user before sending terminal input."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from collections.abc import Callable
from subprocess import CREATE_NO_WINDOW

_APPROVAL_MS = 30_000


def confirm(window: str, reason: str, op: str, payload: str, check: Callable[[], None]) -> bool:
    """Approve this input once. Closing the window or timing out declines it."""
    # MCP runs synchronous tools on worker threads. Tk needs its own main thread.
    request = json.dumps([window, reason, op, payload]).encode()
    deadline = time.monotonic() + _APPROVAL_MS / 1000 + 5
    with subprocess.Popen(
        [sys.executable, "-B", "-m", "cella.win.approval"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        creationflags=CREATE_NO_WINDOW,
    ) as child:
        try:
            while time.monotonic() < deadline:
                check()
                try:
                    child.communicate(input=request, timeout=0.1)
                except subprocess.TimeoutExpired:
                    request = None
                    continue
                check()
                if child.returncode not in (0, 1):
                    raise RuntimeError("The confirmation window could not complete.")
                return child.returncode == 0
            return False
        finally:
            if child.poll() is None:
                child.kill()


def _dialog(window: str, reason: str, op: str, payload: str) -> bool:
    import tkinter as tk
    from tkinter import ttk

    root = tk.Tk()
    try:
        root.title("Cella · Confirm terminal input")
        root.attributes("-topmost", True)
        root.minsize(520, 280)
        root.geometry("660x340")
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)

        label = f"{reason}\nETX window: {ascii(window)}\nOperation: {op}"
        ttk.Label(root, text=label, wraplength=480, justify="left").grid(
            row=0, column=0, padx=16, pady=(16, 8), sticky="ew"
        )
        preview = tk.Text(root, wrap="char", height=7)
        preview.insert("1.0", ascii(payload))
        preview.configure(state="disabled", takefocus=False)
        preview.grid(row=1, column=0, padx=(16, 0), sticky="nsew")
        scrollbar = ttk.Scrollbar(root, orient="vertical", command=preview.yview)
        scrollbar.grid(row=1, column=1, padx=(0, 16), sticky="ns")
        preview.configure(yscrollcommand=scrollbar.set)

        approved = False

        def approve() -> None:
            nonlocal approved
            approved = True
            root.quit()

        buttons = ttk.Frame(root)
        buttons.grid(row=2, column=0, columnspan=2, padx=16, pady=16, sticky="e")
        deny = ttk.Button(buttons, text="Deny", command=root.quit)
        deny.pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Allow once", command=approve).pack(side="left")
        deny.focus_set()
        root.protocol("WM_DELETE_WINDOW", root.quit)
        root.after(_APPROVAL_MS, root.quit)
        root.mainloop()
        return approved
    finally:
        root.destroy()


if __name__ == "__main__":
    try:
        approved = _dialog(*json.load(sys.stdin))
    except Exception:
        sys.exit(2)
    sys.exit(0 if approved else 1)
