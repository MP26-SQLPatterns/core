from abc import abstractmethod
from typing import ClassVar

import sqlglot
import sqlglot.expressions as expressions
import sqlglot.optimizer

from core.models import PatternEvent
from core.utils import extract_clause_list
from schema.tpch import relationship_keys


class RewrittenQuery(str):
    """A rewritten query string that also carries, for MPP rewrites, the per-original
    projection indices needed to compare result sets against the merged projection."""

    def __new__(cls, sql: str, mpp_projection_indices: list[list[int]] | None = None):
        query = super().__new__(cls, sql)
        query.mpp_projection_indices = mpp_projection_indices
        return query


class Rewriter:
    @abstractmethod
    def rewrite_pattern(self, event: PatternEvent) -> expressions.Expr:
        pass


class LTJRewriter(Rewriter):
    @staticmethod
    def table_names_from_parsed(parsed) -> list[str]:
        return [table.name for table in parsed.find_all(expressions.Table)]

    @staticmethod
    def table_names(query) -> list[str]:
        return LTJRewriter.table_names_from_parsed(sqlglot.parse_one(query))

    @staticmethod
    def match_query(query) -> str:
        table_names = LTJRewriter.table_names_from_parsed(sqlglot.parse_one(query))
        if not table_names:
            raise ValueError
        return table_names[0]

    @staticmethod
    def match_parsed(parsed) -> str:
        table_names = LTJRewriter.table_names_from_parsed(parsed)
        if not table_names:
            raise ValueError
        return table_names[0]

    def keys_from_schema(self, table, join_table) -> tuple[str, str]:
        keys = relationship_keys(table, join_table)
        if keys is None:
            raise ValueError(f"No relationship between {table!r} and {join_table!r}")

        return keys

    def rewrite_pattern(self, event: PatternEvent) -> expressions.Expr:
        initial_record = event.records[0].sql
        second_record = event.records[1].sql
        parsed_initial_record = sqlglot.parse_one(initial_record)
        parsed_second_record = sqlglot.parse_one(second_record)

        join_table_name = self.match_parsed(parsed_initial_record)
        table_name = None
        join_where_key = None
        join_on_key = None
        for candidate_table_name in self.table_names_from_parsed(parsed_second_record):
            keys = relationship_keys(candidate_table_name, join_table_name)
            if keys is not None:
                table_name = candidate_table_name
                join_where_key, join_on_key = keys
                break
        if table_name is None:
            table_name = self.match_parsed(parsed_second_record)
            join_where_key, join_on_key = self.keys_from_schema(table_name, join_table_name)

        def transformer(node: expressions.Expr) -> expressions.Expr:
            if not isinstance(node, expressions.EQ):
                return node

            left = node.this
            right = node.expression

            left_matches_col = isinstance(left, expressions.Column) and left.name == join_where_key

            right_matches_col = isinstance(right, expressions.Column) and right.name == join_where_key

            left_matches_lit = isinstance(left, expressions.Literal)

            right_matches_lit = isinstance(right, expressions.Literal)

            if (left_matches_col and right_matches_lit) or (left_matches_lit and right_matches_col):
                return expressions.Boolean(this=True)

            return node

        transformed = parsed_second_record.transform(transformer)

        # Comma-join plus a WHERE predicate: attaching an explicit JOIN to a
        # comma-separated FROM list binds it to the last table, and an ON clause
        # referencing a sibling table forces DuckDB into a cross product.
        transformed = transformed.join(expressions.Join(this=expressions.to_table(join_table_name)))
        transformed = transformed.where(
            f"{table_name}.{join_where_key} = {join_table_name}.{join_on_key}",
            append=True,
        )

        initial_where = parsed_initial_record.args.get("where")

        if initial_where is not None:
            transformed = transformed.where(initial_where.this, append=True)

        transformed = transformed.group_by(
            expressions.column(join_on_key, table=join_table_name),
            append=True,
        )

        return transformed


class MPPRewriter(Rewriter):
    def rewrite_pattern(self, event: PatternEvent) -> expressions.Expr:
        final_clause_set = set()
        original_projection_lists = []
        for record in event.records:
            projections = extract_clause_list(record.sql, "SELECT")
            original_projection_lists.append(projections)
            final_clause_set.update(projections)

        final_clauses = list(final_clause_set)

        parsed_first_record = sqlglot.parse_one(event.records[0].sql)

        transformed = parsed_first_record.select(*final_clauses, append=False, copy=False)
        transformed.meta["mpp_projection_indices"] = [
            [final_clauses.index(projection) for projection in projections]
            for projections in original_projection_lists
        ]

        return transformed


