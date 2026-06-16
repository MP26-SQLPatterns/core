
import re

import sqlglot
import sqlglot.expressions as expressions

from core.models import PatternEvent
from schema.tpch import relationship_keys


class Rewriter:
    def rewrite(self, event: PatternEvent) -> str:
        raise NotImplementedError


class LTJRewriter(Rewriter):
    TABLE_NAME_REGEX = pattern = re.compile(r"(?is)^(.*?)\bFROM\s+([A-Za-z_][A-Za-z0-9_.$]*)(.*?\bWHERE\b.*)$")

    @staticmethod
    def match_query(query):
        match = LTJRewriter.TABLE_NAME_REGEX.search(query)
        if not match:
            raise ValueError
        return match.group(1), match.group(2), match.group(3)

    def keys_from_schema(self, table, join_table) -> tuple[str, str]:
        keys = relationship_keys(table, join_table)
        if keys is None:
            raise ValueError(f"No relationship between {table!r} and {join_table!r}")

        return keys

    def rewrite(self, event: PatternEvent) -> str:
        initial_record = event.records[0].sql
        second_record = event.records[1].sql

        _, join_table_name, _ = self.match_query(initial_record)
        _, table_name, _ = self.match_query(second_record)

        join_where_key, join_on_key = self.keys_from_schema(table_name, join_table_name)

        parsed_second_record = sqlglot.parse_one(second_record)
        def transformer(node: expressions.Expr) -> expressions.Expr:
            if not isinstance(node, expressions.EQ):
                return node

            left = node.this
            right = node.expression

            left_matches_col = (
                isinstance(left, expressions.Column)
                and left.name == join_where_key
            )

            right_matches_col = (
                isinstance(right, expressions.Column)
                and right.name == join_where_key
            )

            left_matches_lit = (
                isinstance(left, expressions.Literal)
            )

            right_matches_lit = (
                isinstance(right, expressions.Literal)
            )

            if (left_matches_col and right_matches_lit) or (left_matches_lit and right_matches_col):
                return expressions.Boolean(this=True)

            return node

        transformed = parsed_second_record.transform(transformer)

        transformed = transformed.join(
            join_table_name,
            on=f"{table_name}.{join_where_key}={join_table_name}.{join_on_key}",
        )

        parsed_first_record = sqlglot.parse_one(initial_record)

        transformed = transformed.where(parsed_first_record.args["where"].this, append=True)

        return transformed.sql()
