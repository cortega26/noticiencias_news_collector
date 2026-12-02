# Plan 224 verification

Regression coverage lives in
tests/unit/serving/test_source_health_api.py. It calls the registered FastAPI
route handlers and auth dependencies directly, covering typed validation,
round-trip storage, legacy parsing, freshness states, and temporary paths. The
oversized-body test exercises the ASGI admission route and verifies HTTP 413
before dispatch. Full successful HTTP dispatch could not be validated locally:
Starlette TestClient, HTTPX ASGI dispatch of sync handlers, and a trivial AnyIO
thread call all hang in this environment.

The tests cover:

- scoped Bearer authentication and fail-closed behavior
- typed payload rejection before storage
- atomic replacement and read round-trip
- preservation of the previous file and temp cleanup on replace failure
- temp creation failure without a partial artifact
- wrapped and legacy flat-map snapshot formats
- available, missing, invalid, and stale states
- oversized upload rejection before JSON parsing

Run the focused tests first with:

    .venv/bin/pytest tests/unit/serving/test_source_health_api.py -q --no-cov

See `results.md` for the commands and observed results.
