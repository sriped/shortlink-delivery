# Shortlink Delivery

A URL shortener and a workflow for turning a requirement into a tested, reviewable change.

## Verify the service

From the repository root, use JDK 21 and Python 3.11 or later. The smoke test uses only the Python standard library.

```powershell
.\mvnw.cmd clean verify
python scripts/smoke.py
```

On macOS or Linux, use `./mvnw clean verify` and `python3 scripts/smoke.py`. With uv installed, `uv run --no-project scripts/smoke.py` also works.

The script starts the packaged service twice on temporary loopback ports using the same isolated SQLite file. It checks the [API contract](docs/short-link-api.md) and verifies that the original short path still resolves after restart. It inspects the redirect header without contacting the destination.
