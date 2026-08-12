import duckdb
from duckdb import DuckDBPyConnection


def create_tpch_database(scale_factor: float) -> DuckDBPyConnection:
    """Open an in-memory DuckDB, load the TPC-H extension and generate data at
    the given scale factor. Single-threaded for stable benchmark timings."""
    conn = duckdb.connect()
    conn.execute("SET threads = 1")
    conn.execute("INSTALL tpch")
    conn.execute("LOAD tpch")
    conn.execute("CALL dbgen(sf=?)", [scale_factor])
    return conn
