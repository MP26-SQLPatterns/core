import logging

from core.inform.informer import Informer
from core.models import PatternEvent
from core.pattern_storage import PatternStorage
from core.utils import geometric_mean

logger = logging.getLogger("informer")

SEP = "─" * 72
THICK = "═" * 72


class StdOutInformer(Informer):
    """Console reporter. Prints a compact summary of the aggregated patterns
    (and rewrite speedups, when benchmarks are available) once the run is
    finalised."""

    def __init__(self, storage: PatternStorage):
        super().__init__(storage)
        self._benchmarks: dict[int, dict] = {}

    def inform(
        self,
        events: list[PatternEvent] | None = None,
        final: bool = False,
        benchmarks: dict[int, dict] | None = None,
    ):
        if benchmarks:
            self._benchmarks.update(benchmarks)
        if final:
            self._print_summary()

    def _print_summary(self) -> None:
        entries = self.storage.all_entries()
        total_occurrences = sum(e.pattern_occurences for e in entries)

        logger.info(THICK)
        logger.info(
            f"  PATTERN SUMMARY  │  types={len(self.storage.types())}  "
            f"entries={len(self.storage)}  occurrences={total_occurrences}"
        )
        logger.info(THICK)

        for pattern_type, type_entries in self.storage.items():
            plural = "y" if len(type_entries) == 1 else "ies"
            header = f"{pattern_type.name} ({pattern_type.value})"
            logger.info("")
            logger.info(f"  ── {header} — {len(type_entries)} distinct entr{plural}")
            logger.info(SEP)
            logger.info(f"  {'#':<4}  {'OCC':>5}  {'AVG LEN':>7}  REPRESENTATIVE FINGERPRINT")
            logger.info(SEP)
            for idx, entry in enumerate(sorted(type_entries, key=lambda e: e.pattern_occurences, reverse=True)):
                first_fp = entry.representative[0] if entry.representative else "(none)"
                avg_len = entry.average_pattern_length
                logger.info(f"  {idx:<4}  {entry.pattern_occurences:>5}  {avg_len:>7.1f}  {first_fp}")
                for fp in entry.representative[1:]:
                    logger.info(f"  {'':4}  {'':5}  {'':7}  {fp}")

        self._print_benchmark_footer()
        logger.info(THICK)

    def _print_benchmark_footer(self) -> None:
        if not self._benchmarks:
            return

        speedups: list[float] = []
        accurate = 0
        checked = 0
        for info in self._benchmarks.values():
            if info.get("accurate") is True:
                accurate += 1
                checked += 1
                original, rewritten = info.get("original"), info.get("rewritten")
                if original and rewritten and original["mean"] > 0 and rewritten["mean"] > 0:
                    speedups.append(original["mean"] / rewritten["mean"])
            elif info.get("accurate") is False:
                checked += 1

        overall = geometric_mean(speedups) if speedups else None
        speedup_txt = f"{overall:.1f}x" if overall else "n/a"
        accuracy_txt = f"{accurate}/{checked}" if checked else "n/a"

        logger.info("")
        logger.info(SEP)
        logger.info(
            f"  BENCHMARKS  │  rewrites={len(self._benchmarks)}  "
            f"accurate={accuracy_txt}  geo-mean speedup={speedup_txt}"
        )
