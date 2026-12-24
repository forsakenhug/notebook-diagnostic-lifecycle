# Notebook Diagnostic Lifecycle

A small command-line probe for maintainers of language servers that **push** Python notebook diagnostics. It opens a synthetic one-cell notebook, waits for a diagnostic on that cell, closes the notebook, then checks whether the server sends an empty diagnostic list for the same cell.

```sh
python notebook_lifecycle.py /path/to/ruff
python notebook_lifecycle.py /path/to/another-server --server-arg=--stdio
python -m unittest -v
```

Python 3.10+; no dependencies. The default subprocess command is `ruff server` when given Ruff's executable. Repeat `--server-arg=VALUE` to supply a different argument list. The binary should be a trusted local language server.

Exit 0: observed a clear. Exit 1: saw a diagnostic on open but did not observe the clear within the timeout. Exit 2: could not assess the lifecycle. A pull-only server without an initial push is inconclusive, not broken.

## Verified behavior

Ruff 0.17.7 x64 on Windows sent `F401` when the synthetic notebook opened, then no empty diagnostic update during the two seconds after notebook close. This test exercises the native server, not the VS Code extension or Problems panel. Tests also cover a clean close, a missing clear, a clear for the wrong cell, a nonempty update, and an early server exit.

The probe launches the server over local stdio in a temporary directory. It doesn't inspect your workspace, notebooks, or editor. It checks cleanup expectations for a client that retains pushed diagnostics; it is not a general conformance test.

[Notebook synchronization in LSP](https://microsoft.github.io/language-server-protocol/specifications/lsp/3.17/specification/#notebookDocument_synchronization)
