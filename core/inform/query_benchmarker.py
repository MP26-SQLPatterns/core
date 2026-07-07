import time
import statistics as stats
from core.inform.result_count_checker import ResultCountChecker

from duckdb import DuckDBPyConnection


class QueryBenchmarker:
    def __init__(self, conn: DuckDBPyConnection):
        self.conn = conn


    def benchmark(self, queries: list[str], as_transaction: bool = False, repetitions: int = 10):
        durations = []
        n_results = 0
        for _ in range(repetitions):
            start = time.perf_counter()
            n_results = (self._run_queries_as_transaction if as_transaction else self._run_queries)(queries)
            durations.append(time.perf_counter() - start)

        return stats.mean(durations), stats.variance(durations), stats.stdev(durations), n_results

    def result_counts(self, queries: list[str]) -> list[int]:
        return [len(self.conn.sql(q).fetchall()) for q in queries]


    def _run_queries(self, queries: list[str]) -> int:
        len_sum = 0
        for q in queries:
            len_sum += len(self.conn.sql(q).fetchall())
        return len_sum

        
    def _run_queries_as_transaction(self, queries: list[str]) -> int:
        len_sum = 0
        self.conn.begin()
        for q in queries:
            len_sum += len(self.conn.execute(q).fetchall())
        self.conn.commit()
        return len_sum

    def create_benchmark_map(all_events, rewritten, benchmarker):
        benchmark_map: dict[int, dict] = {}
        for event, rewritten_event in zip(all_events, rewritten):
            event_sql_list = [r.sql for r in event.records]
            event_result_counts = benchmarker.result_counts(event_sql_list)

            orig_bench = benchmarker.benchmark(event_sql_list)
            orig_txn_bench = benchmarker.benchmark(event_sql_list, as_transaction=True)
            entry = {
                "rewritten_sql": rewritten_event,
                "original": {
                    "mean": orig_bench[0],
                    "variance": orig_bench[1],
                    "stdev": orig_bench[2],
                    "n_results": orig_bench[3],
                },
                "original_txn": {
                    "mean": orig_txn_bench[0],
                    "variance": orig_txn_bench[1],
                    "stdev": orig_txn_bench[2],
                    "n_results": orig_txn_bench[3],
                },
                "rewritten": None,
                "accurate": None,
            }

            if rewritten_event is not None:
                rewritten_benchmark = benchmarker.benchmark([rewritten_event])
                accuracy = ResultCountChecker.is_accurate(
                    event, event_result_counts, rewritten_benchmark[3]
                )
                entry["rewritten"] = {
                    "mean": rewritten_benchmark[0],
                    "variance": rewritten_benchmark[1],
                    "stdev": rewritten_benchmark[2],
                    "n_results": rewritten_benchmark[3],
                }
                entry["accurate"] = accuracy
            benchmark_map[id(event)] = entry
        return benchmark_map