import logging
import webbrowser
from pathlib import Path
from datetime import datetime
from abc import ABC
from abc import abstractmethod

from core.models import PatternEndEvent
from core.models import PatternEvent

logger = logging.getLogger("informer")


class Informer(ABC):
    @abstractmethod
    def inform(self, event: PatternEvent):
        raise NotImplementedError


class StdOutInformer(Informer):
    def inform(self, events: list[PatternEvent]):
        for event in events:
            if isinstance(event, PatternEndEvent):
                logger.debug(
                    f"PATTERN DETECTED: {event.type.name} with {len(event.records)} queries"
                    f" starting from {event.records[-1].idx}"
                )


class DashboardInformer(Informer):
    def __init__(self, output_path: str = "dashboard.html"):
        self.output_path = Path(output_path)
        self._opened = False
        self._all_events = []

    def inform(self, events: list[PatternEvent], final: bool = False):
        new_events = [e for e in events if isinstance(e, PatternEndEvent)]
        if not new_events:
            return

        self._all_events.extend(new_events)

        html = self._build_html(self._all_events)
        self.output_path.write_text(html, encoding="utf-8")

        if final or not self._opened:
            webbrowser.open(self.output_path.resolve().as_uri())
            self._opened = True

    def _build_html(self, events: list[PatternEndEvent]) -> str:
        rows = []
        for e in events:
            rows.append(f"""
                <div class="card">
                    <h2>{e.type.name}</h2>
                    <p><b>Queries:</b> {len(e.records)}</p>
                    <p><b>Start Index:</b> {e.records[0].idx}</p>
                    <details>
                        <summary>Show Queries</summary>
                        <pre>{self._format_queries(e)}</pre>
                    </details>
                </div>
            """)

        return f"""
        <html>
        <head>
            <title>Antipattern Dashboard</title>
            <style> 
                body {{
                    font-family: Arial, sans-serif; 
                    background: #f5f5f5;
                    margin: 20px;
                }} 
                .card {{
                    background: white;
                    padding: 15px;
                    margin-bottom: 15px;
                    border-radius: 8px;
                    box-shadow: 0 2px 5px rgba(0,0,0,0.1);
                }}
                h1 {{
                      margin-bottom: 20px;
                }} 
                pre {{
                    background: #eee;
                    padding: 10px;
                    overflow-x: auto; 
                }}
            </style>
        </head>
        <body>
            <h1>Detected Antipatterns</h1>
            <p>Generated at {datetime.now()}</p>
            {''.join(rows)}
        </body>
        </html>
        """

    def _format_queries(self, event: PatternEndEvent) -> str:
        return "\n\n".join(
            f"-- Query {i}\n{r.sql}" for i, r in enumerate(event.records)
        )
