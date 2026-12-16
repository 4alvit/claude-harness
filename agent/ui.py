"""Small cross-platform pairing window for the Harness Device Agent.

Tkinter is optional; when it is unavailable the CLI commands are printed
instead. The window never displays the device token.
"""
from __future__ import annotations

import io
from pathlib import Path
import queue
import subprocess
import sys
import threading
import webbrowser

from . import client

ROOT = Path(__file__).resolve().parents[1]


def main():
    try:
        import tkinter as tk
        from tkinter import messagebox, ttk
    except Exception:
        print(
            "Tk is not available on this Python. Use the CLI instead:\n"
            "  bin/harness-agent register --hub <URL>\n"
            "  bin/harness-agent run\n",
            file=sys.stderr,
        )
        return 2

    root = tk.Tk()
    root.title("Harness Device Agent")
    root.geometry("520x330")
    root.resizable(False, False)
    state = {"verification_url": None, "agent": None, "pairing": False}
    events = queue.Queue()
    try:
        config = client.load_config(client.default_config_path())
    except ValueError:
        config = None

    frame = ttk.Frame(root, padding=16)
    frame.pack(fill="both", expand=True)

    ttk.Label(frame, text="Harness Device Agent", font=("Helvetica", 16, "bold")).pack(anchor="w")
    status_var = tk.StringVar(
        value=("Paired as " + config["device_id"]) if config else "Not paired"
    )
    ttk.Label(frame, textvariable=status_var).pack(anchor="w", pady=(4, 12))

    hub_var = tk.StringVar(value=config["hub_url"] if config else "http://127.0.0.1:18789")
    name_var = tk.StringVar(value=config["name"] if config else client._default_name())
    code_var = tk.StringVar(value="")
    url_var = tk.StringVar(value="")

    rows = ttk.Frame(frame)
    rows.pack(fill="x")
    ttk.Label(rows, text="Hub URL").grid(row=0, column=0, sticky="w", pady=4)
    ttk.Entry(rows, textvariable=hub_var, width=44).grid(row=0, column=1, sticky="ew", padx=(8, 0), pady=4)
    ttk.Label(rows, text="Device name").grid(row=1, column=0, sticky="w", pady=4)
    ttk.Entry(rows, textvariable=name_var, width=44).grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=4)
    rows.columnconfigure(1, weight=1)

    ttk.Button(frame, text="Pair this device", command=lambda: start_pair()).pack(anchor="w", pady=(10, 4))
    ttk.Label(frame, textvariable=url_var, wraplength=480).pack(anchor="w")
    ttk.Label(frame, textvariable=code_var, font=("Helvetica", 26, "bold")).pack(anchor="w", pady=(2, 8))

    buttons = ttk.Frame(frame)
    buttons.pack(fill="x", pady=(4, 0))
    open_button = ttk.Button(buttons, text="Open page", command=lambda: open_page(), state="disabled")
    open_button.pack(side="left")
    agent_button = ttk.Button(buttons, text="Start agent", command=lambda: toggle_agent())
    agent_button.pack(side="left", padx=(8, 0))
    ttk.Button(buttons, text="Permissions", command=lambda: run_permissions()).pack(side="left", padx=(8, 0))

    log_var = tk.StringVar(value="")
    ttk.Label(frame, textvariable=log_var, wraplength=480, foreground="#555").pack(anchor="w", pady=(10, 0))

    def set_status(text, error=False):
        status_var.set(text)
        if error:
            log_var.set(text)

    def open_page():
        url = state["verification_url"]
        if url:
            webbrowser.open(url, new=2)

    def process_events():
        try:
            while True:
                events.get_nowait()()
        except queue.Empty:
            pass
        root.after(50, process_events)

    def on_prompt(url, code):
        def update():
            state["verification_url"] = url
            url_var.set("Open this page: " + url)
            code_var.set(code)
            open_button.configure(state="normal")
            set_status("Waiting for approval on the hub...")
            webbrowser.open(url, new=2)
        events.put(update)

    def pair_worker():
        code = None
        try:
            code = client.register(
                hub_var.get().strip(),
                name=name_var.get().strip(),
                no_browser=True,
                on_prompt=on_prompt,
                stream=io.StringIO(),
            )
        except Exception as exc:
            def failed():
                state["pairing"] = False
                set_status(str(exc)[:300], error=True)
            events.put(failed)
            return

        def done():
            state["pairing"] = False
            if code != 0:
                set_status("Pairing did not complete. Check the hub URL and try again.", error=True)
                return
            try:
                saved = client.load_config(client.default_config_path())
                set_status("Paired as " + saved["device_id"] + " (" + saved["hub_url"] + ")")
            except ValueError:
                set_status("Paired")
        events.put(done)

    def start_pair():
        if state["pairing"]:
            return
        state["pairing"] = True
        set_status("Contacting hub...")
        threading.Thread(target=pair_worker, daemon=True).start()

    def toggle_agent():
        process = state["agent"]
        if process is not None and process.poll() is None:
            process.terminate()
            state["agent"] = None
            agent_button.configure(text="Start agent")
            set_status("Agent stopped")
            return
        try:
            client.load_config(client.default_config_path())
        except ValueError as exc:
            messagebox.showinfo("Harness Device Agent", str(exc))
            return
        process = subprocess.Popen(
            [sys.executable, str(ROOT / "bin" / "harness-agent"), "run"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True,
        )
        state["agent"] = process
        agent_button.configure(text="Stop agent")
        set_status("Agent running; keep this window open")

    def run_permissions():
        try:
            client.permissions(open_panes=True, stream=io.StringIO())
            set_status("Opened System Settings privacy panes")
        except Exception as exc:
            set_status(str(exc)[:300], error=True)

    def on_close():
        process = state["agent"]
        if process is not None and process.poll() is None:
            process.terminate()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.after(50, process_events)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
