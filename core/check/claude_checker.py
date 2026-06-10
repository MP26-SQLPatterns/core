import json
import logging
import os
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC
from datetime import datetime
from pathlib import Path

from core.models import PatternEndEvent
from core.models import PatternEvent
from core.models import PatternDetector
from core.models import PatternType
from core.models import Workload
from core.models import WorkloadEntry

logger = logging.getLogger("checker")

# ──────────────────────────────────────────────────────────────────────────────
# Result dataclasses
# ──────────────────────────────────────────────────────────────────────────────


@dataclass
class GroundTruthInstance:
    """One expected pattern occurrence reconstructed from the annotated workload."""

    pattern_type: PatternType
    burst_id: int
    entry_indices: list[int]


@dataclass
class DetectionMatchResult:
    """How a single PatternEndEvent lines up against the ground truth."""

    detector_name: str
    detector: PatternDetector
    target_type: PatternType
    detected_type: PatternType
    # indices from the detected event
    detected_indices: list[int]
    # How many of those indices actually belong to the declared pattern type
    matching_indices: list[int]
    # Indices that belong to a *different* pattern type (wrong label)
    wrong_type_indices: list[int]
    # Indices that should not affect precision for this detected type.
    precision_ignored_indices: list[int]
    # Indices that are clean queries (pattern=None) included by mistake
    clean_query_indices: list[int]
    # Which ground truth burst(s) this detection overlaps with
    overlapping_burst_ids: list[int]

    @property
    def is_true_positive(self) -> bool:
        scorable_size = len(self.detected_indices) - len(self.precision_ignored_indices)
        return (
            scorable_size > 0
            and len(self.matching_indices) == scorable_size
            and len(self.wrong_type_indices) == 0
            and len(self.clean_query_indices) == 0
        )

    @property
    def is_false_positive(self) -> bool:
        return not self.is_precision_ignored and len(self.matching_indices) == 0

    @property
    def is_precision_ignored(self) -> bool:
        return bool(self.detected_indices) and len(self.detected_indices) == len(self.precision_ignored_indices)

    @property
    def is_partial(self) -> bool:
        return not self.is_precision_ignored and not self.is_true_positive and not self.is_false_positive


@dataclass
class GroundTruthMatchResult:
    """How a single ground truth instance was covered by detections."""

    instance: GroundTruthInstance
    # Indices from the ground truth that were picked up by any detection
    detected_indices: list[int]
    # Indices from the ground truth that no detection covered
    missed_indices: list[int]

    @property
    def is_true_positive(self) -> bool:
        return len(self.missed_indices) == 0

    @property
    def is_false_negative(self) -> bool:
        return len(self.detected_indices) == 0

    @property
    def is_partial(self) -> bool:
        return not self.is_true_positive and not self.is_false_negative


@dataclass
class PatternTypeStats:
    pattern_type: str
    target_pattern_type: str | None = None
    # Precision side (detection-level)
    true_positives: int = 0
    false_positives: int = 0
    partial_detections: int = 0
    precision_credit: float = 0.0
    # Recall side (ground-truth-instance-level)
    fully_covered: int = 0  # TP on recall side
    partially_covered: int = 0  # partial on recall side
    missed: int = 0  # FN
    recall_credit: float = 0.0
    # Ground truth totals
    gt_instance_count: int = 0
    gt_entry_count: int = 0

    @property
    def precision(self) -> float | None:
        denom = self.true_positives + self.false_positives + self.partial_detections
        if denom == 0:
            return None
        return self.precision_credit / denom

    @property
    def recall(self) -> float | None:
        denom = self.fully_covered + self.partially_covered + self.missed
        if denom == 0:
            return None
        return self.recall_credit / denom

    @property
    def f1(self) -> float | None:
        p, r = self.precision, self.recall
        if p is None or r is None or (p + r) == 0:
            return None
        return 2 * p * r / (p + r)


@dataclass
class CheckerReport:
    run_label: str
    timestamp: str
    per_type: dict[str, PatternTypeStats]
    overall_precision: float | None
    overall_recall: float | None
    overall_f1: float | None
    detection_results: list[DetectionMatchResult]
    gt_results: list[GroundTruthMatchResult]


