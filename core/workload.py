import json
from collections.abc import Iterator
from pathlib import Path

from core.models import LogRecord
from core.models import Manifest
from core.models import Workload
from core.models import WorkloadEntry


def load_workload(path: Path) -> Workload:
    with open(path / "manifest.json") as fp:
        manifest = json.load(fp)

    with open(path / "workload.jsonl") as fp:
        workload = [json.loads(line) for line in fp]

    manifest = Manifest(**manifest)
    entries = [
        WorkloadEntry(idx=idx, **workload_entry)
        for idx, workload_entry in enumerate(workload)
    ]
    return Workload(manifest=manifest, entries=entries)


def get_log_stream(workload: Workload) -> Iterator[LogRecord]:
    for workload_entry in workload.entries:
        yield LogRecord.from_workload_entry(workload_entry)
