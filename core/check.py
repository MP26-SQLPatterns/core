import json
import logging
from collections import Counter
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC
from datetime import datetime
from pathlib import Path

from core.models import PatternEndEvent
from core.models import PatternEvent
from core.models import PatternType
from core.models import Workload
from core.models import WorkloadEntry

logger = logging.getLogger("checker")


def safe_div(numerator: float, denominator: float) -> float | None:
    return numerator / denominator if denominator else None


def f1_score(precision: float | None, recall: float | None) -> float | None:
    if precision is None or recall is None:
        return None
    if precision + recall == 0:
        return 0.0
    return 2 * precision * recall / (precision + recall)


# ──────────────────────────────────────────────────────────────────────────────
# Result dataclasses
# ──────────────────────────────────────────────────────────────────────────────


@dataclass
class GroundTruthInstance:
    """One expected pattern occurrence reconstructed from the annotated workload."""

    pattern_type: PatternType
    burst_id: int | None
    entry_indices: list[int]


@dataclass
class DetectionMatchResult:
    """How a single PatternEndEvent lines up against the ground truth."""

    detected_type: PatternType
    # indices from the detected event
    detected_indices: list[int]
    # How many of those indices actually belong to the declared pattern type
    matching_indices: list[int]
    # Indices that belong to a *different* pattern type (wrong label)
    wrong_type_indices: list[int]
    # Indices that are clean queries (pattern=None) included by mistake
    clean_query_indices: list[int]
    # Which ground truth burst(s) this detection overlaps with
    overlapping_burst_ids: list[int]
    # Gini impurity over the detection's ground-truth burst assignments.
    gini_impurity: float

    @property
    def is_pure(self) -> bool:
        return self.gini_impurity == 0.0

    @property
    def is_true_positive(self) -> bool:
        return (
            len(self.matching_indices) == len(self.detected_indices)
            and len(self.wrong_type_indices) == 0
            and len(self.clean_query_indices) == 0
        )

    @property
    def is_false_positive(self) -> bool:
        return len(self.matching_indices) == 0

    @property
    def is_partial(self) -> bool:
        return not self.is_true_positive and not self.is_false_positive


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
    # Precision side (detection-level)
    true_positives: int = 0
    false_positives: int = 0
    partial_detections: int = 0
    precision_credit: float = 0.0
    gini_impurity_sum: float = 0.0
    impure_detections: int = 0
    # Recall side (ground-truth-instance-level)
    fully_covered: int = 0  # TP on recall side
    partially_covered: int = 0  # partial on recall side
    missed: int = 0  # FN
    recall_credit: float = 0.0
    # Ground truth totals
    gt_instance_count: int = 0
    gt_entry_count: int = 0
    # Instance / boundary side: each detection should map 1:1 to one gt burst.
    instance_tp: int = 0  # clean 1:1 (detection ↔ single, uniquely-detected burst)
    merged_detections: int = 0  # one detection spanning >1 gt burst
    split_instances: int = 0  # one gt burst covered by >1 detection

    @property
    def detection_count(self) -> int:
        return self.true_positives + self.false_positives + self.partial_detections

    @property
    def precision(self) -> float | None:
        # Soft precision: mean per-detection purity (fraction of correctly typed indices).
        return safe_div(self.precision_credit, self.detection_count)

    @property
    def gini_impurity(self) -> float | None:
        return safe_div(self.gini_impurity_sum, self.detection_count)

    @property
    def recall(self) -> float | None:
        # Soft recall: mean per-instance coverage (fraction of gt indices detected).
        return safe_div(self.recall_credit, self.gt_instance_count)

    @property
    def f1(self) -> float | None:
        return f1_score(self.precision, self.recall)

    # Instance-level metrics penalise merging/splitting that the type-level
    # (soft) metrics above are blind to.
    @property
    def instance_precision(self) -> float | None:
        return safe_div(self.instance_tp, self.detection_count)

    @property
    def instance_recall(self) -> float | None:
        return safe_div(self.instance_tp, self.gt_instance_count)

    @property
    def instance_f1(self) -> float | None:
        return f1_score(self.instance_precision, self.instance_recall)


