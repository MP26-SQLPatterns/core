import json
import logging
import statistics as stats
import time
from pathlib import Path

from duckdb import DuckDBPyConnection
from duckdb import Error as DuckDBError

from core.inform.result_set_checker import ResultSetChecker

logger = logging.getLogger("query_benchmarker")


class QueryBenchmarker:
    def __init__(self, conn: DuckDBPyConnection):
        self.conn = conn

    def benchmark(self, queries: list[str], as_transaction: bool = False, repetitions: int = 10):
        durations = []
        results = []
        for _ in range(repetitions):
            start = time.perf_counter()
            results = (self._run_queries_as_transaction if as_transaction else self._run_queries)(queries)
            durations.append(time.perf_counter() - start)

        return stats.mean(durations), stats.variance(durations), stats.stdev(durations), results

    def result_sets(self, queries: list[str]) -> list[list[tuple]]:
        return [self.conn.sql(q).fetchall() for q in queries]

    def _run_queries(self, queries: list[str]) -> list:
        results = []
        for q in queries:
            results.extend(self.conn.sql(q).fetchall())
        return results

    def _run_queries_as_transaction(self, queries: list[str]) -> int:
        len_sum = 0
        self.conn.begin()
        try:
            for q in queries:
                len_sum += len(self.conn.execute(q).fetchall())
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        return len_sum

    def create_benchmark_map(all_events, rewritten, benchmarker):
        benchmark_map: dict[int, dict] = {}
        for event, rewritten_event in zip(all_events, rewritten, strict=False):
            event_sql_list = [r.sql for r in event.records]
            entry = {
                "rewritten_sql": rewritten_event,
                "original": None,
                "original_txn": None,
                "rewritten": None,
                "accurate": None,
            }

            try:
                original_result_sets = benchmarker.result_sets(event_sql_list)
                orig_bench = benchmarker.benchmark(event_sql_list)
                entry["original"] = {
                    "mean": orig_bench[0],
                    "variance": orig_bench[1],
                    "stdev": orig_bench[2],
                    "n_results": len(orig_bench[3]),
                }
            except DuckDBError as error:
                logger.warning(
                    "Original benchmark failed for %s event %s; treating it as unknown: %s",
                    event.type,
                    event.id,
                    error,
                )
                benchmark_map[id(event)] = entry
                continue

            try:
                orig_txn_bench = benchmarker.benchmark(event_sql_list, as_transaction=True)
                entry["original_txn"] = {
                    "mean": orig_txn_bench[0],
                    "variance": orig_txn_bench[1],
                    "stdev": orig_txn_bench[2],
                    "n_results": (
                        orig_txn_bench[3]
                        if isinstance(orig_txn_bench[3], int)
                        else len(orig_txn_bench[3])
                    ),
                }
            except DuckDBError as error:
                logger.warning(
                    "Transactional benchmark failed for %s event %s; continuing without it: %s",
                    event.type,
                    event.id,
                    error,
                )

            if rewritten_event is not None:
                try:
                    rewritten_benchmark = benchmarker.benchmark([rewritten_event])
                    accuracy = ResultSetChecker.is_accurate(
                        event.type,
                        original_result_sets,
                        rewritten_benchmark[3],
                        getattr(rewritten_event, "mpp_projection_indices", None),
                    )
                    entry["rewritten"] = {
                        "mean": rewritten_benchmark[0],
                        "variance": rewritten_benchmark[1],
                        "stdev": rewritten_benchmark[2],
                        "n_results": len(rewritten_benchmark[3]),
                    }
                    entry["accurate"] = accuracy
                except DuckDBError as error:
                    logger.warning(
                        "Rewritten benchmark failed for %s event %s; treating it as unknown: %s",
                        event.type,
                        event.id,
                        error,
                    )
            benchmark_map[id(event)] = entry
        return benchmark_map

    @staticmethod
    def write_underperforming_cases(all_events, benchmark_map: dict[int, dict], output_path: Path) -> None:
        cases = []
        for event in all_events:
            benchmark = benchmark_map.get(id(event), {})
            original = benchmark.get("original")
            rewritten = benchmark.get("rewritten")
            if original is None or rewritten is None or rewritten["mean"] <= original["mean"]:
                continue

            cases.append(
                {
                    "event_id": event.id,
                    "pattern_type": event.type.value,
                    "uncorrected_queries": [record.sql for record in event.records],
                    "corrected_query": benchmark["rewritten_sql"],
                    "uncorrected_benchmark": original,
                    "corrected_benchmark": rewritten,
                }
            )

        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(cases, indent=2), encoding="utf-8")
        logger.info("Wrote %d underperforming corrected queries to %s", len(cases), output_path)