def _predicate_value(sql: str) -> str | None:
    """Return the literal side of a `column <op> value` predicate (or None for column=column)."""
    parsed_sql = sqlglot.parse_one(sql)
    left, right = parsed_sql.this, parsed_sql.expression
    if isinstance(left, expressions.Column) and not isinstance(right, expressions.Column):
        return right.sql()
    if isinstance(right, expressions.Column) and not isinstance(left, expressions.Column):
        return left.sql()
    return None


def _predicate_name(sql: str) -> str | None:
    """Return the column side of a `column <op> value` predicate (or None for column=column)."""
    parsed_sql = sqlglot.parse_one(sql)
    left, right = parsed_sql.this, parsed_sql.expression
    if isinstance(left, expressions.Column) and not isinstance(right, expressions.Column):
        return left.sql()
    if isinstance(right, expressions.Column) and not isinstance(left, expressions.Column):
        return right.sql()
    return None


def _compare_values(left: str, right: str) -> int:
    """Three-way compare two literal SQL fragments (numeric if possible, else string)."""

    def value(sql):
        expr = sqlglot.parse_one(sql)
        if isinstance(expr, expressions.Cast):
            expr = expr.this
        if isinstance(expr, expressions.Literal) and not expr.is_string:
            return float(expr.this)
        if isinstance(expr, expressions.Literal):
            return expr.this
        return sql

    left_value, right_value = value(left), value(right)
    return (left_value > right_value) - (left_value < right_value)


