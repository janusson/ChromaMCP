# ChromaMCP in Zed

**Config file:** `settings.json` (open it in Zed with the `zed: open settings file` action).
**Wrapper key:** `context_servers`.
**Schema checked:** 2026-10-11, against <https://zed.dev/docs/ai/mcp> (section "As Custom Servers"),
which shows a local server entry of this shape.

Nothing is published to PyPI yet, so `command` points at the interpreter inside a local checkout:
replace `/path/to/ChromaMCP` with that path.

```json
{
  "context_servers": {
    "chromamcp": {
      "command": "/path/to/ChromaMCP/.venv/bin/python",
      "args": ["-m", "chromamcp.server"],
      "env": {
        "CHROMAMCP_ALLOWED_ROOT": "/path/to/your/data"
      }
    }
  }
}
```

Zed also accepts the same server as an extension, and separates "local" from "remote" entries; this is
the local, `command` form.

`CHROMAMCP_ALLOWED_ROOT` is the directory every file-reading tool is confined to; a path outside it —
including a symlink that resolves outside it — is refused with the variable named in the error. Left
unset it defaults to the server's working directory, which a GUI client does not set predictably, so
set it explicitly.

**Exercised:** 2026-12-27, the JSON block above was parsed and its documented
`command`/`args`/`env` were launched against the installed `chromamcp` wheel over stdio,
completing `initialize`, `tools/list` and a synthetic `load_chromatogram`. It was not
loaded inside Zed. The schema was checked 2026-10-11 against the published documentation
noted above.
