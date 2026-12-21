"""Only CorporateContractService.stamp_contract writes `orders.contract_id` (spec 2026-12-15 §5.3, §5.5 I3; plan R2).

The order's contract is its kind and money scope for life (§5.1 rules 6-7), read status-free by
`order_snapshot_contract`. A second writer could re-stamp a placed order without the rule that chose the contract.
An AST walk, as tests/unit/test_telegram_reachability_writers_guard.py: reads never trip it. Outside
`stamp_contract` these trip it:
- an `Order(contract_id=)` kwarg or `Order(**fields)`;
- an `<order>.contract_id =` assignment or `setattr(<order>, "contract_id", ...)`;
- a bulk `.update(...)` on an Order query, or `.values(...)` on `update/insert(Order)` or `Order.__table__`;
- `execute(update/insert(Order...), params)`, and `bulk_update_mappings` / `bulk_insert_mappings(Order, ...)`;
- SQL `UPDATE orders … SET contract_id`.
Where the parameters are a literal, only a `contract_id` key (or a `**` spread) trips it; parameters the scan cannot
read (a variable, a comprehension, `dict(x)`) trip it too, so the reviewer looks. Order lines (`item.contract_id`,
rail_pricing.py:223) are a different column and are left alone. Migrations are one-off backfills and are skipped.

What it cannot see, honestly: an attribute write through a name that is not `order` / `*_order` (`o.contract_id = x`),
`setattr` with a computed field name, Order imported under another name or reached through a variable (`model =
Order`, `stmt = update(Order)` executed later), a table object under another name (`orders_table.update()`),
`session.merge` / `bulk_save_objects` of a detached Order, and SQL text built at run time. Review covers those.
"""

import ast
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
FIELD = "contract_id"
SCANNED_TREES = ("business_app", "shared", "telegram_bot", "staff_bot")
SKIPPED_PARTS = frozenset({"migrations", "__pycache__"})
THE_WRITER = Path("business_app/services/corporate_contract_service.py")
THE_FUNCTION = "stamp_contract"
ORDER_VARIABLE = re.compile(r"(?:^|_)order$")
SQL_WRITE = re.compile(r"\bUPDATE\s+orders\b[^;]*?\bSET\b[^;]*?\bcontract_id\s*=(?!=)", re.IGNORECASE | re.DOTALL)


def _name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _is_order(node):
    name = _name(node)
    return bool(name and ORDER_VARIABLE.search(name))


def _key_name(key):
    if isinstance(key, ast.Constant) and isinstance(key.value, str):
        return key.value
    if isinstance(key, ast.Attribute):
        return key.attr
    return None


def _chain(node):
    """`a.b(x).c(y)` → the call and attribute links down to the leftmost name."""
    while True:
        yield node
        if isinstance(node, ast.Attribute):
            node = node.value
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            node = node.func.value
        else:
            return


def _is_order_model(node):
    """`Order` or `Order.__table__`."""
    if isinstance(node, ast.Name):
        return node.id == "Order"
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "__table__"
        and isinstance(node.value, ast.Name)
        and node.value.id == "Order"
    )


def _on_orders_table(call):
    for link in _chain(call.func):
        if _is_order_model(link):
            return True
        if (
            isinstance(link, ast.Call)
            and _name(link.func) in ("query", "update", "insert")
            and link.args
            and _is_order_model(link.args[0])
        ):
            return True
    return False


def _statement_on_orders(node):
    """`update(Order)`, `insert(Order.__table__)`, `update(Order).where(...)`: a statement that writes orders."""
    if not isinstance(node, ast.Call):
        return False
    if _name(node.func) in ("update", "insert") and node.args and _is_order_model(node.args[0]):
        return True
    return _on_orders_table(node)


def _carries_field(node):
    """May this parameter set write contract_id: a literal naming it or spreading `**`, or anything unreadable."""
    if isinstance(node, ast.Dict):
        return any(key is None or _key_name(key) == FIELD for key in node.keys)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return any(_carries_field(item) for item in node.elts)
    if isinstance(node, ast.Call) and _name(node.func) == "dict":
        return bool(node.args) or any(kw.arg in (None, FIELD) for kw in node.keywords)
    return True  # a variable, a comprehension, a call: the scan cannot read its keys


