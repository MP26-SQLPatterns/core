import time
import statistics as stats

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
