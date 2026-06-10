from core.detect.simple_detector.not_merging_selection_predicates.not_merging_selection_predicates_glot import (
    NotMergingSelectionPredicatesGlotDetector,
)
from core.models import LogRecord
from core.models import PatternEndEvent


def _record(idx: int, where_value: int) -> LogRecord:
    return LogRecord(
        idx=idx,
        user_id=1,
        sql=f"SELECT a FROM t WHERE b = {where_value}",
        timestamp=idx,
    )


def test_glot_msp_detector_does_not_duplicate_initial_bucket_record() -> None:
    detector = NotMergingSelectionPredicatesGlotDetector()

    for idx in range(detector.MINIMUM_PATTERN_LEN):
        detector.handle_query(_record(idx, idx))

    events = detector.clean_up()

    assert len(events) == 1
    event = events[0]
    assert isinstance(event, PatternEndEvent)
    assert [record.idx for record in event.records] == list(range(detector.MINIMUM_PATTERN_LEN))
