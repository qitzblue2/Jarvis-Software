# Contributing

```bash
make test        # fast test suite (no downloads)
make test-all    # includes model-download tests
make lint        # ruff + mypy + shellcheck
```

Rules:
- Typed Python 3.11+.
- Every new device command needs a Pydantic argument schema and a test.
- Never execute model or user text as code.
- Never report success without confirmation from the tool or device.
- No secrets in code.
