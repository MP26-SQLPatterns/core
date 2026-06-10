from core.check.claude_checker import ClaudeGroundTruthChecker
from core.models import LogRecord
from core.models import Manifest
from core.models import PatternDetector
from core.models import PatternEndEvent
from core.models import PatternType
from core.models import Workload
from core.models import WorkloadEntry


def _entry(idx: int, pattern: PatternType | None, burst_id: int | None = None) -> WorkloadEntry:
    return WorkloadEntry(
        idx=idx,
        ts=idx,
        user_id=1,
        sql=f"select {idx}",
        pattern=pattern.value if pattern is not None else None,
        lookalike_for=None,
        burst_id=burst_id,
        position=None,
        template_id=f"q{idx}",
        equivalent_query_id=None,
        cardinality_profile=None,
    )


def _workload(entries: list[WorkloadEntry]) -> Workload:
    return Workload(
        manifest=Manifest(
            config={},
            generator_version="test",
            generator_git_sha=None,
            schema_version="test",
            generation_log=[],
            event_count=len(entries),
            pattern_counts={},
            lookalike_counts={},
            cardinality_counts={},
            burst_count=0,
        ),
        entries=entries,
    )


def _record(entry: WorkloadEntry) -> LogRecord:
    return LogRecord.from_workload_entry(entry)


def _checker(workload: Workload) -> ClaudeGroundTruthChecker:
    checker = ClaudeGroundTruthChecker(workload)
    checker._print_report = lambda report: None
    checker._save_report = lambda report, output_dir: None
    return checker


def test_msp_detection_on_lj_ground_truth_is_ignored_for_precision() -> None:
    entries = [_entry(0, PatternType.LoopToJoin, burst_id=1)]
    event = PatternEndEvent(
        id="e1",
        detector=PatternDetector.NotMergingSelectionPredicates,
        type=PatternType.NotMergingSelectionPredicates,
        records=[_record(entries[0])],
    )

    report = _checker(_workload(entries)).check(
        [event],
        pattern_types={PatternType.NotMergingSelectionPredicates, PatternType.LoopToJoin},
    )

    msp_stats = report.per_type[PatternType.NotMergingSelectionPredicates.value]
    lj_stats = report.per_type[PatternType.LoopToJoin.value]
    detection = report.detection_results[0]

    assert detection.precision_ignored_indices == [0]
    assert not detection.is_false_positive
    assert msp_stats.precision is None
    assert msp_stats.false_positives == 0
    assert report.overall_precision is None
    assert lj_stats.missed == 1


def test_msp_glot_detection_on_lj_ground_truth_is_ignored_for_precision() -> None:
    entries = [_entry(0, PatternType.LoopToJoin, burst_id=1)]
    event = PatternEndEvent(
        id="e1",
        detector=PatternDetector.NotMergingSelectionPredicatesGlot,
        type=PatternType.NotMergingSelectionPredicates,
        records=[_record(entries[0])],
    )

    report = _checker(_workload(entries)).check(
        [event],
        pattern_types={PatternType.NotMergingSelectionPredicates, PatternType.LoopToJoin},
    )

    glot_stats = report.per_type[PatternDetector.NotMergingSelectionPredicatesGlot.value]
    lj_stats = report.per_type[PatternType.LoopToJoin.value]
    detection = report.detection_results[0]

    assert detection.precision_ignored_indices == [0]
    assert not detection.is_false_positive
    assert glot_stats.precision is None
    assert glot_stats.false_positives == 0
    assert report.overall_precision is None
    assert lj_stats.missed == 1


def test_lj_rows_do_not_reduce_msp_precision_credit_in_mixed_detection() -> None:
    entries = [
        _entry(0, PatternType.NotMergingSelectionPredicates, burst_id=1),
        _entry(1, PatternType.LoopToJoin, burst_id=2),
    ]
    event = PatternEndEvent(
        id="e1",
        detector=PatternDetector.NotMergingSelectionPredicates,
        type=PatternType.NotMergingSelectionPredicates,
        records=[_record(entries[0]), _record(entries[1])],
    )

    report = _checker(_workload(entries)).check(
        [event],
        pattern_types={PatternType.NotMergingSelectionPredicates, PatternType.LoopToJoin},
    )

    msp_stats = report.per_type[PatternType.NotMergingSelectionPredicates.value]

    assert report.detection_results[0].precision_ignored_indices == [1]
    assert report.detection_results[0].is_true_positive
    assert msp_stats.true_positives == 1
    assert msp_stats.precision == 1.0
    assert report.overall_precision == 1.0


def test_checker_reports_glot_detector_against_msp_ground_truth() -> None:
    entries = [
        _entry(0, PatternType.NotMergingSelectionPredicates, burst_id=1),
        _entry(1, PatternType.NotMergingSelectionPredicates, burst_id=1),
    ]
    event = PatternEndEvent(
        id="e1",
        detector=PatternDetector.NotMergingSelectionPredicatesGlot,
        type=PatternType.NotMergingSelectionPredicates,
        records=[_record(entry) for entry in entries],
    )

    report = _checker(_workload(entries)).check([event])

    glot_stats = report.per_type[PatternDetector.NotMergingSelectionPredicatesGlot.value]
    detection = report.detection_results[0]

    assert detection.detector_name == PatternDetector.NotMergingSelectionPredicatesGlot.value
    assert detection.detector == PatternDetector.NotMergingSelectionPredicatesGlot
    assert detection.detected_type == PatternType.NotMergingSelectionPredicates
    assert detection.target_type == PatternType.NotMergingSelectionPredicates
    assert detection.is_true_positive
    assert glot_stats.precision == 1.0
    assert glot_stats.recall == 1.0
    assert glot_stats.gt_instance_count == 1
