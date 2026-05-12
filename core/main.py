import logging
import sys
from pathlib import Path

from core.detector.detector import Detector, DetectorOrchestrator
from core.detector.loop_to_join import LoopToJoinDetector
from core.workload import get_log_stream

WORKLOAD = "tiny"


def setup_logging(level: int = logging.DEBUG) -> None:
    logging.basicConfig(
        level=level,
        stream=sys.stdout,
        format="%(asctime)s [%(levelname)s] %(filename)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

def main():
    setup_logging()

    workload_path = Path(__file__).parent / "workloads" / WORKLOAD
    log_stream = get_log_stream(workload_path)

    detector = DetectorOrchestrator()
    detector.load_detector(LoopToJoinDetector())

    for log_record in log_stream:
        detector.handle_query(log_record)


if __name__ == "__main__":
    main()