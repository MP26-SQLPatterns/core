# tpch.py

from dataclasses import dataclass

# ----------------------------

# Core schema primitives

# ----------------------------


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    primary_key: bool = False
    foreign_key: str | None = None  # format: "table.column"


@dataclass(frozen=True)
class Table:
    name: str
    rows: int
    columns: dict[str, Column]


@dataclass(frozen=True)
class Relationship:
    source: str  # "table.column"
    target: str  # "table.column"


# ----------------------------

# Tables

# ----------------------------

REGION = Table(
    name="region",
    rows=5,
    columns={
        "r_regionkey": Column("r_regionkey", "int", primary_key=True),
        "r_name": Column("r_name", "string"),
        "r_comment": Column("r_comment", "string"),
    },
)

NATION = Table(
    name="nation",
    rows=25,
    columns={
        "n_nationkey": Column("n_nationkey", "int", primary_key=True),
        "n_name": Column("n_name", "string"),
        "n_regionkey": Column("n_regionkey", "int", foreign_key="region.r_regionkey"),
        "n_comment": Column("n_comment", "string"),
    },
)

SUPPLIER = Table(
    name="supplier",
    rows=10000,
    columns={
        "s_suppkey": Column("s_suppkey", "int", primary_key=True),
        "s_name": Column("s_name", "string"),
        "s_address": Column("s_address", "string"),
        "s_nationkey": Column("s_nationkey", "int", foreign_key="nation.n_nationkey"),
        "s_phone": Column("s_phone", "string"),
        "s_acctbal": Column("s_acctbal", "float"),
        "s_comment": Column("s_comment", "string"),
    },
)

CUSTOMER = Table(
    name="customer",
    rows=150000,
    columns={
        "c_custkey": Column("c_custkey", "int", primary_key=True),
        "c_name": Column("c_name", "string"),
        "c_address": Column("c_address", "string"),
        "c_nationkey": Column("c_nationkey", "int", foreign_key="nation.n_nationkey"),
        "c_phone": Column("c_phone", "string"),
        "c_acctbal": Column("c_acctbal", "float"),
        "c_mktsegment": Column("c_mktsegment", "string"),
        "c_comment": Column("c_comment", "string"),
    },
)

PART = Table(
    name="part",
    rows=200000,
    columns={
        "p_partkey": Column("p_partkey", "int", primary_key=True),
        "p_name": Column("p_name", "string"),
        "p_mfgr": Column("p_mfgr", "string"),
        "p_brand": Column("p_brand", "string"),
        "p_type": Column("p_type", "string"),
        "p_size": Column("p_size", "int"),
        "p_container": Column("p_container", "string"),
        "p_retailprice": Column("p_retailprice", "float"),
        "p_comment": Column("p_comment", "string"),
    },
)

PARTSUPP = Table(
    name="partsupp",
    rows=800000,
    columns={
        "ps_partkey": Column("ps_partkey", "int", primary_key=True, foreign_key="part.p_partkey"),
        "ps_suppkey": Column("ps_suppkey", "int", primary_key=True, foreign_key="supplier.s_suppkey"),
        "ps_availqty": Column("ps_availqty", "int"),
        "ps_supplycost": Column("ps_supplycost", "float"),
        "ps_comment": Column("ps_comment", "string"),
    },
)

ORDERS = Table(
    name="orders",
    rows=1500000,
    columns={
        "o_orderkey": Column("o_orderkey", "int", primary_key=True),
        "o_custkey": Column("o_custkey", "int", foreign_key="customer.c_custkey"),
        "o_orderstatus": Column("o_orderstatus", "string"),
        "o_totalprice": Column("o_totalprice", "float"),
        "o_orderdate": Column("o_orderdate", "date"),
        "o_orderpriority": Column("o_orderpriority", "string"),
        "o_clerk": Column("o_clerk", "string"),
        "o_shippriority": Column("o_shippriority", "int"),
        "o_comment": Column("o_comment", "string"),
    },
)

LINEITEM = Table(
    name="lineitem",
    rows=6000000,
    columns={
        "l_orderkey": Column("l_orderkey", "int", primary_key=True, foreign_key="orders.o_orderkey"),
        "l_partkey": Column("l_partkey", "int", foreign_key="part.p_partkey"),
        "l_suppkey": Column("l_suppkey", "int", foreign_key="supplier.s_suppkey"),
        "l_linenumber": Column("l_linenumber", "int", primary_key=True),
        "l_quantity": Column("l_quantity", "float"),
        "l_extendedprice": Column("l_extendedprice", "float"),
        "l_discount": Column("l_discount", "float"),
        "l_tax": Column("l_tax", "float"),
        "l_returnflag": Column("l_returnflag", "string"),
        "l_linestatus": Column("l_linestatus", "string"),
        "l_shipdate": Column("l_shipdate", "date"),
        "l_commitdate": Column("l_commitdate", "date"),
        "l_receiptdate": Column("l_receiptdate", "date"),
        "l_shipinstruct": Column("l_shipinstruct", "string"),
        "l_shipmode": Column("l_shipmode", "string"),
        "l_comment": Column("l_comment", "string"),
    },
)

# ----------------------------

# Registry

# ----------------------------

SCHEMA: dict[str, Table] = {
    "region": REGION,
    "nation": NATION,
    "supplier": SUPPLIER,
    "customer": CUSTOMER,
    "part": PART,
    "partsupp": PARTSUPP,
    "orders": ORDERS,
    "lineitem": LINEITEM,
}

# ----------------------------

# Relationships (explicit graph)

# ----------------------------

RELATIONSHIPS: list[Relationship] = [
    Relationship("n_regionkey", "r_regionkey"),
    Relationship("s_nationkey", "n_nationkey"),
    Relationship("c_nationkey", "n_nationkey"),
    Relationship("ps_partkey", "p_partkey"),
    Relationship("ps_suppkey", "s_suppkey"),
    Relationship("o_custkey", "c_custkey"),
    Relationship("l_orderkey", "o_orderkey"),
    Relationship("l_partkey", "p_partkey"),
    Relationship("l_suppkey", "s_suppkey"),
]

# ----------------------------

# Helpers

# ----------------------------


def get_table(name: str) -> Table:
    return SCHEMA[name]


def foreign_keys():
    return [
        (t.name + "." + col.name, col.foreign_key)
        for t in SCHEMA.values()
        for col in t.columns.values()
        if col.foreign_key
    ]


def relationship_keys(table_a: str, table_b: str) -> tuple[str, str] | None:
    """Return (foreign_key, primary_key) column names for a relationship between two tables."""
    tables = {table_a, table_b}

    for table in (get_table(table_a), get_table(table_b)):
        for column in table.columns.values():
            if not column.foreign_key:
                continue

            referenced_table, referenced_column = column.foreign_key.split(".", maxsplit=1)
            if {table.name, referenced_table} == tables:
                return column.name, referenced_column

    return None