# ──────────────────────────────────────────────────────────────────────────────
# Checker
# ──────────────────────────────────────────────────────────────────────────────


class ClaudeGroundTruthChecker:
    def __init__(self, workload: Workload, include_lookalikes: bool = False):
        self.workload = workload
        self.include_lookalikes = include_lookalikes
        self._gt_instances: list[GroundTruthInstance] = self._build_ground_truth()

    def _effective_pattern(self, entry: WorkloadEntry) -> PatternType | None:
        pattern = entry.pattern
        if pattern is None and self.include_lookalikes:
            pattern = entry.lookalike_for
        return PatternType(pattern) if pattern is not None else None

    # ── Ground truth reconstruction ──────────────────────────────────────────

    def _build_ground_truth(self) -> list[GroundTruthInstance]:
        """
        Group annotated entries by (pattern_type, burst_id).
        Lookalikes can optionally be treated as instances of the pattern they imitate.
        """
        groups: dict[tuple[PatternType, int], list[int]] = defaultdict(list)
        for entry in self.workload.entries:
            pattern = self._effective_pattern(entry)
            if pattern is None:
                continue
            key = (pattern, entry.burst_id)
            groups[key].append(entry.idx)

        return [
            GroundTruthInstance(
                pattern_type=pattern_type,
                burst_id=burst_id,
                entry_indices=sorted(indices),
            )
            for (pattern_type, burst_id), indices in groups.items()
        ]

    # ── Core matching ─────────────────────────────────────────────────────────

    def _match_detection(self, end_event: PatternEndEvent) -> DetectionMatchResult:
        target_type = end_event.type
        detector_name = self._detector_name(end_event.detector)
        matching, wrong_type, precision_ignored, clean = [], [], [], []
        overlapping_bursts: set[int] = set()

        for record in end_event.records:
            entry: WorkloadEntry = self.workload.entries[record.idx]
            pattern = self._effective_pattern(entry)
            if pattern is None:
                clean.append(record.idx)
            elif pattern == target_type:
                matching.append(record.idx)
                if entry.burst_id is not None:
                    overlapping_bursts.add(entry.burst_id)
            elif self._ignore_for_precision(target_type, pattern):
                precision_ignored.append(record.idx)
                if entry.burst_id is not None:
                    overlapping_bursts.add(entry.burst_id)
            else:
                wrong_type.append(record.idx)
                if entry.burst_id is not None:
                    overlapping_bursts.add(entry.burst_id)

        return DetectionMatchResult(
            detector_name=detector_name,
            detector=end_event.detector,
            target_type=target_type,
            detected_type=end_event.type,
            detected_indices=[r.idx for r in end_event.records],
            matching_indices=matching,
            wrong_type_indices=wrong_type,
            precision_ignored_indices=precision_ignored,
            clean_query_indices=clean,
            overlapping_burst_ids=sorted(overlapping_bursts),
        )

    @staticmethod
    def _ignore_for_precision(detected_type: PatternType, actual_type: PatternType) -> bool:
        return (
            detected_type == PatternType.NotMergingSelectionPredicates
            and actual_type == PatternType.LoopToJoin
        )

    def _match_ground_truth(
        self,
        gt_instance: GroundTruthInstance,
        all_detected_indices: set[int],
    ) -> GroundTruthMatchResult:
        gt_set = set(gt_instance.entry_indices)
        detected = sorted(gt_set & all_detected_indices)
        missed = sorted(gt_set - all_detected_indices)
        return GroundTruthMatchResult(
            instance=gt_instance,
            detected_indices=detected,
            missed_indices=missed,
        )

    @staticmethod
    def _detector_name(detector: PatternDetector) -> str:
        return detector.value

    def _group_events_by_detector(
        self,
        pattern_events: list[PatternEvent],
        checked_pattern_types: set[PatternType],
    ) -> dict[str, tuple[PatternType, list[PatternEndEvent]]]:
        groups = {}
        for event in pattern_events:
            if not isinstance(event, PatternEndEvent) or event.type not in checked_pattern_types:
                continue
            detector_name = self._detector_name(event.detector)
            if detector_name not in groups:
                groups[detector_name] = (event.type, [])
            groups[detector_name][1].append(event)
        covered_target_types = {target_type for target_type, _events in groups.values()}
        for pattern_type in checked_pattern_types - covered_target_types:
            groups[pattern_type.value] = (pattern_type, [])
        return groups

    # ── Public API ────────────────────────────────────────────────────────────

    def check(
        self,
        pattern_events: list[PatternEvent],
        run_label: str = "run",
        output_dir: str = ".",
        pattern_types: set[PatternType] | None = None,
    ) -> CheckerReport:
        checked_pattern_types = set(PatternType) if pattern_types is None else pattern_types
        detector_event_groups = self._group_events_by_detector(pattern_events, checked_pattern_types)

        # --- Detection-side results ---
        detection_results: list[DetectionMatchResult] = []
        for _detector_name, (_target_type, end_events) in detector_event_groups.items():
            detection_results.extend(self._match_detection(event) for event in end_events)

        # Collect correctly matched indices by detector so one detector cannot
        # improve recall for another detector.
        correctly_detected_indices: dict[str, set[int]] = defaultdict(set)
        for dr in detection_results:
            correctly_detected_indices[dr.detector_name].update(dr.matching_indices)

        # --- Ground-truth-side results ---
        gt_results: list[GroundTruthMatchResult] = []

        # --- Per-detector aggregation ---
        per_type: dict[str, PatternTypeStats] = {}
        for detector_name, (target_type, _end_events) in detector_event_groups.items():
            stats = PatternTypeStats(pattern_type=detector_name, target_pattern_type=target_type.value)
            detector_gt_results = [
                self._match_ground_truth(gt, correctly_detected_indices[detector_name])
                for gt in self._gt_instances
                if gt.pattern_type == target_type
            ]
            gt_results.extend(detector_gt_results)
            # Ground truth totals
            for gt in self._gt_instances:
                if gt.pattern_type == target_type:
                    stats.gt_instance_count += 1
                    stats.gt_entry_count += len(gt.entry_indices)
            # Precision side
            for dr in detection_results:
                if dr.detector_name != detector_name:
                    continue
                detected_size = len(dr.detected_indices) - len(dr.precision_ignored_indices)
                if detected_size:
                    stats.precision_credit += len(dr.matching_indices) / detected_size
                if dr.is_true_positive:
                    stats.true_positives += 1
                elif dr.is_false_positive:
                    stats.false_positives += 1
                elif dr.is_partial:
                    stats.partial_detections += 1
            # Recall side
            for gr in detector_gt_results:
                gt_size = len(gr.instance.entry_indices)
                if gt_size:
                    stats.recall_credit += len(gr.detected_indices) / gt_size
                if gr.is_true_positive:
                    stats.fully_covered += 1
                elif gr.is_false_negative:
                    stats.missed += 1
                else:
                    stats.partially_covered += 1

            per_type[detector_name] = stats

        # --- Overall metrics (micro-average weighted by detections / gt instances) ---
        total_tp = sum(s.true_positives for s in per_type.values())
        total_fp = sum(s.false_positives for s in per_type.values())
        total_partial = sum(s.partial_detections for s in per_type.values())
        total_precision_credit = sum(s.precision_credit for s in per_type.values())
        total_recall_credit = sum(s.recall_credit for s in per_type.values())

        prec_denom = total_tp + total_fp + total_partial
        rec_denom = sum(s.fully_covered + s.partially_covered + s.missed for s in per_type.values())
        overall_precision = total_precision_credit / prec_denom if prec_denom else None
        overall_recall = total_recall_credit / rec_denom if rec_denom else None
        overall_f1 = (
            2 * overall_precision * overall_recall / (overall_precision + overall_recall)
            if overall_precision and overall_recall
            else None
        )

        report = CheckerReport(
            run_label=run_label,
            timestamp=datetime.now(UTC).isoformat(),
            per_type=per_type,
            overall_precision=overall_precision,
            overall_recall=overall_recall,
            overall_f1=overall_f1,
            detection_results=detection_results,
            gt_results=gt_results,
        )

        self._print_report(report)
        self._save_report(report, output_dir)
        return report

    # ── Console report ────────────────────────────────────────────────────────

    @staticmethod
    def _fmt_pct(value: float | None) -> str:
        return f"{value * 100:.1f}%" if value is not None else "N/A"

    @staticmethod
    def _bar(value: float | None, width: int = 20) -> str:
        if value is None:
            return "[" + " " * width + "]"
        filled = round(value * width)
        return "[" + "█" * filled + "░" * (width - filled) + "]"

    def _print_report(self, report: CheckerReport) -> None:
        sep = "─" * 72
        thick = "═" * 72

        logger.info(thick)
        logger.info(f"  GROUND TRUTH REPORT  │  {report.run_label}  │  {report.timestamp}")
        logger.info(thick)

        # ── Per-type table ────────────────────────────────────────────────────
        logger.info("")
        logger.info("  Per-detector summary")
        logger.info(sep)
        logger.info(
            f"  {'DETECTOR':<8}  {'PREC':>6}  {'REC':>6}  {'F1':>6}  "
            f"{'TP':>4} {'FP':>4} {'∂Det':>5}  "
            f"{'Full':>4} {'∂GT':>4} {'Miss':>4}  {'GT Inst':>7}"
        )
        logger.info(sep)

        for detector_name, s in report.per_type.items():
            logger.info(
                f"  {detector_name:<8}  "
                f"{self._fmt_pct(s.precision):>6}  "
                f"{self._fmt_pct(s.recall):>6}  "
                f"{self._fmt_pct(s.f1):>6}  "
                f"{s.true_positives:>4} {s.false_positives:>4} {s.partial_detections:>5}  "
                f"{s.fully_covered:>4} {s.partially_covered:>4} {s.missed:>4}  "
                f"{s.gt_instance_count:>7}"
            )

        logger.info(sep)
        logger.info(
            f"  {'OVERALL':<8}  "
            f"{self._fmt_pct(report.overall_precision):>6}  "
            f"{self._fmt_pct(report.overall_recall):>6}  "
            f"{self._fmt_pct(report.overall_f1):>6}  "
            f"{sum(s.true_positives for s in report.per_type.values()):>4} "
            f"{sum(s.false_positives for s in report.per_type.values()):>4} "
            f"{sum(s.partial_detections for s in report.per_type.values()):>5}  "
            f"{sum(s.fully_covered for s in report.per_type.values()):>4} "
            f"{sum(s.partially_covered for s in report.per_type.values()):>4} "
            f"{sum(s.missed for s in report.per_type.values()):>4}  "
            f"{sum(s.gt_instance_count for s in report.per_type.values()):>7}"
        )

        # ── Visual bars ───────────────────────────────────────────────────────
        logger.info("")
        logger.info("  Visual overview")
        logger.info(sep)
        for detector_name, s in report.per_type.items():
            logger.info(
                f"  {detector_name:<8}  P {self._bar(s.precision)}  R {self._bar(s.recall)}  F1 {self._fmt_pct(s.f1)}"
            )
        logger.info(
            f"  {'TOTAL':<8}  P {self._bar(report.overall_precision)}  "
            f"R {self._bar(report.overall_recall)}  "
            f"F1 {self._fmt_pct(report.overall_f1)}"
        )

        # ── Partial / problematic detections ─────────────────────────────────
        partial_detections = [dr for dr in report.detection_results if dr.is_partial]
        fp_detections = [dr for dr in report.detection_results if dr.is_false_positive]

        if partial_detections:
            logger.debug("")
            logger.debug(f"  Partial detections ({len(partial_detections)})")
            logger.debug(sep)
            for dr in partial_detections:
                total = len(dr.detected_indices)
                logger.debug(
                    f"  [{dr.detected_type}]  "
                    f"total={total}  "
                    f"matching={len(dr.matching_indices)}  "
                    f"wrong_type={len(dr.wrong_type_indices)}  "
                    f"precision_ignored={len(dr.precision_ignored_indices)}  "
                    f"clean_included={len(dr.clean_query_indices)}  "
                    f"bursts={dr.overlapping_burst_ids}"
                )

        if fp_detections:
            logger.debug("")
            logger.debug(f"  False positive detections ({len(fp_detections)})")
            logger.debug(sep)
            for dr in fp_detections:
                logger.debug(
                    f"  [{dr.detected_type}]  indices={dr.detected_indices[:8]}"
                    f"{'…' if len(dr.detected_indices) > 8 else ''}"
                )

        # ── Missed / partially covered ground truth instances ─────────────────
        partial_gt = [gr for gr in report.gt_results if gr.is_partial]
        missed_gt = [gr for gr in report.gt_results if gr.is_false_negative]

        if partial_gt:
            logger.debug("")
            logger.debug(f"  Partially covered ground truth instances ({len(partial_gt)})")
            logger.debug(sep)
            for gr in partial_gt:
                inst = gr.instance
                pct = len(gr.detected_indices) / len(inst.entry_indices) * 100
                logger.debug(
                    f"  [{inst.pattern_type}]  burst={inst.burst_id}  "
                    f"detected={len(gr.detected_indices)}/{len(inst.entry_indices)}  "
                    f"({pct:.0f}%)  missed_idx={gr.missed_indices[:6]}"
                    f"{'…' if len(gr.missed_indices) > 6 else ''}"
                )

        if missed_gt:
            logger.debug("")
            logger.debug(f"  Missed ground truth instances ({len(missed_gt)})")
            logger.debug(sep)
            for gr in missed_gt:
                inst = gr.instance
                logger.debug(f"  [{inst.pattern_type}]  burst={inst.burst_id}  entries={len(inst.entry_indices)}")

        logger.debug("")
        logger.info(thick)

    # ── JSON persistence ──────────────────────────────────────────────────────

    def _save_report(self, report: CheckerReport, output_dir: str) -> None:
        os.makedirs(output_dir, exist_ok=True)
        safe_label = report.run_label.replace(" ", "_").replace("/", "-")
        # Use a timestamp-based filename so every run produces its own file
        ts_compact = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
        filename = f"gt_report_{safe_label}_{ts_compact}.json"
        path = Path(__file__).parent.parent.parent / "reports" / filename

        def _serialise(obj):
            if isinstance(obj, PatternType | PatternDetector):
                return obj.value
            if hasattr(obj, "__dict__"):
                return obj.__dict__
            return str(obj)

        payload = {
            "run_label": report.run_label,
            "timestamp": report.timestamp,
            "overall": {
                "precision": report.overall_precision,
                "recall": report.overall_recall,
                "f1": report.overall_f1,
            },
            "per_type": {
                k: {
                    "precision": v.precision,
                    "recall": v.recall,
                    "f1": v.f1,
                    "target_pattern_type": v.target_pattern_type,
                    "true_positives": v.true_positives,
                    "false_positives": v.false_positives,
                    "partial_detections": v.partial_detections,
                    "precision_credit": v.precision_credit,
                    "fully_covered_gt": v.fully_covered,
                    "partially_covered_gt": v.partially_covered,
                    "missed_gt": v.missed,
                    "recall_credit": v.recall_credit,
                    "gt_instance_count": v.gt_instance_count,
                    "gt_entry_count": v.gt_entry_count,
                }
                for k, v in report.per_type.items()
            },
            "detection_results": [
                {
                    "detected_type": dr.detected_type.value,
                    "detector": dr.detector.value,
                    "detector_name": dr.detector_name,
                    "target_type": dr.target_type.value,
                    "verdict": (
                        "TP"
                        if dr.is_true_positive
                        else "FP"
                        if dr.is_false_positive
                        else "ignored"
                        if dr.is_precision_ignored
                        else "partial"
                    ),
                    "total": len(dr.detected_indices),
                    "matching": len(dr.matching_indices),
                    "wrong_type": len(dr.wrong_type_indices),
                    "precision_ignored": len(dr.precision_ignored_indices),
                    "clean_included": len(dr.clean_query_indices),
                    "overlapping_bursts": dr.overlapping_burst_ids,
                    "detected_indices": dr.detected_indices,
                }
                for dr in report.detection_results
            ],
            "gt_results": [
                {
                    "pattern_type": gr.instance.pattern_type,
                    "burst_id": gr.instance.burst_id,
                    "verdict": ("TP" if gr.is_true_positive else "FN" if gr.is_false_negative else "partial"),
                    "gt_size": len(gr.instance.entry_indices),
                    "detected_count": len(gr.detected_indices),
                    "missed_count": len(gr.missed_indices),
                    "missed_indices": gr.missed_indices,
                }
                for gr in report.gt_results
            ],
        }

        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, default=_serialise)

        logger.info(f"  Report saved → {path}")
