# SQL Pattern Detector

An experimental pipeline for finding inefficient SQL access patterns in query logs, rewriting them into more efficient queries, and measuring whether the rewrite is both faster and result-equivalent.

The project currently targets generated TPC-H workloads running on DuckDB. The workloads are produced by the [SQL Pattern Log Generator](https://github.com/MP26-SQLPatterns/log-generator). A complete run replays an annotated workload through the detectors, groups matching queries into pattern occurrences, produces a corrected query for each occurrence, benchmarks both versions, renders an HTML dashboard, and evaluates the detections against the workload's ground truth.

## Supported patterns

| Code | Pattern | What the detector looks for | Rewrite |
| --- | --- | --- | --- |
| `LJ` | Loop to Join | An initial lookup followed by repeated related queries with changing predicate values | Replaces the query loop with a join |
| `MSP` | Not Merging Selection Predicates | Repeated queries that differ in compatible `WHERE` predicates | Combines the predicates into one query |
| `MPP` | Not Merging Projection Predicates | Repeated queries that request different columns from the same rows | Combines the projections into one query |

## How it works

```text
annotated workload
        ↓
streaming detectors
        ↓
pattern grouping and SQL rewriting
        ↓
DuckDB correctness checks and benchmarks
        ↓
HTML dashboard + ground-truth report
```

Detection is streaming and user-aware: queries are processed in workload-file order and matched within bounded timestamp windows. The workload annotations are not used by the detectors; they are read afterward by the ground-truth checker to calculate precision, recall, and F1.

## Requirements

- Python 3.14 or newer
- [`uv`](https://docs.astral.sh/uv/)
- Internet access on the first run so DuckDB can install its TPC-H extension

## Quick start

From the repository root:

```bash
uv sync
uv run sql-pattern-detector                 # default workload
uv run sql-pattern-detector --workload tiny # a specific bundled workload
```

The `uv run python -m core.main [--workload <name>]` module form is equivalent. During the run, the program:

1. creates an in-memory DuckDB database and generates TPC-H data at the workload's configured scale factor;
2. detects and rewrites pattern occurrences;
3. executes each original sequence and its rewrite repeatedly;
4. writes `dashboard.html` to the project root and opens it in the default browser;
5. prints ground-truth metrics and saves a timestamped JSON report under `reports/`.

The full bundled workload contains about 60,000 entries and takes substantially longer because every detected occurrence is benchmarked multiple times.

Detection and benchmarking are interruptible: pressing `Ctrl+C` stops the current phase early and continues the pipeline with whatever was found so far, so you still get a dashboard and reports for a partial run.

## Configuration

The workload and evaluation options can be set on the command line:

```bash
uv run sql-pattern-detector --workload default --include-lookalikes
```

- `--workload <name>` selects a directory under `workloads/` (defaults to the `DEFAULT_WORKLOAD` constant in [`core/main.py`](core/main.py)).
- `--include-lookalikes` counts annotated lookalike queries as ground-truth pattern instances during evaluation.
- `--samples-per-pattern <n>` benchmarks at most `n` occurrences per distinct pattern (spread across occurrence length) instead of every occurrence; `0` benchmarks all. Detection and ground-truth evaluation always cover every occurrence — only benchmarking is sampled.

The defaults live as module-level constants in `core/main.py`, so running with no arguments keeps the previous behaviour.

`dashboard.html` and the `reports/` files are always written to the project root, regardless of the working directory the run is launched from.

## Workloads

The bundled workload manifests record the exact [log-generator](https://github.com/MP26-SQLPatterns/log-generator) version and Git commit used.

Each workload lives in `workloads/<name>/` and contains:

- `manifest.json`: generator metadata, DuckDB/TPC-H configuration, and aggregate pattern counts;
- `workload.jsonl`: one query-log record per line, including timestamp, user, SQL, and optional ground-truth annotations;
- `equivalents.json`: canonical equivalent queries used by the generated workload;
- `README.md`: a short summary of the generated data.

The manifest must include a numeric `config.data_sf`, which controls the TPC-H scale factor passed to DuckDB's `dbgen` procedure.

A workload record has this general shape:

```json
{
  "ts": 1234,
  "user_id": 2,
  "sql": "SELECT ...",
  "template_id": "Q6_MSP_range",
  "pattern": "MSP",
  "burst_id": 17,
  "position": 0
}
```

Additional annotation fields such as `lookalike_for`, `equivalent_query_id`, and `cardinality_profile` may be present. Clean queries use `null` for `pattern` and `burst_id`.

## Output

### Dashboard

`dashboard.html` summarizes detected pattern families, occurrence lengths and durations, representative query fingerprints, corrected SQL, benchmark speedups, and rewrite-accuracy checks. It is written once, after benchmarking completes.

### Console summary

At the end of a run the console prints a compact per-pattern summary (distinct fingerprint entries, occurrence counts, average lengths) followed by a benchmark footer with the accurate-rewrite count and the geometric-mean speedup.

### Ground-truth reports

Every run writes `reports/gt_report_run_<timestamp>.json`. The report contains per-pattern and overall precision, recall, and F1, plus detailed detection and ground-truth coverage records.

Both generated outputs are ignored by Git.

## Project structure

```text
core/
├── main.py                 # end-to-end pipeline and CLI (Ctrl+C-interruptible)
├── workload.py             # manifest and JSONL loading
├── models.py               # workload and pattern-event models
├── utils.py                # shared SQL masking, clause extraction, geometric mean
├── pattern_storage.py      # fingerprinting and occurrence aggregation
├── check.py                # annotated ground-truth evaluation
├── detect/                 # streaming detectors and orchestration
├── correct/                # SQL rewriting, DuckDB setup, and benchmarking
└── inform/                 # HTML dashboard and console reporting
schema/                     # TPC-H schema and relationship metadata
tests/                      # automated tests
workloads/                  # bundled workloads
reports/                    # generated JSON evaluation reports
```

## Development

Install the development dependencies and run the checks with:

```bash
uv sync
uv run ruff format
uv run ruff check
uv run pytest
```

To install the repository's Git hooks:

```bash
uv run pre-commit install
```

When adding or changing a detector, add focused tests for both positive matches and nearby non-matches. Rewriter changes should also verify that the rewritten query returns the expected number of rows before relying on benchmark results.

## Current scope

This is a research prototype, not a general-purpose SQL optimizer. The detectors use a mix of lightweight SQL clause parsing and `sqlglot`, assume the bundled TPC-H schema relationships, and intentionally reject or skip SQL shapes they cannot rewrite safely (including nested-query cases in the shared rewrite path). Workloads and runtime options are selected via CLI flags, with module-level constants as defaults.

## Examples

These examples are intentionally small; the bundled workloads contain longer interleaved occurrences with the same underlying shapes.

### Loop to Join (`LJ`)

An application first finds matching customer keys and then issues one order query for each key:

```sql
SELECT c_custkey
FROM customer
WHERE c_mktsegment = 'BUILDING';

SELECT o_orderkey, o_totalprice
FROM orders
WHERE o_custkey = 101;

SELECT o_orderkey, o_totalprice
FROM orders
WHERE o_custkey = 202;
-- ...one query per customer key
```

The rewrite moves the relationship into SQL and performs the work in one query:

```sql
SELECT o_orderkey, o_totalprice
FROM orders
JOIN customer ON orders.o_custkey = customer.c_custkey
WHERE customer.c_mktsegment = 'BUILDING';
```

### Not Merging Selection Predicates (`MSP`)

The same projection is queried repeatedly for adjacent parts of a range:

```sql
SELECT l_orderkey
FROM lineitem
WHERE l_quantity >= 0 AND l_quantity < 10;

SELECT l_orderkey
FROM lineitem
WHERE l_quantity >= 10 AND l_quantity < 20;
```

The compatible predicates are merged into one range:

```sql
SELECT l_orderkey
FROM lineitem
WHERE l_quantity >= 0 AND l_quantity < 20;
```

When predicates cannot be safely collapsed into a continuous range, the rewriter preserves their meaning by joining the differing predicate fragments with `OR` instead.

### Not Merging Projection Predicates (`MPP`)

The application requests different columns from the same rows in separate queries:

```sql
SELECT l_orderkey
FROM lineitem
WHERE l_shipdate = DATE '1995-01-01';

SELECT l_quantity
FROM lineitem
WHERE l_shipdate = DATE '1995-01-01';
```

The rewrite fetches both projections at once:

```sql
SELECT l_orderkey, l_quantity
FROM lineitem
WHERE l_shipdate = DATE '1995-01-01';
```
