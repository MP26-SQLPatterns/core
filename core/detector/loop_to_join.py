from core.detector.detector import Detector
from core.models import LogRecord


class LoopToJoinDetector(Detector):
    def __init__(self):
        super().__init__()
        self.records = []  # TODO: find / write (lru) data structure to find queries efficiently

    def handle_query(self, log_record: LogRecord):
        pass