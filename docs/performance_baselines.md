# Performance verification

Status: Active. Benchmark protocol updated 2026-12-12.

The current retained performance test is `tests/perf/test_serving_api_perf.py`.
It asserts structural budgets (query count, payload size and response
semantics), not wall-clock latency. Timing trends come from
`scripts/benchmark_serving_api.py`. Inspect its dataset, markers and assertions
before using a result to justify an API/query change. Run the test directly so a pytest failure remains visible:

```bash
.venv/bin/python -m pytest tests/perf/test_serving_api_perf.py --no-cov
```

By default the benchmark prints results without writing a report. Use an explicit
output path outside the tracked historical baseline to retain a local sample.

```bash
dir=$(mktemp -d)
.venv/bin/python -m scripts.benchmark_serving_api --articles 10000 --samples 30 --output "$dir/run.json"
```

Each case has one unmeasured warm-up. Median and nearest-rank p95 cover the
HTTP exchange only. Response validation happens after timing. Compare bytes,
SELECT counts and, for unfiltered, source and one_topic, SQLite plan fingerprints.
The date filter covers the newest quarter of seeded rows. deep_cursor measures
page four using three server-issued cursors. Use at least 80 articles, one
sample and zero or more score logs per article. The database path records
a temporary location removed before report output. Older results used a
different cursor, date window and percentile calculation. Rerun both sides
under this protocol before drawing conclusions.

`make perf` selects the `perf` marker and writes JUnit output. Exit code 5
(no tests collected) is converted into a `SKIPPED` artifact, while real pytest
failures propagate with a non-zero exit. A green Make exit can therefore mean
the suite ran — or that no tests matched; verify marker selection and collected
test counts rather than assuming a named target ran every benchmark.

`news_collector/config/perf_thresholds.py` retains historical pipeline budgets.
The earlier pipeline/enrichment/PostgreSQL profile test files cited here are
no longer in the active test tree. Do not present those constants or old
JSON results as current enforced SLOs or production database evidence.

For a proposed optimization, capture a baseline and candidate result using
the same revision-independent dataset and environment. Record hardware,
Python/dependency versions, dataset size, concurrency, warm/cold caches and
whether network/LLM work is real or mocked. Compare error rates and result
quality as well as latency. Change thresholds only with repeatable evidence
and a rationale for tolerances; never relax them merely to obtain a green run.

See `docs/ci.md` for CI coverage and `docs/operations.md` for the distinction
between test artifacts and operational measurements.
