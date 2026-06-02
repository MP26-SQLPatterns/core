import core.detect.simple_detector.simple_detector as simple_detector
from core.detect.simple_detector.simple_detector import SimpleDetector
import re
# import yaml
from pathlib import Path
from core.detect.detector import Detector
from core.models import (
    LogRecord,
    PatternEvent,
    PatternStartEvent,
    PatternType,
    PatternEndEvent,
)


class LoopToJoinBucket(simple_detector.Bucket):
    def __init__(self, initial_entry) -> None:
        super().__init__()
        self.entries.append(initial_entry)

    @staticmethod
    def load_schema(path="schema/tpch.yaml"):
        with open(path) as f:
            return yaml.safe_load(f)

    def schema_match(
        self, plus_one_query: str, first_loop_query_candidate: str
    ) -> bool:
        """Check for key/foreign key relationsships that look like this:
            plus_one_query: SELECT tableA_PK ... FROM tableA ... 
            first_loop_query_candidate: SELECT ... FROM tableB, ... WHERE tableB_FK = ??
            tableB_FK is a foreign key for tableA_PK"""

        schema = self.load_schema()

        # extract seed from the plus one query
        plus_one_query_select = simple_detector.extract_clause_set(plus_one_query, "SELECT")
        plus_one_query_where = simple_detector.extract_clause_set(plus_one_query, "FROM")

        if not plus_one_query_select:
            return False

        seed_cols = list(plus_one_query_select)

        # extract WHERE from the candidate for the first loop query
        first_loop_query_candidate_where = simple_detector.extract_clause_set(first_loop_query_candidate, "WHERE")
        if not first_loop_query_candidate_where:
            return False

        # build FK graph
        fk_map = {}  # structure: col -> referenced col

        for table, meta in schema["tables"].items():
            for col, info in meta["columns"].items():
                fk = info.get("foreign_key")
                if fk:
                    fk_map[col] = fk  # e.g. o_custkey -> customer.c_custkey

        # reverse map (PK lookup)
        pk_map = {}
        for table, meta in schema["tables"].items():
            for col, info in meta["columns"].items():
                if info.get("primary_key"):
                    pk_map[f"{table}.{col}"] = True

        # detect loop constant usage
        for predicate in first_loop_query_candidate_where:
            parts = re.split(r"\s*(=)\s*", predicate)
            if len(parts) < 3:
                continue

            col, op, value = parts[0].strip(), parts[1], parts[2].strip()

            if op != "=":
                continue

            # seed column reused
            for seed in seed_cols:
                if seed.endswith(col) or col.endswith(seed):

                    # FK expansion check
                    if col in fk_map:
                        return True

                    # or direct PK match
                    for fk_col, ref in fk_map.items():
                        if ref.endswith(col):
                            return True

        return False

    def matches(self, query: LogRecord):
        # bucket cannot be empty
        if not self.entries:
            return False

        base = self.entries[0].sql.replace("\n", " ")
        current_query = query.sql.replace("\n", " ")

        # CASE 1: only the +1 query is in the bucket
        if self.entries.count == 1:
            matches = self.schema_match(base, current_query)

        # CASE 2:
        # after we have found the +1 query and the first of the n queries
        clauses_to_compare_for_exact_match = [
            "SELECT",
        ]

        for clause in clauses_to_compare_for_exact_match:
            if simple_detector.extract_clause_set(
                current_query, clause
            ) != simple_detector.extract_clause_set(base, clause):
                return False

        # queries must have the same number of selection predicates in the WHERE clause
        sel_current_query = simple_detector.extract_clause_set(current_query, "WHERE")
        sel_base = simple_detector.extract_clause_set(base, "WHERE")
        if len(sel_current_query) == len(sel_base):
            differences = sel_current_query.symmetric_difference(sel_base)
            # there must be exactly one predicate that is different, therefore there are two elements that are not in both
            if len(differences) == 2:
                parts = [
                    re.split(
                        r"\s*(>=|<=|!=|<>|=|>|<)\s*", d, maxsplit=1, flags=re.IGNORECASE
                    )
                    for d in differences
                ]
                # this predicate must be an '=' predicate where its variable is the same and only the value is different
                if len(parts[0]) > 2 and len(parts[1]) > 2:
                    if (
                        parts[0][1] == "="
                        and parts[1][1] == "="
                        and parts[0][0] == parts[1][0]
                    ):
                        return True

        return False


class LoopToJoinDetector(SimpleDetector):
    BUCKET_CLASS = LoopToJoinBucket
    PATTERN_TYPE = PatternType.LoopToJoin
    MINIMUM_PATTERN_LEN = 3