def writes(source: str):
    """Every (line, form) in `source` that writes orders.contract_id."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
            targets = [node.target]
        else:
            targets = []
        for target in targets:
            for leaf in ast.walk(target):
                if isinstance(leaf, ast.Attribute) and leaf.attr == FIELD and _is_order(leaf.value):
                    found.append((node.lineno, ".contract_id ="))
        if isinstance(node, ast.Call):
            name = _name(node.func)
            kwargs = {kw.arg for kw in node.keywords}
            if name == "Order" and (FIELD in kwargs or None in kwargs):
                found.append((node.lineno, "Order(contract_id=)"))
            if name == "values" and _on_orders_table(node):
                if FIELD in kwargs or None in kwargs or any(_carries_field(arg) for arg in node.args):
                    found.append((node.lineno, ".values(contract_id=)"))
            if (
                name == "update"
                and isinstance(
                    node.func, ast.Attribute
                )  # Query.update(params); the bare `update(Order)` is a statement
                and node.args
                and _on_orders_table(node)
                and _carries_field(node.args[0])
            ):
                found.append((node.lineno, ".update({contract_id})"))
            if (
                name == "execute"
                and len(node.args) >= 2
                and _statement_on_orders(node.args[0])
                and _carries_field(node.args[1])
            ):
                found.append((node.lineno, "execute(update(Order), params)"))
            if (
                name in ("bulk_update_mappings", "bulk_insert_mappings")
                and node.args
                and _is_order_model(node.args[0])
                and (len(node.args) < 2 or _carries_field(node.args[1]))
            ):
                found.append((node.lineno, f"{name}(Order)"))
            if (
                name == "setattr"
                and len(node.args) >= 2
                and _is_order(node.args[0])
                and _key_name(node.args[1]) == FIELD
            ):
                found.append((node.lineno, "setattr(contract_id)"))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and SQL_WRITE.search(node.value):
            found.append((node.lineno, "SQL SET"))
    return found


def _writer_lines():
    tree = ast.parse((ROOT / THE_WRITER).read_text(encoding="utf-8"))
    [function] = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == THE_FUNCTION]
    return range(function.lineno, function.end_lineno + 1)


def _scanned_files():
    for tree in SCANNED_TREES:
        for path in sorted((ROOT / tree).rglob("*.py")):
            relative = path.relative_to(ROOT)
            if SKIPPED_PARTS & set(relative.parts):
                continue
            yield relative, path


def test_only_stamp_contract_writes_the_orders_contract():
    allowed = _writer_lines()
    offenders = [
        (str(relative), line, form)
        for relative, path in _scanned_files()
        for line, form in writes(path.read_text(encoding="utf-8"))
        if not (relative == THE_WRITER and line in allowed)
    ]

    assert (
        offenders == []
    ), f"Write orders.contract_id through CorporateContractService.stamp_contract (I3): {offenders}"


def test_stamp_contract_is_where_the_write_is():
    allowed = _writer_lines()
    found = writes((ROOT / THE_WRITER).read_text(encoding="utf-8"))
    assert [line for line, _ in found if line in allowed], "the scan sees no write inside stamp_contract"


@pytest.mark.parametrize(
    "snippet",
    [
        "order.contract_id = 5",
        "self.order.contract_id = None",
        "new_order.contract_id = contract.id",
        "Order(user_id=1, contract_id=2)",
        "Order.query.filter(x).update({'contract_id': None})",
        "Order.query.filter(x).update({Order.contract_id: None})",
        "db.session.query(Order).filter(x).update({'contract_id': None})",
        "update(Order).values(contract_id=None)",
        "update(Order.__table__).values(contract_id=None)",
        "db.session.execute(update(Order.__table__).where(x).values(contract_id=None))",
        "Order.__table__.update().values(contract_id=None)",
        "insert(Order).values(**fields)",
        "update(Order).values({'contract_id': None})",
        "db.session.execute(update(Order), [{'id': i, 'contract_id': c}])",
        "db.session.execute(update(Order).where(x), {'contract_id': None})",
        "db.session.execute(update(Order), changes)",
        "db.session.bulk_update_mappings(Order, [{'id': i, 'contract_id': c}])",
        "db.session.bulk_insert_mappings(Order, rows)",
        "Order.query.filter(x).update(dict(contract_id=None))",
        "Order.query.filter(x).update(changes)",
        "Order.query.filter(x).update({**changes})",
        "db.session.query(Order).filter(x).update({k: v for k, v in changes.items()})",
        "Order(**fields)",
        "setattr(order, 'contract_id', 3)",
        "QUERY = 'UPDATE orders SET contract_id = 4 WHERE id = 1'",
    ],
)
def test_the_scan_sees_every_way_to_write(snippet):
    assert writes(snippet), snippet


@pytest.mark.parametrize(
    "snippet",
    [
        "item.contract_id = 7",
        "order_item.contract_id = 7",
        "OrderItem(order_id=1, contract_id=2)",
        "ledger.contract_id = 3",
        "CorporateContractAddress(contract_id=1, address_id=2)",
        "update(OrderItem).values(contract_id=None)",
        "OrderItem.query.filter(OrderItem.order_id == Order.id).update({'contract_id': None})",
        "x = order.contract_id",
        "Order.query.filter(Order.contract_id == 1)",
        "Q = 'UPDATE order_items SET contract_id = 1'",
        "Q = 'SELECT contract_id FROM orders'",
        "Order.query.filter(x).update({Order.status: 'cancelled'}, synchronize_session=False)",
        "Order.query.filter(x).update(dict(status='cancelled'))",
        "update(Order).values(status='cancelled')",
        "db.session.execute(update(Order).values(status='cancelled'))",
        "db.session.execute(update(Order), [{'id': i, 'status': s}])",
        "db.session.execute(update(OrderItem), [{'id': i, 'contract_id': c}])",
        "db.session.bulk_update_mappings(Order, [{'id': i, 'status': s}])",
        "db.session.bulk_update_mappings(OrderItem, rows)",
        "order_data.update(metadata)",
        "Order(user_id=1, status='pending')",
    ],
)
def test_the_scan_ignores_other_tables_and_reads(snippet):
    assert writes(snippet) == []
