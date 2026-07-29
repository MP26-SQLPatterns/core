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
