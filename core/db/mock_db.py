import re

from core.models import PatternType
from core.models import Workload


class MockDB:
    def __init__(self, workload: Workload):
        self.workload = workload
        self.db = {}
        self.get_ltj_queries()

    def get_ltj_queries(self):
        for idx, entry in enumerate(self.workload.entries):
            if entry.pattern == PatternType.LoopToJoin and entry.position == 0:
                queries = []
                for e in self.workload.entries[idx + 1 :]:
                    if e.burst_id == entry.burst_id:
                        queries.append(e.sql)
                    else:
                        break
                self.db[entry.ts] = self.parse_ids(queries)

    def parse_ids(self, queries: list[str]):
        return [self.get_id(query) for query in queries]

    @staticmethod
    def get_id(query: str) -> str | None:
        o_custkey_match = re.search(r"o_custkey\s*=\s*(\d+)", query)
        if o_custkey_match:
            return o_custkey_match.group(1)

        l_orderkey_match = re.search(r"l_orderkey\s*=\s*(\d+)", query)
        if l_orderkey_match:
            return l_orderkey_match.group(1)

        print("NO KEY")

        return None

    # todo: use query id in the future
    # def query(self, query: str) -> list[str]:
    #     return self.db.get(query, [])

    def query(self, ts: int) -> list[str]:
        return self.db.get(ts, [])
