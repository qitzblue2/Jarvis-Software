# J.A.R.V.I.S. — Prototypes (pre-build)

These are **prototypes for review**, not the finished system. They exist so you can
see the look and the core safety logic before the full repository is built.

| File | What it is |
|---|---|
| `dashboard.html` | Clickable UI mock of all 9 dashboard pages. Open it in any browser. **All numbers/devices are simulated** (yellow banner says so). |
| `jarvis_core.py` | Working Python prototype of the "brain": fast-path intent router + allowlisted tool registry + permission tiers + confirmation + audit log. No LLM, no hardware. |
| `tests/test_core.py` | 10 pytest tests proving the safety rules (no shell, no fake success, confirmation required, etc.). |

## Run them

```bash
xdg-open prototype/dashboard.html      # or just double-click it
```

```bash
pip install pydantic pytest
python3 prototype/jarvis_core.py       # prints a demo conversation + audit log
python3 -m pytest -q prototype/tests
```

## Try in the dashboard's Chat page
- `what time is it` → fast path, no LLM, under 1 ms
- `turn on the demo led` → device acknowledges → "Done"
- `turn on the garage led` → no such device → honest failure
- `restart jarvis-voice` → confirmation dialog first
- anything else → (simulated) streamed LLM reply, with a working Stop button
