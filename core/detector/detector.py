from abc import abstractmethod, ABC

from core.models import LogRecord


class Detector(ABC):
    @abstractmethod
    def handle_query(self, log_record: LogRecord):
        raise NotImplementedError


class DetectorOrchestrator(Detector):
    def __init__(self):
        self.detectors = []

    def load_detector(self, detector_cls: Detector):
        self.detectors.append(detector_cls)

    def handle_query(self, log_record: LogRecord):
        # todo: threads?
        for detector in self.detectors:
            detector.handle_query(log_record)
