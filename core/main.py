import logging
import sys
from collections import defaultdict
from pathlib import Path

from core.check.checker import GroundTruthChecker
from core.detect.detector import  DetectorOrchestrator, PatternEventsPerDetector
from core.detect.loop_to_join.loop_to_join import LoopToJoinDetector
from core.inform.informer import StdOutInformer
from core.workload import get_log_stream, load_workload

WORKLOAD = "default"


def setup_logging(level: int = logging.DEBUG) -> None:
    logging.basicConfig(
        level=level,
        stream=sys.stdout,
        format="%(asctime)s [%(levelname)s] %(filename)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

def main():
    setup_logging()

    workload_path = Path(__file__).parent.parent / "workloads" / WORKLOAD
    workload = load_workload(workload_path)

    detector_orchestrator = DetectorOrchestrator()
    detector_orchestrator.load_detector(LoopToJoinDetector())

    informer = StdOutInformer()

    log_stream = get_log_stream(workload)
    events_per_detector: PatternEventsPerDetector = defaultdict(list)
    for log_record in log_stream:
        event_per_detector = detector_orchestrator.handle_query(log_record)
        if event_per_detector:
            for detector, event in event_per_detector.items():
                events_per_detector[detector].append(event)
                informer.inform(event)

    checker = GroundTruthChecker(workload)
    for events in events_per_detector.values():
        checker.check(events)


if __name__ == "__main__":
    main()