@dataclass
class CheckerReport:
    run_label: str
    timestamp: str
    per_type: dict[str, PatternTypeStats]
    overall_precision: float | None
    overall_recall: float | None
    overall_f1: float | None
    overall_gini_impurity: float | None
    overall_instance_precision: float | None
    overall_instance_recall: float | None
    overall_instance_f1: float | None
    detection_results: list[DetectionMatchResult]
    gt_results: list[GroundTruthMatchResult]


# ──────────────────────────────────────────────────────────────────────────────
# Checker
# ──────────────────────────────────────────────────────────────────────────────


class GroundTruthChecker:
    def __init__(self, workload: Workload, include_lookalikes: bool = False):
        self.workload = workload
        self.include_lookalikes = include_lookalikes
        self._gt_instances: list[GroundTruthInstance] = self._build_ground_truth()

    def _effective_pattern(self, entry: WorkloadEntry) -> PatternType | None:
        pattern = entry.pattern
        if pattern is None and self.include_lookalikes:
            pattern = entry.lookalike_for
        return PatternType(pattern) if pattern is not None else None

    @staticmethod
    def _burst_key(entry: WorkloadEntry) -> object:
        # Missing burst IDs represent unknown, distinct instances rather than one
        # shared burst. This matches the ground-truth reconstruction semantics.
        return entry.burst_id if entry.burst_id is not None else ("_no_burst", entry.idx)

    def detection_gini_impurity(self, end_event: PatternEndEvent) -> float:
        """Return 1 - sum(p_i^2) over the event's burst assignments."""
        if not end_event.records:
            return 1.0
        burst_counts = Counter(self._burst_key(self.workload.entries[record.idx]) for record in end_event.records)
        total = len(end_event.records)
        return 1.0 - sum((count / total) ** 2 for count in burst_counts.values())

    def is_detection_pure(self, end_event: PatternEndEvent) -> bool:
        return self.detection_gini_impurity(end_event) == 0.0

    # ── Ground truth reconstruction ──────────────────────────────────────────

    def _build_ground_truth(self) -> list[GroundTruthInstance]:
        """
        Group annotated entries by (pattern_type, burst_id).
        Lookalikes can optionally be treated as instances of the pattern they imitate.
        """
        groups: dict[tuple[PatternType, object], list[int]] = defaultdict(list)
        for entry in self.workload.entries:
            pattern = self._effective_pattern(entry)
            if pattern is None:
                continue
            # burst_id is optional; entries without one must not collapse into a
            # single instance, so key each on its own idx instead of a shared None.
            burst_key = self._burst_key(entry)
            groups[(pattern, burst_key)].append(entry.idx)

        return [
            GroundTruthInstance(
                pattern_type=pattern_type,
                burst_id=burst_key if isinstance(burst_key, int) else None,
                entry_indices=sorted(indices),
            )
            for (pattern_type, burst_key), indices in groups.items()
        ]

    # ── Core matching ─────────────────────────────────────────────────────────

    def _match_detection(self, end_event: PatternEndEvent) -> DetectionMatchResult:
        matching, wrong_type, clean = [], [], []
        overlapping_bursts: set[int] = set()

        for record in end_event.records:
            entry: WorkloadEntry = self.workload.entries[record.idx]
            pattern = self._effective_pattern(entry)
            if pattern is None:
                clean.append(record.idx)
            elif pattern == end_event.type:
                matching.append(record.idx)
                if entry.burst_id is not None:
                    overlapping_bursts.add(entry.burst_id)
            else:
                wrong_type.append(record.idx)
                if entry.burst_id is not None:
                    overlapping_bursts.add(entry.burst_id)

        return DetectionMatchResult(
            detected_type=end_event.type,
            detected_indices=[r.idx for r in end_event.records],
            matching_indices=matching,
            wrong_type_indices=wrong_type,
            clean_query_indices=clean,
            overlapping_burst_ids=sorted(overlapping_bursts),
            gini_impurity=self.detection_gini_impurity(end_event),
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

    # ── Instance / boundary matching ──────────────────────────────────────────

    def _analyze_instances(self, detections: list[DetectionMatchResult]) -> tuple[int, int, int]:
        """
        Boundary check for the detections of a single pattern type.

        Assigns every detection to the gt burst holding the majority of its
        matching entries, then counts clean 1:1 pairs vs. the two grouping
        errors the type-level metrics ignore:
          - merge: one detection spanning >1 gt burst
          - split: one gt burst covered by >1 detection

        Returns (instance_tp, merged_detections, split_instances).
        """
        burst_detections: dict[object, list[bool]] = defaultdict(list)  # burst -> is_merged flags
        merged_detections = 0
        for det_idx, dr in enumerate(detections):
            if not dr.matching_indices:
                continue
            # burst_id is optional; bucket entries without one under a key unique to
            # this detection so they neither look merged (within it) nor split (across).
            burst_counts = Counter(
                self.workload.entries[i].burst_id
                if self.workload.entries[i].burst_id is not None
                else ("_no_burst", det_idx)
                for i in dr.matching_indices
            )
            is_merged = len(burst_counts) > 1
            merged_detections += is_merged
            dominant_burst = burst_counts.most_common(1)[0][0]
            burst_detections[dominant_burst].append(is_merged)

        instance_tp = 0
        split_instances = 0
        for flags in burst_detections.values():
            if len(flags) > 1:
                split_instances += 1
            elif not flags[0]:  # exactly one detection assigned, and it is not merged
                instance_tp += 1
        return instance_tp, merged_detections, split_instances

    # ── Public API ────────────────────────────────────────────────────────────

    def check(
        self,
        pattern_events: list[PatternEvent],
        run_label: str = "run",
        output_dir: str | Path | None = None,
        pattern_types: set[PatternType] | None = None,
    ) -> CheckerReport:
        self._timestamp = datetime.now(UTC)
        checked_pattern_types = set(PatternType) if pattern_types is None else pattern_types
        end_events = [e for e in pattern_events if isinstance(e, PatternEndEvent) and e.type in checked_pattern_types]

        # --- Detection-side results ---
        detection_results: list[DetectionMatchResult] = [self._match_detection(e) for e in end_events]

        # Collect correctly matched indices by pattern type so detections for one
        # pattern cannot improve recall for another pattern.
        correctly_detected_indices: dict[PatternType, set[int]] = defaultdict(set)
        for dr in detection_results:
            correctly_detected_indices[dr.detected_type].update(dr.matching_indices)

        # --- Ground-truth-side results ---
        gt_results: list[GroundTruthMatchResult] = [
            self._match_ground_truth(gt, correctly_detected_indices[gt.pattern_type])
            for gt in self._gt_instances
            if gt.pattern_type in checked_pattern_types
        ]

        # --- Per-type aggregation ---
        per_type: dict[str, PatternTypeStats] = {
            pt.value: self._aggregate_type_stats(pt, detection_results, gt_results)
            for pt in PatternType
            if pt in checked_pattern_types
        }

        # --- Overall metrics (micro-average weighted by detections / gt instances) ---
        overall = self._overall_metrics(per_type)

        report = CheckerReport(
            run_label=run_label,
            timestamp=self._timestamp.isoformat(),
            per_type=per_type,
            overall_precision=overall[0],
            overall_recall=overall[1],
            overall_f1=overall[2],
            overall_gini_impurity=overall[3],
            overall_instance_precision=overall[4],
            overall_instance_recall=overall[5],
            overall_instance_f1=overall[6],
            detection_results=detection_results,
            gt_results=gt_results,
        )

        self._print_report(report)
        self._save_report(report, output_dir)
        return report

    def _aggregate_type_stats(
        self,
        pt: PatternType,
        detection_results: list[DetectionMatchResult],
        gt_results: list[GroundTruthMatchResult],
    ) -> PatternTypeStats:
        stats = PatternTypeStats(pattern_type=pt.value)
        # Ground truth totals
        for gt in self._gt_instances:
            if gt.pattern_type == pt:
                stats.gt_instance_count += 1
                stats.gt_entry_count += len(gt.entry_indices)
        self._accumulate_precision(stats, pt, detection_results)
        self._accumulate_recall(stats, pt, gt_results)
        stats.instance_tp, stats.merged_detections, stats.split_instances = self._analyze_instances(
            [dr for dr in detection_results if dr.detected_type == pt]
        )
        return stats

    @staticmethod
    def _accumulate_precision(stats: PatternTypeStats, pt: PatternType, detection_results) -> None:
        for dr in detection_results:
            if dr.detected_type != pt:
                continue
            detected_size = len(dr.detected_indices)
            if detected_size:
                stats.precision_credit += len(dr.matching_indices) / detected_size
            stats.gini_impurity_sum += dr.gini_impurity
            stats.impure_detections += not dr.is_pure
            if dr.is_true_positive:
                stats.true_positives += 1
            elif dr.is_false_positive:
                stats.false_positives += 1
            else:
                stats.partial_detections += 1

    @staticmethod
    def _accumulate_recall(stats: PatternTypeStats, pt: PatternType, gt_results) -> None:
        for gr in gt_results:
            if gr.instance.pattern_type != pt:
                continue
            gt_size = len(gr.instance.entry_indices)
            if gt_size:
                stats.recall_credit += len(gr.detected_indices) / gt_size
            if gr.is_true_positive:
                stats.fully_covered += 1
            elif gr.is_false_negative:
                stats.missed += 1
            else:
                stats.partially_covered += 1

    @staticmethod
    def _overall_metrics(per_type: dict[str, PatternTypeStats]) -> tuple[float | None, ...]:
        total_detections = sum(s.detection_count for s in per_type.values())
        total_gt_instances = sum(s.gt_instance_count for s in per_type.values())

        precision = safe_div(sum(s.precision_credit for s in per_type.values()), total_detections)
        recall = safe_div(sum(s.recall_credit for s in per_type.values()), total_gt_instances)
        gini_impurity = safe_div(sum(s.gini_impurity_sum for s in per_type.values()), total_detections)

        total_instance_tp = sum(s.instance_tp for s in per_type.values())
        instance_precision = safe_div(total_instance_tp, total_detections)
        instance_recall = safe_div(total_instance_tp, total_gt_instances)

        return (
            precision,
            recall,
            f1_score(precision, recall),
            gini_impurity,
            instance_precision,
            instance_recall,
            f1_score(instance_precision, instance_recall),
        )

    # ── Console report ────────────────────────────────────────────────────────

    @staticmethod
    def _fmt_pct(value: float | None) -> str:
        return f"{value * 100:.1f}%" if value is not None else "N/A"

    def _print_report(self, report: CheckerReport) -> None:
        pct = self._fmt_pct
        header = (
            f"  {'TYPE':<7} {'P':>6} {'R':>6} {'F1':>6}  │ "
            f"{'GImp':>6} {'Imp':>4}  │ "
            f"{'iP':>6} {'iR':>6} {'iF1':>6}  │ "
            f"{'GT':>4} {'FP':>3} {'FN':>3} {'Mrg':>4} {'Spl':>4}"
        )
        sep = "─" * len(header)
        thick = "═" * len(header)

        def render(label, p, r, f, gini, imp, ip, ir, if_, gt, fp, fn, mrg, spl) -> None:
            logger.info(
                f"  {label:<7} {pct(p):>6} {pct(r):>6} {pct(f):>6}  │ "
                f"{pct(gini):>6} {imp:>4}  │ "
                f"{pct(ip):>6} {pct(ir):>6} {pct(if_):>6}  │ "
                f"{gt:>4} {fp:>3} {fn:>3} {mrg:>4} {spl:>4}"
            )

        logger.info(thick)
        logger.info(f"  GROUND TRUTH REPORT  │  {report.run_label}  │  {report.timestamp}")
        logger.info(thick)
        logger.info(
            "  type = labeling (P/R/F1)   ·   GImp = mean Gini impurity   ·   "
            "inst = boundary (iP/iR/iF1, penalises merge/split)"
        )
        logger.info(sep)
        logger.info(header)
        logger.info(sep)

        for pt in PatternType:
            if pt.value not in report.per_type:
                continue
            s = report.per_type[pt.value]
            render(
                pt.value,
                s.precision,
                s.recall,
                s.f1,
                s.gini_impurity,
                s.impure_detections,
                s.instance_precision,
                s.instance_recall,
                s.instance_f1,
                s.gt_instance_count,
                s.false_positives,
                s.missed,
                s.merged_detections,
                s.split_instances,
            )

        logger.info(sep)
        render(
            "OVERALL",
            report.overall_precision,
            report.overall_recall,
            report.overall_f1,
            report.overall_gini_impurity,
            sum(s.impure_detections for s in report.per_type.values()),
            report.overall_instance_precision,
            report.overall_instance_recall,
            report.overall_instance_f1,
            sum(s.gt_instance_count for s in report.per_type.values()),
            sum(s.false_positives for s in report.per_type.values()),
            sum(s.missed for s in report.per_type.values()),
            sum(s.merged_detections for s in report.per_type.values()),
            sum(s.split_instances for s in report.per_type.values()),
        )

        self._log_problem_details(report, sep)
        logger.debug("")
        logger.info(thick)

    @staticmethod
    def _log_problem_details(report: CheckerReport, sep: str) -> None:
        """Debug-level breakdown of the detections and ground-truth instances
        that were only partially matched or missed entirely."""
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
                    f"clean_included={len(dr.clean_query_indices)}  "
                    f"bursts={dr.overlapping_burst_ids}  "
                    f"gini_impurity={dr.gini_impurity:.3f}"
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

    # ── JSON persistence ──────────────────────────────────────────────────────

    def _save_report(self, report: CheckerReport, output_dir: str | Path | None) -> None:
        reports_dir = Path(output_dir) if output_dir is not None else Path(__file__).parent.parent / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        safe_label = report.run_label.replace(" ", "_").replace("/", "-")
        # Use a timestamp-based filename so every run produces its own file
        ts_compact = self._timestamp.strftime("%Y%m%dT%H%M%S")
        path = reports_dir / f"gt_report_{safe_label}_{ts_compact}.json"

        def _serialise(obj):
            if isinstance(obj, PatternType):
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
                "gini_impurity": report.overall_gini_impurity,
                "instance_precision": report.overall_instance_precision,
                "instance_recall": report.overall_instance_recall,
                "instance_f1": report.overall_instance_f1,
            },
            "per_type": {
                k: {
                    "precision": v.precision,
                    "recall": v.recall,
                    "f1": v.f1,
                    "true_positives": v.true_positives,
                    "false_positives": v.false_positives,
                    "partial_detections": v.partial_detections,
                    "precision_credit": v.precision_credit,
                    "gini_impurity": v.gini_impurity,
                    "impure_detections": v.impure_detections,
                    "fully_covered_gt": v.fully_covered,
                    "partially_covered_gt": v.partially_covered,
                    "missed_gt": v.missed,
                    "recall_credit": v.recall_credit,
                    "instance_precision": v.instance_precision,
                    "instance_recall": v.instance_recall,
                    "instance_f1": v.instance_f1,
                    "instance_tp": v.instance_tp,
                    "merged_detections": v.merged_detections,
                    "split_instances": v.split_instances,
                    "gt_instance_count": v.gt_instance_count,
                    "gt_entry_count": v.gt_entry_count,
                }
                for k, v in report.per_type.items()
            },
            "detection_results": [
                {
                    "detected_type": dr.detected_type.value,
                    "verdict": ("TP" if dr.is_true_positive else "FP" if dr.is_false_positive else "partial"),
                    "total": len(dr.detected_indices),
                    "matching": len(dr.matching_indices),
                    "wrong_type": len(dr.wrong_type_indices),
                    "clean_included": len(dr.clean_query_indices),
                    "overlapping_bursts": dr.overlapping_burst_ids,
                    "gini_impurity": dr.gini_impurity,
                    "pure": dr.is_pure,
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