class MSPRewriter(Rewriter):
    @staticmethod
    def flatten_ands(expr: sqlglot.Expr) -> list[sqlglot.Expr]:
        if isinstance(expr, expressions.And):
            return MSPRewriter.flatten_ands(expr.this) + MSPRewriter.flatten_ands(expr.expression)

        return [expr]

    @staticmethod
    def _range_bounds(where_set) -> tuple:
        """Parse a 2-sided range where-set into (lower, upper, ok). Each bound is
        (value, inclusive); ok is False if the set is not a clean numeric range."""
        ok = len(where_set) == 2
        lower_bound = upper_bound = None
        for clause_sql, kind in where_set:
            if kind == "LT":
                upper_bound = (_predicate_value(clause_sql), False)
            elif kind == "LTE":
                upper_bound = (_predicate_value(clause_sql), True)
            elif kind == "GT":
                lower_bound = (_predicate_value(clause_sql), False)
            elif kind == "GTE":
                lower_bound = (_predicate_value(clause_sql), True)
            else:
                ok = False
        return lower_bound, upper_bound, ok

    @staticmethod
    def _combine_ranges(merged_range, lower_bound, upper_bound) -> tuple:
        """Merge a new [lower, upper] range into merged_range. Returns
        (merged_range, success); success is None when it should stay unchanged."""
        low, high = merged_range
        # attach to upper end, new upper bound
        if _compare_values(high[0], lower_bound[0]) >= 0 and _compare_values(low[0], lower_bound[0]) <= 0:
            if (high[1] or lower_bound[1]) or _compare_values(lower_bound[0], high[0]) < 0:
                return (low, upper_bound), True
            return merged_range, False
        # attach to lower end, new lower bound
        if _compare_values(low[0], upper_bound[0]) <= 0 and _compare_values(high[0], upper_bound[0]) >= 0:
            if (low[1] or upper_bound[1]) or _compare_values(upper_bound[0], low[0]) > 0:
                return (lower_bound, high), True
            return merged_range, False
        # new range is a subset of merged range: leave both range and success unchanged
        if _compare_values(low[0], lower_bound[0]) <= 0 and _compare_values(high[0], upper_bound[0]) >= 0:
            return merged_range, None
        # new range is a superset of merged range
        if _compare_values(low[0], lower_bound[0]) >= 0 and _compare_values(high[0], upper_bound[0]) <= 0:
            return (lower_bound, upper_bound), True
        # same range (up to a GT/GTE inclusivity difference)
        if low[0] == lower_bound[0] and high[0] == upper_bound[0]:
            return (
                (lower_bound[0], lower_bound[1] or low[1]),
                (upper_bound[0], upper_bound[1] or high[1]),
            ), True
        return merged_range, False

    @classmethod
    def _merge_ranges(cls, where_sets) -> tuple:
        """Fold every per-query range into one. Returns (merged_range, merge_success)."""
        merge_success = True
        merged_range: tuple[tuple | None, tuple | None] = (None, None)
        for where_set in where_sets:
            if not merge_success:
                continue
            lower_bound, upper_bound, ok = cls._range_bounds(where_set)
            if not ok:
                merge_success = False
            if not (lower_bound and upper_bound):
                merge_success = False
                continue

            if merged_range[0] is None and merged_range[1] is None:
                merged_range = (lower_bound, upper_bound)
            elif merged_range[0] is None or merged_range[1] is None:
                pass
            else:
                merged_range, result = cls._combine_ranges(merged_range, lower_bound, upper_bound)
                if result is not None:
                    merge_success = result
        return merged_range, merge_success

    @staticmethod
    def _build_range_where(where_sets, merged_range, common_expr):
        name = _predicate_name(next(iter(where_sets[0]))[0])
        lower_expr = (expressions.GTE if merged_range[0][1] else expressions.GT)(
            this=sqlglot.parse_one(name),
            expression=sqlglot.parse_one(merged_range[0][0]),
        )
        upper_expr = (expressions.LTE if merged_range[1][1] else expressions.LT)(
            this=sqlglot.parse_one(name),
            expression=sqlglot.parse_one(merged_range[1][0]),
        )
        range_expr = expressions.and_(lower_expr, upper_expr)
        return expressions.and_(common_expr, range_expr) if common_expr else range_expr

    @staticmethod
    def _build_or_where(where_sets, common_expr):
        or_expr = expressions.or_(
            *[expressions.and_(*(sql for sql, _ in where_set)) for where_set in where_sets if where_set]
        )
        return (
            expressions.and_(common_expr, expressions.Paren(this=or_expr))
            if common_expr and or_expr
            else common_expr or or_expr
        )

    def rewrite_pattern(self, event: PatternEvent) -> expressions.Expr:
        common_clause_set = {
            (entry.sql(), entry.__class__.__name__)
            for entry in self.flatten_ands(sqlglot.parse_one(event.records[0].sql).args["where"].this)
        }
        where_sets: list[set] = []
        for record in event.records:
            where_set = {
                (entry.sql(), entry.__class__.__name__)
                for entry in self.flatten_ands(sqlglot.parse_one(record.sql).args["where"].this)
            }
            where_sets.append(where_set)
            common_clause_set.intersection_update(where_set)

        # remove common clauses from each where set
        for where_set in where_sets:
            where_set.difference_update(common_clause_set)

        merged_range, merge_success = self._merge_ranges(where_sets)

        common_expr = expressions.and_(*(sql for sql, _ in common_clause_set)) if common_clause_set else None

        if merged_range[0] is None or merged_range[1] is None:
            merge_success = False

        if merge_success:
            final_where = self._build_range_where(where_sets, merged_range, common_expr)
        else:
            final_where = self._build_or_where(where_sets, common_expr)

        parsed_first_record = sqlglot.parse_one(event.records[0].sql)
        parsed_first_record.set("where", expressions.Where(this=final_where))

        # If the merged query groups by a column that varied across the originals,
        # qualify that GROUP BY column with its table so the merged query stays valid.
        group = parsed_first_record.args.get("group")
        tables = list(parsed_first_record.find_all(expressions.Table))
        if group is not None and len(tables) == 1:
            varying_column_names = {
                sqlglot.parse_one(name).name
                for where_set in where_sets
                for sql, _ in where_set
                if (name := _predicate_name(sql)) is not None
            }
            table_name = tables[0].alias_or_name
            group.set(
                "expressions",
                [
                    expressions.column(group_expr.name, table=table_name)
                    if isinstance(group_expr, expressions.Column)
                    and not group_expr.table
                    and group_expr.name in varying_column_names
                    else group_expr
                    for group_expr in group.expressions
                ],
            )

        return parsed_first_record


class Rewriters:
    rewriters: ClassVar[dict[str, Rewriter]] = {"LJ": LTJRewriter(), "MPP": MPPRewriter(), "MSP": MSPRewriter()}

    @staticmethod
    def has_nested_select(query: str) -> bool:
        parsed = sqlglot.parse_one(query)
        nested_select_parents = (expressions.Subquery, expressions.Exists, expressions.CTE)
        return any(
            isinstance(node, expressions.Select) and isinstance(node.parent, nested_select_parents)
            for node in parsed.walk()
        )

    def rewrite_event(self, event: PatternEvent) -> RewrittenQuery | None:
        if any(self.has_nested_select(record.sql) for record in event.records):
            return None

        if event.type in self.rewriters:
            rewritten_expr = self.rewriters[event.type].rewrite_pattern(event)
            try:
                rewritten_sql = sqlglot.optimizer.optimize(rewritten_expr).sql()
            except Exception:
                rewritten_sql = rewritten_expr.sql()
            return RewrittenQuery(rewritten_sql, rewritten_expr.meta.get("mpp_projection_indices"))
        return None

    def rewrite(self, events: list[PatternEvent]) -> list[RewrittenQuery | None]:
        return [self.rewrite_event(event) for event in events]
