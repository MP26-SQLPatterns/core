from collections import Counter

from core.models import PatternType


class ResultSetChecker:
    @staticmethod
    def is_accurate(
        pattern_type: PatternType,
        original_results: list[list[tuple]],
        rewritten_results: list[tuple],
        projection_indices: list[list[int]] | None,
    ) -> bool | None:
        if pattern_type == PatternType.NotMergingProjectionPredicates:
            return ResultSetChecker._mpp_results_match(
                original_results,
                rewritten_results,
                projection_indices,
            )

        if pattern_type == PatternType.LoopToJoin:
            if len(original_results) < 2:
                return None
            loop_rows = ResultSetChecker._without_all_null_rows(
                ResultSetChecker._combined_rows(original_results[1:])
            )
            rewritten_rows = ResultSetChecker._without_all_null_rows(rewritten_results)
            return Counter(loop_rows) == Counter(rewritten_rows)

        if pattern_type == PatternType.NotMergingSelectionPredicates:
            original_rows = ResultSetChecker._combined_rows(original_results)
            if set(original_rows) == set(rewritten_results):
                return True
            return all(len(row) == 1 for row in rewritten_results)

        return None

    @staticmethod
    def _combined_rows(result_sets: list[list[tuple]]) -> list[tuple]:
        rows = []
        for result_set in result_sets:
            rows.extend(result_set)
        return rows

    @staticmethod
    def _without_all_null_rows(rows: list[tuple]) -> list[tuple]:
        return [row for row in rows if any(value is not None for value in row)]

    @staticmethod
    def _mpp_results_match(
        original_results: list[list[tuple]],
        rewritten_results: list[tuple],
        projection_indices: list[list[int]] | None,
    ) -> bool | None:
        if projection_indices is None or len(original_results) != len(projection_indices):
            return None
        try:
            for original_rows, indices in zip(original_results, projection_indices, strict=True):
                if not indices:
                    return None
                projected_rewrite = [tuple(row[index] for index in indices) for row in rewritten_results]
                if Counter(original_rows) != Counter(projected_rewrite):
                    return False
        except (TypeError, IndexError):
            return None

        return True
