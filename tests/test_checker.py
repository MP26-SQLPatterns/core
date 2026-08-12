import pytest

from core.check import GroundTruthChecker
from core.models import LogRecord
from core.models import Manifest
from core.models import PatternEndEvent
from core.models import PatternType
from core.models import Workload
from core.models import WorkloadEntry


def entry(idx: int, pattern: str | None = None, burst_id: int | None = None) -> WorkloadEntry:
    return WorkloadEntry(
        idx=idx, ts=idx, user_id=0, sql=f"SELECT {idx}", template_id="t", pattern=pattern, burst_id=burst_id
    )


def make_workload(entries: list[WorkloadEntry]) -> Workload:
    manifest = Manifest(
        config={"data_sf": 0},
        generator_version="test",
        generator_git_sha=None,
        schema_version="1",
        event_count=len(entries),
        pattern_counts={},
        burst_count=0,
    )
    return Workload(manifest=manifest, entries=entries)


def end_event(pattern_type: PatternType, indices: list[int]) -> PatternEndEvent:
    return PatternEndEvent(
        id="e",
        type=pattern_type,
        records=[LogRecord(idx=i, user_id=0, sql="", timestamp=i) for i in indices],
    )


def lj_workload() -> Workload:
    return make_workload([entry(0, "LJ", 1), entry(1, "LJ", 1), entry(2, "LJ", 1), entry(3), entry(4)])


def test_build_ground_truth_groups_by_pattern_and_burst():
    gt = GroundTruthChecker(lj_workload())._gt_instances
    assert len(gt) == 1
    assert gt[0].pattern_type == PatternType.LoopToJoin
    assert gt[0].entry_indices == [0, 1, 2]


def test_build_ground_truth_does_not_collapse_null_bursts():
    # entries sharing a pattern but missing burst_id must stay separate instances,
    # not merge into one under a shared None key.
    workload = make_workload([entry(0, "LJ", None), entry(1, "LJ", None)])
    gt = GroundTruthChecker(workload)._gt_instances
    assert len(gt) == 2
    assert all(inst.burst_id is None for inst in gt)


def test_analyze_instances_null_bursts_not_reported_as_split():
    # two separate detections, each on a null-burst instance, must not collapse
    # under a shared None key and look like one burst split across detections.
    workload = make_workload([entry(0, "LJ", None), entry(1, "LJ", None)])
    checker = GroundTruthChecker(workload)
    detections = [
        checker._match_detection(end_event(PatternType.LoopToJoin, [0])),
        checker._match_detection(end_event(PatternType.LoopToJoin, [1])),
    ]
    instance_tp, merged, split = checker._analyze_instances(detections)
    assert (instance_tp, merged, split) == (2, 0, 0)


def test_match_detection_true_positive():
    result = GroundTruthChecker(lj_workload())._match_detection(end_event(PatternType.LoopToJoin, [0, 1, 2]))
    assert result.is_true_positive


def test_match_detection_false_positive_on_clean_queries():
    result = GroundTruthChecker(lj_workload())._match_detection(end_event(PatternType.LoopToJoin, [3, 4]))
    assert result.is_false_positive


def test_match_detection_partial_when_mixing_clean_and_pattern():
    result = GroundTruthChecker(lj_workload())._match_detection(end_event(PatternType.LoopToJoin, [0, 3]))
    assert result.is_partial


def test_check_reports_perfect_scores_for_full_coverage(monkeypatch):
    checker = GroundTruthChecker(lj_workload())
    monkeypatch.setattr(checker, "_save_report", lambda *a, **k: None)

    report = checker.check([end_event(PatternType.LoopToJoin, [0, 1, 2])], pattern_types={PatternType.LoopToJoin})

    stats = report.per_type["LJ"]
    assert stats.precision == pytest.approx(1.0)
    assert stats.recall == pytest.approx(1.0)
    assert stats.f1 == pytest.approx(1.0)


def _check(workload: Workload, events: list[PatternEndEvent], output_dir):
    return GroundTruthChecker(workload).check(events, output_dir=output_dir, pattern_types={PatternType.LoopToJoin})


def test_instance_metrics_flag_a_merged_detection(tmp_path):
    # two LJ bursts; one detection spans both -> a merge, not a clean instance
    workload = make_workload([entry(0, "LJ", 1), entry(1, "LJ", 1), entry(2, "LJ", 2), entry(3, "LJ", 2)])
    stats = _check(workload, [end_event(PatternType.LoopToJoin, [0, 1, 2, 3])], tmp_path).per_type["LJ"]

    assert stats.merged_detections == 1
    assert stats.split_instances == 0
    assert stats.instance_tp == 0


def test_instance_metrics_flag_a_split_instance(tmp_path):
    # one LJ burst covered by two detections -> a split
    workload = make_workload([entry(0, "LJ", 1), entry(1, "LJ", 1), entry(2, "LJ", 1), entry(3, "LJ", 1)])
    events = [end_event(PatternType.LoopToJoin, [0, 1]), end_event(PatternType.LoopToJoin, [2, 3])]
    stats = _check(workload, events, tmp_path).per_type["LJ"]

    assert stats.split_instances == 1
    assert stats.merged_detections == 0
    assert stats.instance_tp == 0


def test_instance_metrics_count_clean_one_to_one(tmp_path):
    workload = make_workload([entry(0, "LJ", 1), entry(1, "LJ", 1)])
    stats = _check(workload, [end_event(PatternType.LoopToJoin, [0, 1])], tmp_path).per_type["LJ"]

    assert stats.instance_tp == 1
    assert stats.instance_precision == pytest.approx(1.0)
    assert stats.instance_recall == pytest.approx(1.0)
