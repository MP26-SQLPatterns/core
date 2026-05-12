from dataclasses import dataclass


@dataclass
class LogRecord:
    userId: str
    query: str
    timestamp: int
