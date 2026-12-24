"""Check a push-diagnostics LSP server against a notebook open/close lifecycle."""
import argparse
import json
from pathlib import Path
from queue import Empty, Queue
from subprocess import PIPE, DEVNULL, Popen, TimeoutExpired
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic


def read_frames(pipe, ready):
    try:
        while line := pipe.readline():
            fields = {}
            while line.strip():
                key, _, value = line.partition(b":")
                fields[key.lower()] = value.strip()
                line = pipe.readline()
                if not line:
                    raise ValueError("incomplete LSP header")
            size = int(fields[b"content-length"])
            if not 0 < size <= 4 * 1024 * 1024:
                raise ValueError("unexpected LSP frame size")
            payload = pipe.read(size)
            if len(payload) != size:
                raise ValueError("incomplete LSP frame")
            ready.put(json.loads(payload))
    except (ValueError, KeyError, OSError) as exc:
        ready.put(exc)
    finally:
        ready.put(None)


class Session:
    def __init__(self, process):
        self.process = process
        self.ready = Queue()
        Thread(target=read_frames, args=(process.stdout, self.ready), daemon=True).start()

    def send(self, **payload):
        packet = json.dumps({"jsonrpc": "2.0", **payload}).encode()
        self.process.stdin.write(f"Content-Length: {len(packet)}\r\n\r\n".encode() + packet)
        self.process.stdin.flush()

    def until(self, predicate, seconds):
        deadline = monotonic() + seconds
        while monotonic() < deadline:
            try:
                event = self.ready.get(timeout=max(0, deadline - monotonic()))
            except Empty:
                return None
            if event is None:
                raise RuntimeError("server closed its stream before the expected result")
            if isinstance(event, Exception):
                raise RuntimeError(str(event))
            if "id" in event and "method" in event:
                params = event.get("params", {})
                result = [None] * len(params.get("items", [])) if event["method"] == "workspace/configuration" else None
                self.send(id=event["id"], result=result)
            if predicate(event):
                return event
        return None


def probe(command, close_timeout):
    with TemporaryDirectory(prefix="notebook-diagnostic-") as directory:
        root = Path(directory)
        path = root / "sample.ipynb"
        content = "import os\n"
        path.write_text(json.dumps({
            "cells": [{"cell_type": "code", "id": "one", "metadata": {}, "execution_count": None,
                       "outputs": [], "source": [content]}],
            "metadata": {"language_info": {"name": "python"}},
            "nbformat": 4, "nbformat_minor": 5,
        }), encoding="utf-8")
        book = path.as_uri()
        cell = book.replace("file:", "vscode-notebook-cell:", 1) + "#W0sZmlsZQ=="
        with Popen(command, cwd=root, stdin=PIPE, stdout=PIPE, stderr=DEVNULL) as process:
            s = Session(process)
            try:
                s.send(id=1, method="initialize", params={
                    "processId": None, "rootUri": root.as_uri(),
                    "workspaceFolders": [{"uri": root.as_uri(), "name": "probe"}],
                    "clientInfo": {"name": "Notebook diagnostic lifecycle probe"},
                    "capabilities": {
                        "notebookDocument": {"synchronization": {"dynamicRegistration": False}},
                        "textDocument": {"diagnostic": {"dynamicRegistration": False},
                                         "publishDiagnostics": {"versionSupport": True}},
                    },
                })
                initialized = s.until(lambda m: m.get("id") == 1 and "method" not in m, 5)
                if not initialized or "error" in initialized:
                    raise RuntimeError("initialize failed")
                s.send(method="initialized", params={})
                s.send(method="notebookDocument/didOpen", params={
                    "notebookDocument": {"uri": book, "notebookType": "jupyter-notebook", "version": 1,
                                         "metadata": {"language_info": {"name": "python"}},
                                         "cells": [{"kind": 2, "document": cell}]},
                    "cellTextDocuments": [{"uri": cell, "languageId": "python",
                                           "version": 1, "text": content}],
                })

                def update(message):
                    if message.get("method") == "textDocument/publishDiagnostics":
                        params = message.get("params", {})
                        if params.get("uri") == cell and isinstance(params.get("diagnostics"), list):
                            return params["diagnostics"]
                    return None

                opened = s.until(lambda m: bool(update(m)), 5)
                if not opened:
                    raise RuntimeError("no pushed diagnostic on open; cannot assess close")
                codes = [str(item.get("code", "")) for item in update(opened)]
                s.send(method="notebookDocument/didClose", params={
                    "notebookDocument": {"uri": book},
                    "cellTextDocuments": [{"uri": cell}],
                })
                cleared = s.until(lambda m: update(m) == [], close_timeout) is not None
                s.send(id=2, method="shutdown")
                s.until(lambda m: m.get("id") == 2 and "method" not in m, 3)
                s.send(method="exit")
                process.wait(timeout=3)
                if process.returncode != 0:
                    raise RuntimeError(f"server exited with {process.returncode}")
                return {"diagnostic_codes_on_open": codes, "empty_diagnostics_after_close": cleared}
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("server", type=Path, help="path to a trusted local language server executable")
    p.add_argument("--server-arg", action="append", help="server argument (repeat; default: server)")
    p.add_argument("--close-timeout", type=float, default=2.0)
    args = p.parse_args()
    if not 0.1 <= args.close_timeout <= 10:
        p.error("--close-timeout must be between 0.1 and 10 seconds")
    try:
        result = probe([str(args.server.resolve(strict=True)), *(args.server_arg or ["server"])], args.close_timeout)
    except (OSError, RuntimeError, TimeoutExpired) as exc:
        p.exit(2, f"{exc}\n")
    print(json.dumps(result, indent=2))
    return 0 if result["empty_diagnostics_after_close"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
