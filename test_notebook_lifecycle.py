import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from notebook_lifecycle import probe


FAKE = r'''
import json
import sys

def receive():
    line = sys.stdin.buffer.readline()
    size = int(line.split(b":", 1)[1])
    assert sys.stdin.buffer.readline() == b"\r\n"
    return json.loads(sys.stdin.buffer.read(size))

def send(**event):
    raw = json.dumps(dict(jsonrpc="2.0", **event)).encode()
    sys.stdout.buffer.write(f"Content-Length: {len(raw)}\r\n\r\n".encode() + raw)
    sys.stdout.buffer.flush()

def diagnostic(uri, values):
    send(method="textDocument/publishDiagnostics", params={"uri": uri, "diagnostics": values})

request = receive()
assert request["method"] == "initialize"
send(id=request["id"], result={"capabilities": {}})
assert receive()["method"] == "initialized"
opened = receive()
assert opened["method"] == "notebookDocument/didOpen"
cell = opened["params"]["cellTextDocuments"][0]
assert cell["text"] == "import os\n"
assert cell["languageId"] == "python"
uri = cell["uri"]
mode = sys.argv[1]
if mode == "early-exit":
    sys.exit(0)
diagnostic(uri, [{"code": "F401"}])
closed = receive()
assert closed["method"] == "notebookDocument/didClose"
assert closed["params"]["cellTextDocuments"] == [{"uri": uri}]
if mode == "good":
    diagnostic(uri, [])
elif mode == "mismatch":
    diagnostic("file:///another.py", [])
elif mode == "still-dirty":
    diagnostic(uri, [{"code": "F401"}])
request = receive()
assert request["method"] == "shutdown"
send(id=request["id"], result=None)
assert receive()["method"] == "exit"
'''


class ProbeTest(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.server = Path(t.name) / "server.py"
        self.server.write_text(FAKE, encoding="utf-8")

    def run_case(self, mode):
        return probe([sys.executable, str(self.server), mode], 0.3)

    def test_clear(self):
        self.assertEqual(self.run_case("good"), {
            "diagnostic_codes_on_open": ["F401"], "empty_diagnostics_after_close": True,
        })

    def test_absent_clear(self):
        self.assertFalse(self.run_case("stale")["empty_diagnostics_after_close"])

    def test_wrong_cell_clear(self):
        self.assertFalse(self.run_case("mismatch")["empty_diagnostics_after_close"])

    def test_same_cell_still_has_diagnostics(self):
        self.assertFalse(self.run_case("still-dirty")["empty_diagnostics_after_close"])

    def test_early_exit_is_inconclusive(self):
        with self.assertRaisesRegex(RuntimeError, "closed its stream"):
            self.run_case("early-exit")


if __name__ == "__main__":
    unittest.main()
