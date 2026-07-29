from core.models import PatternEvent
from core.models import PatternType


class ResultCountChecker:
    @staticmethod
    def expected_rewritten_result_count(event: PatternEvent, original_counts: list[int]) -> int | None:
        if not original_counts:
            return None

        if event.type == PatternType.LoopToJoin:
            return sum(original_counts[1:]) if len(original_counts) > 1 else None

        if event.type == PatternType.NotMergingProjectionPredicates:
            return original_counts[0] if all(count == original_counts[0] for count in original_counts) else None

        if event.type == PatternType.NotMergingSelectionPredicates:
            return sum(original_counts)

        return None

    @classmethod
    def is_accurate(cls, event: PatternEvent, original_counts: list[int], rewritten_count: int) -> bool | None:
        expected_count = cls.expected_rewritten_result_count(event, original_counts)
        if expected_count is None:
            return None

        return rewritten_count == expected_count
