import logging
import re

from core.detect.detector import Detector
from core.models import PatternEndEvent
from core.models import PatternEvent
from core.models import PatternStartEvent
from core.models import PatternType
from core.models import Query

logger = logging.getLogger(__name__)


class LoopToJoinResultDetector(Detector):
    PATTERN_TYPE = PatternType.LoopToJoin

    def __init__(self):
        super().__init__()
        self.last_result: list[str] | None = None
        self.index = 0
        self.current_pattern_queries: list[Query] = []

    def reset(self):
        self.last_result: list[str] | None = None
        self.index = 0
        self.current_pattern_queries: list[Query] = []

    @staticmethod
    def extract_id(sql: str) -> str | None:
        o_custkey_match = re.search(r"o_custkey\s*=\s*(\d+)", sql)
        if o_custkey_match:
            return o_custkey_match.group(1)

        l_orderkey_match = re.search(r"l_orderkey\s*=\s*(\d+)", sql)
        if l_orderkey_match:
            return l_orderkey_match.group(1)

        return None

    def handle_query(self, query: Query, result: list[str] | None = None) -> list[PatternEvent]:

        events: list[PatternEvent] = []

        # New candidate pattern discovered
        includes_select_key = bool(re.search(r"SELECT\b.*\b\w+key\b", query.sql, re.IGNORECASE | re.DOTALL))

        if includes_select_key and result:
            if self.last_result is not None:
                logger.warning("[LTJ] New SELECT encountered while pattern still active. Discarding old pattern. ")

            logger.info("[LTJ] Starting candidate pattern from SELECT.")

            self.last_result = result
            self.index = 0
            self.current_pattern_queries = [query]

        # No active pattern
        if not self.last_result:
            return []

        query_id = self.extract_id(query.sql)

        # Ignore the original SELECT query that started the pattern
        if query_id is None:
            return events

        expected_id = self.last_result[self.index]

        # Mismatch -> abort candidate
        if query_id != expected_id:
            logger.info("[LTJ] Pattern mismatch. ")
            self.reset()
            return events

        # Match
        self.current_pattern_queries.append(query)

        self.index += 1

        # First successful follow-up query
        if self.index == 1:
            logger.info("[LTJ] Pattern start detected.")

            events.append(PatternStartEvent(type=PatternType.LoopToJoin, queries=list(self.current_pattern_queries)))

        # Entire sequence matched
        if self.index == len(self.last_result):
            logger.info(f"[LTJ] Pattern completed successfully. last idx: {self.current_pattern_queries[-1].idx}")

            events.append(PatternEndEvent(type=PatternType.LoopToJoin, queries=list(self.current_pattern_queries)))

            self.reset()

        return events

    def clean_up(self) -> list[PatternEvent]:
        if not self.last_result:
            logger.debug("[LTJ] Cleanup: no active pattern.")
            return []

        remaining = self.last_result[self.index :]
        return [PatternEndEvent(type=PatternType.LoopToJoin, queries=list(self.current_pattern_queries))]
