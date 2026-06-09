import sqlglot
from sqlglot import Expr, expressions

import core.detect.simple_detector.simple_detector as simple_detector
from core.detect.simple_detector.simple_detector import SimpleDetector

from core.models import (
    LogRecord,
    PatternEvent,
    PatternType,
    PatternEndEvent,
)
import re
from datetime import datetime
import logging

# REGEX

class NotMergingSelectionPredicatesGlotBucket(simple_detector.Bucket):
    def __init__(self) -> None:
        super().__init__()
        self.parsed_base = None

    def matches(self, query: LogRecord):
        if not self.entries:
            parsed = sqlglot.parse_one(query.sql)
            if not "where" in parsed.args:
                return False
            self.add(query)
            self.parsed_base = parsed
            return True

        # selection predicates need identical
        base = self.entries[-1].sql
        current_query = query.sql

        parsed_curent_query = sqlglot.parse_one(current_query)

        if not "where" in parsed_curent_query.args:
            return False

        current_set = self.to_selection_set(parsed_curent_query)
        base_set = self.to_selection_set(self.parsed_base)

        difference = current_set.symmetric_difference(base_set)

        if len(difference) > 0:
            return False
        
        if self.mask_where(parsed_curent_query) != self.mask_where(self.parsed_base):
            return False
        
        return True
    

    def to_selection_set(self, parsed_query):
        flat = self.flatten_ands(self.mask_literals(parsed_query.args["where"].this))
        return set(flat)

    def flatten_ands(self, node: Expr) -> list[Expr]:
        """Return all predicates joined by AND as a flat list."""
        if isinstance(node, expressions.And):
            return self.flatten_ands(node.this) + self.flatten_ands(node.expression)

        return [node]

    def mask_literals(self, node: Expr) -> Expr:
        """Return a copy of node with all literal values replaced."""
        return node.transform(
            lambda current: (
                expressions.Placeholder(this="LITERAL")
                if isinstance(current, expressions.Literal)
                else current
            ),
            copy=True,
        )
    
    def mask_where(self, node: Expr) -> Expr:
        masked = node.copy()

        for current in masked.walk():
            if "where" in current.arg_types:
                current.set("where", None)

        return masked


class NotMergingSelectionPredicatesGlotDetector(SimpleDetector):
    BUCKET_CLASS = NotMergingSelectionPredicatesGlotBucket
    PATTERN_TYPE = PatternType.NotMergingSelectionPredicates
    MINIMUM_PATTERN_LEN = 4
    DETECTION_THRESHOLD = 5
