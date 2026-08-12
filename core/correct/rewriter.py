from abc import abstractmethod

import sqlglot
import sqlglot.expressions as expressions
import sqlglot.optimizer

from core.detect.simple_detector import simple_detector
from core.models import PatternEvent
from schema.tpch import relationship_keys


class RewrittenQuery(str):
    def __new__(
        cls,
        sql: str,
        mpp_projection_indices: list[list[int]] | None = None,
    ):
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

        print(repr(parsed_second_record))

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
            projections = simple_detector.extract_clause_list(record.sql, "SELECT")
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


class MSPRewriter(Rewriter):
    @staticmethod
    def flatten_ands(expr: sqlglot.Expr) -> list[sqlglot.Expr]:
        if isinstance(expr, expressions.And):
            return MSPRewriter.flatten_ands(expr.this) + MSPRewriter.flatten_ands(expr.expression)

        return [expr]

    def rewrite_pattern(self, event: PatternEvent) -> expressions.Expr:
        common_clause_set = set(
            (entry.sql(), entry.__class__.__name__)
            for entry in MSPRewriter.flatten_ands(sqlglot.parse_one(event.records[0].sql).args["where"].this)
        )
        where_sets: list[set] = []
        for record in event.records:
            where_set = set(
                (entry.sql(), entry.__class__.__name__)
                for entry in MSPRewriter.flatten_ands(sqlglot.parse_one(record.sql).args["where"].this)
            )
            where_sets.append(where_set)
            common_clause_set.intersection_update(where_set)

        # remove common clauses from where set
        for where_set in where_sets:
            where_set.difference_update(common_clause_set)

        def extract_value(sql):
            parsed_sql = sqlglot.parse_one(sql)
            left = parsed_sql.this
            right = parsed_sql.expression
            # column = value
            if isinstance(left, expressions.Column) and not isinstance(right, expressions.Column):
                return right.sql()

            # value = column
            if isinstance(right, expressions.Column) and not isinstance(left, expressions.Column):
                return left.sql()

            # column = column, e.g. join predicate
            return None

        def extract_name(sql):
            parsed_sql = sqlglot.parse_one(sql)
            left = parsed_sql.this
            right = parsed_sql.expression
            # column = value
            if isinstance(left, expressions.Column) and not isinstance(right, expressions.Column):
                return left.sql()

            # value = column
            if isinstance(right, expressions.Column) and not isinstance(left, expressions.Column):
                return right.sql()

            # column = column, e.g. join predicate
            return None

        def compare_values(left, right):
            def value(sql):
                expr = sqlglot.parse_one(sql)
                if isinstance(expr, expressions.Cast):
                    expr = expr.this
                if isinstance(expr, expressions.Literal) and not expr.is_string:
                    return float(expr.this)
                if isinstance(expr, expressions.Literal):
                    return expr.this
                return sql

            left_value = value(left)
            right_value = value(right)
            return (left_value > right_value) - (left_value < right_value)

        merge_success = True
        merged_range: tuple[tuple | None, tuple | None] = (None, None)
        for where_set in where_sets:
            if merge_success:
                if len(where_set) != 2:
                    merge_success = False
                lower_bound = None
                upper_bound = None
                # simple range merge
                for entry in where_set:
                    if entry[1] == "LT":
                        upper_bound = (extract_value(entry[0]), False)
                    elif entry[1] == "LTE":
                        upper_bound = (extract_value(entry[0]), True)
                    elif entry[1] == "GT":
                        lower_bound = (extract_value(entry[0]), False)
                    elif entry[1] == "GTE":
                        lower_bound = (extract_value(entry[0]), True)
                    else:
                        merge_success = False

                if lower_bound and upper_bound:
                    if merged_range[0] == None and merged_range[1] == None:
                        merged_range = (lower_bound, upper_bound)
                    elif merged_range[0] == None or merged_range[1] == None:
                        pass
                    else:
                        # attach to upper end, new upper bound
                        if (
                            compare_values(merged_range[1][0], lower_bound[0]) >= 0
                            and compare_values(merged_range[0][0], lower_bound[0]) <= 0
                        ):
                            if (merged_range[1][1] or lower_bound[1]) or (
                                compare_values(lower_bound[0], merged_range[1][0]) < 0
                            ):
                                merged_range = (merged_range[0], upper_bound)
                                merge_success = True
                            else:
                                merge_success = False
                        # attach to lower end, new lower bound
                        elif (
                            compare_values(merged_range[0][0], upper_bound[0]) <= 0
                            and compare_values(merged_range[1][0], upper_bound[0]) >= 0
                        ):
                            if (merged_range[0][1] or upper_bound[1]) or (
                                compare_values(upper_bound[0], merged_range[0][0]) > 0
                            ):
                                merged_range = (lower_bound, merged_range[1])
                                merge_success = True
                            else:
                                merge_success = False
                        # new range is subset of merged range
                        elif (
                            compare_values(merged_range[0][0], lower_bound[0]) <= 0
                            and compare_values(merged_range[1][0], upper_bound[0]) >= 0
                        ):
                            pass

                        # new range is superset of merged range
                        elif (
                            compare_values(merged_range[0][0], lower_bound[0]) >= 0
                            and compare_values(merged_range[1][0], upper_bound[0]) <= 0
                        ):
                            merged_range = (lower_bound, upper_bound)
                            pass
                            merge_success = True
                        # same ranges (account for GT/GTE difference)
                        elif merged_range[0][0] == lower_bound[0] and merged_range[1][0] == upper_bound[0]:
                            merged_range = (
                                (lower_bound[0], lower_bound[1] or merged_range[0][1]),
                                (upper_bound[0], upper_bound[1] or merged_range[1][1]),
                            )
                            merge_success = True
                        else:
                            merge_success = False

                else:
                    merge_success = False

        common_expr = expressions.and_(*(sql for sql, _ in common_clause_set)) if common_clause_set else None

        if merged_range[0] is None or merged_range[1] is None:
            merge_success = False

        if merge_success:
            name = extract_name(next(iter(where_sets[0]))[0])
            lower_expr = (expressions.GTE if merged_range[0][1] else expressions.GT)(
                this=sqlglot.parse_one(name),
                expression=sqlglot.parse_one(merged_range[0][0]),
            )

            upper_expr = (expressions.LTE if merged_range[1][1] else expressions.LT)(
                this=sqlglot.parse_one(name),
                expression=sqlglot.parse_one(merged_range[1][0]),
            )
            range_expr = expressions.and_(lower_expr, upper_expr)
            final_where = expressions.and_(common_expr, range_expr) if common_expr else range_expr
        else:
            # or merge
            or_expr = expressions.or_(
                *[expressions.and_(*(sql for sql, _ in where_set)) for where_set in where_sets if where_set]
            )

            final_where = (
                expressions.and_(common_expr, expressions.Paren(this=or_expr))
                if common_expr and or_expr
                else common_expr or or_expr
            )

        parsed_first_record = sqlglot.parse_one(event.records[0].sql)
        parsed_first_record.set("where", expressions.Where(this=final_where))

        group = parsed_first_record.args.get("group")
        tables = list(parsed_first_record.find_all(expressions.Table))
        if group is not None and len(tables) == 1:
            varying_column_names = {
                sqlglot.parse_one(name).name
                for where_set in where_sets
                for sql, _ in where_set
                if (name := extract_name(sql)) is not None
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
    rewriters = {"LJ": LTJRewriter(), "MPP": MPPRewriter(), "MSP": MSPRewriter()}

    @staticmethod
    def has_nested_select(query: str) -> bool:
        parsed = sqlglot.parse_one(query)
        nested_select_parents = (expressions.Subquery, expressions.Exists, expressions.CTE)
        return any(
            isinstance(node, expressions.Select) and isinstance(node.parent, nested_select_parents)
            for node in parsed.walk()
        )

    def rewrite_event(self, event: PatternEvent) -> str | None:
        if any(self.has_nested_select(record.sql) for record in event.records):
            return None

        if event.type in self.rewriters:
            rewritten_expr = self.rewriters[event.type].rewrite_pattern(event)
            try:
                rewritten_sql = sqlglot.optimizer.optimize(rewritten_expr).sql()
            except Exception:
                rewritten_sql = rewritten_expr.sql()
            return RewrittenQuery(
                rewritten_sql,
                rewritten_expr.meta.get("mpp_projection_indices"),
            )
        return None

    def rewrite(self, events: list[PatternEvent]) -> list[str | None]:
        return [self.rewrite_event(event) for event in events]
