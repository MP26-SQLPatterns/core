import core.detect.simple_detector.simple_detector as simple_detector
from core.detect.simple_detector.simple_detector import SimpleDetector
import re

from core.detect.detector import Detector
from core.models import (
    LogRecord,
    PatternEvent,
    PatternStartEvent,
    PatternType,
    PatternEndEvent,
)
from schema.tpch import RELATIONSHIPS

RELATIONSHIP_SET = {(r.source, r.target) for r in RELATIONSHIPS} | {
    (r.target, r.source) for r in RELATIONSHIPS
}



class LoopToJoinBucket(simple_detector.Bucket):
    def __init__(self, initial_entry) -> None:
        super().__init__(initial_entry)

    def schema_match(
        self, plus_one_query: str, first_loop_query_candidate: str
    ) -> bool:
        """Check for key/foreign key relationsships that look like this:
        plus_one_query: SELECT tableA_PK ... FROM tableA ...
        first_loop_query_candidate: SELECT ... FROM tableB, ... WHERE tableB_FK = ??
        tableB_FK is a foreign key for tableA_PK"""

        plus_one_query_select = simple_detector.extract_clause_set(
            plus_one_query, "SELECT"
        )

        if not plus_one_query_select:
            return False

        first_loop_query_candidate_where = simple_detector.extract_clause_set(
            first_loop_query_candidate, "WHERE"
        )
        if not first_loop_query_candidate_where:
            return False
        else:
            # check that the candidate one has the pattern WHERE FK = ??
            for i in first_loop_query_candidate_where:
                parts = re.split(r"\s*(<=|>=|<>|!=|=|<|>)\s*", i)
                if len(parts) < 3:
                    continue

                col, op, value = parts[0].strip(), parts[1], parts[2].strip()
                if op != "=":
                    continue

                # check if any combination of these columns from base and candidate are in RELATIONSHIPS
                for j in plus_one_query_select:
                    if (j, col) in RELATIONSHIP_SET and not (
                        col,
                        value,
                    ) in RELATIONSHIP_SET:
                        return True
            return False

    def matches(self, query: LogRecord):
        # bucket cannot be empty
        if not self.entries:
            return False

        # the base is the query LAST added to the bucket
        base = self.entries[-1].sql.replace("\n", " ")
        current_query = query.sql.replace("\n", " ")

        # CASE 1: only the +1 query is in the bucket
        if len(self.entries) == 1:
            # check that base has a Primary Key of some table or * in the select statement
            matches = self.schema_match(base, current_query)
            return matches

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
