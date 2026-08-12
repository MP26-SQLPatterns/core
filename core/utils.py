import math
import re

# ── SQL literal masking ─────────────────────────────────────────────────────

# Matches SQL literals: quoted strings, hex, and numbers. Shared by the
# fingerprinting in pattern_storage and the highlighting in the dashboard.
LITERAL_RE = re.compile(
    r"'[^']*'"
    r"|\b0x[0-9a-fA-F]+\b"
    r"|\b\d+(?:\.\d+)?\b",
    re.IGNORECASE,
)


def mask_sql(sql: str) -> str:
    """Replace all literal values in a SQL string with '?' placeholders."""
    return LITERAL_RE.sub("?", sql)


# ── Clause extraction ───────────────────────────────────────────────────────
# Lightweight clause parsing shared by the detectors and the rewriters. Assumes
# a simple (non-nested) SQL structure.

CLAUSE_BOUNDARY = (
    r"\bWHERE\b|\bGROUP\s*BY\b|\bHAVING\b|\bORDER\s*BY\b|\bLIMIT\b|\bOFFSET\b|\bUNION\b|\bEXCEPT\b|\bINTERSECT\b"
)

SELECT_REGEX = re.compile(
    r"\bSELECT\b\s*(?:DISTINCT\s+)?(?P<select>.*?)(?=\bFROM\b)",
    flags=re.IGNORECASE | re.DOTALL,
)

FROM_REGEX = re.compile(
    r"\bFROM\b\s*(?P<from>.*?)(?=" + CLAUSE_BOUNDARY + r"|\Z)",
    flags=re.IGNORECASE | re.DOTALL,
)

WHERE_REGEX = re.compile(
    r"\bWHERE\b\s+(?P<where>.*?)(?=" + CLAUSE_BOUNDARY + r"|\Z)",
    flags=re.IGNORECASE | re.DOTALL,
)

GROUP_BY_REGEX = re.compile(
    r"\bGROUP\s*BY\b\s+(?P<group_by>.*?)(?=" + CLAUSE_BOUNDARY + r"|\Z)",
    flags=re.IGNORECASE | re.DOTALL,
)

HAVING_REGEX = re.compile(
    r"\bHAVING\b\s+(?P<having>.*?)(?=" + CLAUSE_BOUNDARY + r"|\Z)",
    flags=re.IGNORECASE | re.DOTALL,
)

ORDER_BY_REGEX = re.compile(
    r"\bORDER\s*BY\b\s+(?P<order_by>.*?)(?=" + CLAUSE_BOUNDARY + r"|\Z)",
    flags=re.IGNORECASE | re.DOTALL,
)

CLAUSE_CONFIG = {
    "SELECT": {"regex": SELECT_REGEX, "group": "select", "split": r"\s*,\s*"},
    "FROM": {"regex": FROM_REGEX, "group": None, "split": r"\s*,\s*"},
    "WHERE": {"regex": WHERE_REGEX, "group": 1, "split": r"\b(?:AND|OR)\b"},
    "GROUP BY": {"regex": GROUP_BY_REGEX, "group": 1, "split": r"\s*,\s*"},
    "HAVING": {"regex": HAVING_REGEX, "group": 1, "split": r"\b(?:AND|OR)\b"},
    "ORDER BY": {"regex": ORDER_BY_REGEX, "group": 1, "split": r"\s*,\s*"},
}


def extract_clause_list(query: str, clause: str) -> list[str]:
    """Match a query against a clause regex and return the clause parts in order."""
    config = CLAUSE_CONFIG[clause]
    match = config["regex"].search(query)

    if not match:
        return []

    if config.get("group") is None:
        content = match.group(0)
    else:
        content = match.group(config["group"])
    parts = re.split(config["split"], content.strip(), flags=re.IGNORECASE)
    return [part.strip() for part in parts if part.strip()]


def extract_clause_set(query: str, clause: str) -> set[str]:
    """Match a query against a clause regex and return the clause parts as a set."""
    return set(extract_clause_list(query, clause))


# ── Math ────────────────────────────────────────────────────────────────────


def geometric_mean(values: list[float]) -> float:
    """Geometric mean of positive values. Ratios (e.g. speedups) must be
    averaged in log space, which is what this does."""
    return math.exp(sum(math.log(v) for v in values) / len(values))
