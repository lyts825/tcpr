"""Independent, deterministic fixtures and Oracle for TCPR quality evaluation.

This module deliberately does not import ``tcpr.validator``, ``tcpr.index``,
``tcpr.engine`` or ``tcpr.optimizer``.  The Oracle evaluates the canonical
attribute dictionaries directly using its own Kleene three-valued logic.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import random
from typing import Any, Iterable, Mapping


SEED = 20260817
PRODUCT_COUNT = 10_000
AUDIT_QUERY_COUNT = 48
PRESSURE_QUERY_COUNT = 200
K_VALUES = (1, 3, 5, 10, 20)


class OracleTruth:
    TRUE = "TRUE"
    FALSE = "FALSE"
    UNKNOWN = "UNKNOWN"

    @classmethod
    def and_(cls, left: str, right: str) -> str:
        if cls.FALSE in (left, right):
            return cls.FALSE
        if cls.UNKNOWN in (left, right):
            return cls.UNKNOWN
        return cls.TRUE

    @classmethod
    def or_(cls, left: str, right: str) -> str:
        if cls.TRUE in (left, right):
            return cls.TRUE
        if cls.UNKNOWN in (left, right):
            return cls.UNKNOWN
        return cls.FALSE

    @classmethod
    def not_(cls, value: str) -> str:
        return {cls.TRUE: cls.FALSE, cls.FALSE: cls.TRUE,
                cls.UNKNOWN: cls.UNKNOWN}[value]


@dataclass(frozen=True)
class EvalQuery:
    query_id: str
    family: str
    hard: tuple[dict[str, Any], ...]
    soft: tuple[dict[str, Any], ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.query_id,
            "family": self.family,
            "hard": list(self.hard),
            "soft": list(self.soft),
        }


def _jsonable(value: Any) -> Any:
    if isinstance(value, (set, frozenset)):
        return sorted((_jsonable(item) for item in value), key=lambda item: repr(item))
    if isinstance(value, tuple):
        return [_jsonable(item) for item in value]
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    return value


def stable_json(value: Any) -> str:
    return json.dumps(_jsonable(value), ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def sha256_json(value: Any) -> str:
    return hashlib.sha256(stable_json(value).encode("utf-8")).hexdigest().upper()


def product_payload(products: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [{"id": str(product["id"]), "attrs": _jsonable(product["attrs"])}
            for product in products]


def query_payload(queries: Iterable[EvalQuery]) -> list[dict[str, Any]]:
    return [query.as_dict() for query in queries]


def _attrs(*, price: int | None = None, ram: int | None = None,
           storage: int | None = None, gpu: str | None = None,
           brand: str | None = None, color: str | None = None,
           features: Iterable[str] | None = None, os: str | None = None,
           missing: Iterable[str] = ()) -> dict[str, Any]:
    values: dict[str, Any] = {
        "price_cny": price,
        "ram_mb": ram * 1024 if ram is not None else None,
        "storage_gb": storage,
        "gpu": gpu,
        "brand": brand,
        "color": color,
        "features": frozenset(features or ()),
        "os": os,
    }
    for key in missing:
        values.pop(key, None)
    return {key: value for key, value in values.items() if value is not None}


def _anchor_products() -> list[dict[str, Any]]:
    """Return 32 deliberately chosen boundary and missing-value products."""
    specs = [
        dict(price=4000, ram=16, storage=512, gpu="rtx4060", brand="lenovo", color="black", features=("thunderbolt",), os="windows"),
        dict(price=8000, ram=32, storage=1024, gpu="rtx4070", brand="dell", color="white", features=("fingerprint",), os="windows"),
        dict(price=8001, ram=32, storage=1024, gpu="rtx4070", brand="lenovo", color="black", features=("thunderbolt", "fingerprint"), os="windows"),
        dict(price=12000, ram=64, storage=2048, gpu="rtx4070", brand="dell", color="black", features=(), os="windows"),
        dict(price=6999, ram=32, storage=512, gpu="rtx4060", brand="lenovo", color="white", features=("backlit_keyboard",), os="windows"),
        dict(price=7999, ram=32, storage=512, gpu="rtx4060", brand="dell", color="black", features=("thunderbolt",), os="windows"),
        dict(price=9000, ram=16, storage=1024, gpu="integrated", brand="lenovo", color="white", features=(), os="windows"),
        dict(price=10000, ram=64, storage=1024, gpu="integrated", brand="dell", color="black", features=("fingerprint",), os="windows"),
        dict(price=5000, ram=32, storage=512, brand="lenovo", color="black", features=("thunderbolt",), os="windows", missing=("gpu",)),
        dict(price=6000, storage=1024, gpu="rtx4060", brand="dell", color="white", features=(), os="windows", missing=("ram_mb",)),
        dict(price=7000, ram=32, gpu="rtx4070", brand="lenovo", color="black", features=("thunderbolt",), os="windows", missing=("storage_gb",)),
        dict(ram=16, storage=512, gpu="rtx4060", brand="dell", color="white", features=(), os="windows", missing=("price_cny",)),
        dict(price=7500, ram=32, storage=512, gpu="rtx4060", brand="lenovo", color="black", os="windows", missing=("features",)),
        dict(price=8500, ram=64, storage=2048, gpu="rtx4070", brand="dell", color="white", features=("thunderbolt",), missing=("os",)),
        dict(price=9500, ram=32, storage=1024, gpu="rtx4060", color="black", features=(), os="windows", missing=("brand",)),
        dict(price=10500, ram=16, storage=512, gpu="integrated", brand="lenovo", features=("fingerprint",), os="linux", missing=("color",)),
        dict(price=11000, ram=128, storage=2048, gpu="rtx4070", brand="lenovo", color="black", features=("thunderbolt", "fingerprint"), os="linux"),
        dict(price=4500, ram=16, storage=512, gpu="rtx4060", brand="dell", color="white", features=("backlit_keyboard",), os="windows"),
        dict(price=5500, ram=32, storage=1024, gpu="rtx4070", brand="lenovo", color="black", features=(), os="windows"),
        dict(price=6500, ram=64, storage=1024, gpu="rtx4060", brand="dell", color="white", features=("thunderbolt",), os="windows"),
        dict(price=7200, ram=16, storage=2048, gpu="integrated", brand="lenovo", color="black", features=("fingerprint",), os="windows"),
        dict(price=8200, ram=32, storage=512, gpu="rtx4070", brand="dell", color="white", features=("thunderbolt", "fingerprint"), os="windows"),
        dict(price=8800, ram=64, storage=2048, gpu="rtx4060", brand="lenovo", color="black", features=(), os="linux"),
        dict(price=9800, ram=128, storage=1024, gpu="rtx4070", brand="dell", color="white", features=("backlit_keyboard",), os="windows"),
        dict(price=11500, ram=16, storage=512, gpu="integrated", brand="lenovo", color="black", features=("thunderbolt",), os="linux"),
        dict(price=3999, ram=32, storage=512, gpu="rtx4060", brand="dell", color="white", features=(), os="windows"),
        dict(price=12500, ram=64, storage=4096, gpu="rtx4070", brand="lenovo", color="black", features=("thunderbolt",), os="windows"),
        dict(price=7998, ram=32, storage=1024, gpu="rtx4060", brand="dell", color="white", features=("fingerprint",), os="windows"),
        dict(price=8002, ram=32, storage=1024, gpu="rtx4070", brand="lenovo", color="black", features=("thunderbolt",), os="windows"),
        dict(price=7001, ram=64, storage=512, gpu="rtx4060", brand="dell", color="white", features=("thunderbolt", "fingerprint"), os="windows"),
        dict(price=8999, ram=16, storage=1024, gpu="integrated", brand="lenovo", color="black", features=(), os="windows"),
        dict(price=10001, ram=64, storage=2048, gpu="rtx4070", brand="dell", color="white", features=("backlit_keyboard",), os="linux"),
    ]
    products: list[dict[str, Any]] = []
    for index, spec in enumerate(specs):
        missing = spec.pop("missing", ())
        products.append({"id": f"anchor-{index:02d}", "attrs": _attrs(**spec, missing=missing)})
    return products


def make_products(count: int = PRODUCT_COUNT, seed: int = SEED) -> list[dict[str, Any]]:
    if count < 32:
        raise ValueError("evaluation product count must be at least 32 anchors")
    products = _anchor_products()
    rng = random.Random(seed)
    for index in range(count - len(products)):
        features = frozenset(rng.sample(
            ("thunderbolt", "fingerprint", "backlit_keyboard"),
            rng.randrange(0, 4),
        ))
        attrs = _attrs(
            price=rng.choice((3999, 4000, 4500, 5000, 6000, 6999, 7000, 7999, 8000, 8001, 8999, 10000, 12000, 12500)),
            ram=rng.choice((16, 32, 64, 128)),
            storage=rng.choice((512, 1024, 2048, 4096)),
            gpu=rng.choice(("rtx4060", "rtx4070", "integrated")),
            brand=rng.choice(("lenovo", "dell")),
            color=rng.choice(("black", "white")),
            features=features,
            os=rng.choice(("windows", "linux")),
        )
        # Sparse omissions and explicit empty collections are intentional.
        omission_roll = rng.random()
        if omission_roll < 0.02:
            attrs.pop("gpu", None)
        elif omission_roll < 0.04:
            attrs.pop("ram_mb", None)
        elif omission_roll < 0.06:
            attrs.pop("features", None)
        elif omission_roll < 0.08:
            attrs.pop("color", None)
        products.append({"id": f"product-{index:05d}", "attrs": attrs})
    return products


def atom(attr: str, op: str, value: Any = None, value2: Any = None) -> dict[str, Any]:
    node: dict[str, Any] = {"attr": attr, "op": op}
    if op != "EXISTS":
        node["value"] = value
    if op == "RANGE":
        node["value2"] = value2
    return node


def compound(op: str, *children: dict[str, Any]) -> dict[str, Any]:
    return {"op": op, "children": list(children)}


def soft(node: dict[str, Any], weight: float = 1.0) -> dict[str, Any]:
    return {"constraint": node, "weight": weight}


def q(query_id: str, family: str, *hard: dict[str, Any], soft_items: Iterable[dict[str, Any]] = ()) -> EvalQuery:
    return EvalQuery(query_id, family, tuple(hard), tuple(soft_items))


def make_audit_queries() -> list[EvalQuery]:
    price = lambda op, value, value2=None: atom("price_cny", op, value, value2)
    ram = lambda op, value, value2=None: atom("ram_mb", op, value, value2)
    storage = lambda op, value, value2=None: atom("storage_gb", op, value, value2)
    gpu = lambda op, value, value2=None: atom("gpu", op, value, value2)
    brand = lambda op, value, value2=None: atom("brand", op, value, value2)
    color = lambda op, value, value2=None: atom("color", op, value, value2)
    feature = lambda op, value, value2=None: atom("features", op, value, value2)
    exists = lambda attr: atom(attr, "EXISTS")
    queries = [
        q("audit-01-eq", "atomic", price("EQ", 6999)),
        q("audit-02-neq", "atomic", gpu("NEQ", "integrated")),
        q("audit-03-in", "atomic", gpu("IN", ["rtx4060", "rtx4070"])),
        q("audit-04-not-in", "atomic", brand("NOT_IN", ["dell"])),
        q("audit-05-range", "atomic", price("RANGE", 6000, 8000)),
        q("audit-06-ge", "atomic", ram("GE", 32 * 1024)),
        q("audit-07-le", "atomic", storage("LE", 1024)),
        q("audit-08-exists", "atomic", exists("gpu")),
        q("audit-09-contains", "atomic", feature("CONTAINS", "thunderbolt")),
        q("audit-10-superset", "atomic", feature("SUPERSET", ["thunderbolt", "fingerprint"])),
        q("audit-11-nested-and", "nested", compound("AND", ram("GE", 32 * 1024), storage("GE", 512))),
        q("audit-12-or", "nested", compound("OR", gpu("EQ", "rtx4060"), gpu("EQ", "rtx4070"))),
        q("audit-13-not", "nested", compound("NOT", gpu("EQ", "integrated"))),
        q("audit-14-not-missing-aware", "nested", compound("NOT", gpu("EQ", "rtx4060"))),
        q("audit-15-nested-boolean", "nested", compound("OR", compound("AND", brand("EQ", "lenovo"), gpu("EQ", "rtx4060")), compound("AND", brand("EQ", "dell"), gpu("EQ", "rtx4070")))),
        q("audit-16-equality-boundary", "boundary", price("EQ", 8000)),
        q("audit-17-ge-boundary", "boundary", ram("GE", 16 * 1024)),
        q("audit-18-le-boundary", "boundary", price("LE", 12000)),
        q("audit-19-range-storage", "boundary", storage("RANGE", 512, 1024)),
        q("audit-20-exists-features", "missing", exists("features")),
        q("audit-21-contains-fingerprint", "atomic", feature("CONTAINS", "fingerprint")),
        q("audit-22-superset-single", "atomic", feature("SUPERSET", ["thunderbolt"])),
        q("audit-23-eq-color", "atomic", color("EQ", "black")),
        q("audit-24-neq-color", "atomic", color("NEQ", "white")),
        q("audit-25-in-brand", "atomic", brand("IN", ["lenovo", "dell"])),
        q("audit-26-not-in-gpu", "atomic", gpu("NOT_IN", ["integrated"])),
        q("audit-27-not-exists", "missing", compound("NOT", exists("gpu"))),
        q("audit-28-or-with-not", "nested", compound("OR", gpu("EQ", "integrated"), compound("NOT", gpu("EQ", "rtx4070")))),
        q("audit-29-and-with-not-in", "nested", compound("AND", gpu("NOT_IN", ["unknown"]), exists("gpu"))),
        q("audit-30-no-match-eq", "empty", gpu("EQ", "rtx5090")),
        q("audit-31-no-match-range", "empty", price("RANGE", 20000, 30000)),
        q("audit-32-no-match-and", "empty", compound("AND", price("GE", 100000), price("LE", 100001))),
        q("audit-33-unsat-ram", "unsat", ram("GE", 64 * 1024), ram("LE", 16 * 1024)),
        q("audit-34-unsat-storage", "unsat", storage("GE", 2048), storage("LE", 512)),
        q("audit-35-pure-soft-price", "soft-only", soft_items=(soft(price("LE", 8000)),)),
        q("audit-36-pure-soft-color", "soft-only", soft_items=(soft(color("EQ", "black"), 2.0),)),
        q("audit-37-mixed-soft-price", "soft-mixed", ram("GE", 32 * 1024), soft_items=(soft(price("LE", 8000)),)),
        q("audit-38-mixed-soft-feature", "soft-mixed", gpu("IN", ["rtx4060", "rtx4070"]), soft_items=(soft(feature("CONTAINS", "thunderbolt")),)),
        q("audit-39-soft-sparse", "soft-only", soft_items=(soft(color("EQ", "black")),)),
        q("audit-40-hard-sparse", "missing", exists("color")),
        q("audit-41-not-in-brand-missing", "missing", brand("NOT_IN", ["dell"])),
        q("audit-42-or-color", "nested", compound("OR", color("EQ", "black"), color("EQ", "white"))),
        q("audit-43-not-pair", "nested", compound("NOT", compound("AND", gpu("EQ", "rtx4060"), brand("EQ", "lenovo")))),
        q("audit-44-and-not-integrated", "nested", compound("AND", exists("gpu"), compound("NOT", gpu("EQ", "integrated")))),
        q("audit-45-feature-boolean", "nested", compound("OR", feature("CONTAINS", "thunderbolt"), feature("SUPERSET", ["thunderbolt", "fingerprint"]))),
        q("audit-46-and-range-in", "nested", compound("AND", price("RANGE", 4000, 8000), gpu("IN", ["rtx4060", "rtx4070"]))),
        q("audit-47-and-not-in", "nested", compound("AND", brand("NOT_IN", ["dell"]), ram("GE", 32 * 1024))),
        q("audit-48-or-exists", "nested", compound("OR", exists("features"), exists("gpu"))),
    ]
    if len(queries) != AUDIT_QUERY_COUNT:
        raise AssertionError(f"expected {AUDIT_QUERY_COUNT} audit queries, got {len(queries)}")
    return queries


def _pressure_atoms() -> list[dict[str, Any]]:
    return [
        atom("ram_mb", "GE", 16 * 1024),
        atom("ram_mb", "LE", 128 * 1024),
        atom("storage_gb", "GE", 512),
        atom("storage_gb", "LE", 2048),
        atom("price_cny", "NEQ", 0),
        atom("gpu", "NOT_IN", ["unknown"]),
        atom("price_cny", "EXISTS"),
        atom("brand", "IN", ["lenovo", "dell"]),
        atom("storage_gb", "RANGE", 512, 4096),
        atom("gpu", "IN", ["rtx4060", "rtx4070", "integrated"]),
        atom("os", "EXISTS"),
        atom("color", "NEQ", "purple"),
    ]


def make_pressure_queries(count: int = PRESSURE_QUERY_COUNT, seed: int = SEED) -> list[EvalQuery]:
    if count != PRESSURE_QUERY_COUNT:
        raise ValueError(f"pressure query count is fixed at {PRESSURE_QUERY_COUNT}")
    rng = random.Random(seed ^ 0x5A17)
    templates = _pressure_atoms()
    queries: list[EvalQuery] = []
    for width in (1, 2, 4, 8):
        for offset in range(count // 4):
            selected = []
            start = (offset * 5 + width + rng.randrange(len(templates))) % len(templates)
            for step in range(width):
                selected.append(templates[(start + step) % len(templates)])
            queries.append(q(f"pressure-{width:02d}-{offset:03d}", f"pressure-{width}", *selected))
    if len(queries) != count:
        raise AssertionError(f"expected {count} pressure queries, got {len(queries)}")
    return queries


def eval_node(attrs: Mapping[str, Any], node: Mapping[str, Any]) -> str:
    op = str(node["op"]).upper()
    if op == "AND":
        result = OracleTruth.TRUE
        for child in node.get("children", ()):
            result = OracleTruth.and_(result, eval_node(attrs, child))
        return result
    if op == "OR":
        result = OracleTruth.FALSE
        for child in node.get("children", ()):
            result = OracleTruth.or_(result, eval_node(attrs, child))
        return result
    if op == "NOT":
        children = node.get("children", ())
        if len(children) != 1:
            raise ValueError("Oracle NOT requires one child")
        return OracleTruth.not_(eval_node(attrs, children[0]))

    attr = str(node["attr"])
    if attr not in attrs:
        return OracleTruth.UNKNOWN
    actual = attrs[attr]
    value = node.get("value")
    if op == "EXISTS":
        return OracleTruth.TRUE
    if op == "EQ":
        return OracleTruth.TRUE if actual == value else OracleTruth.FALSE
    if op == "NEQ":
        return OracleTruth.TRUE if actual != value else OracleTruth.FALSE
    if op == "IN":
        return OracleTruth.TRUE if actual in set(value) else OracleTruth.FALSE
    if op == "NOT_IN":
        return OracleTruth.TRUE if actual not in set(value) else OracleTruth.FALSE
    if op == "GE":
        return OracleTruth.TRUE if actual >= value else OracleTruth.FALSE
    if op == "LE":
        return OracleTruth.TRUE if actual <= value else OracleTruth.FALSE
    if op == "RANGE":
        low_ok = value is None or actual >= value
        high_ok = node.get("value2") is None or actual <= node["value2"]
        return OracleTruth.TRUE if low_ok and high_ok else OracleTruth.FALSE
    actual_set = set(actual) if isinstance(actual, (set, frozenset, list, tuple)) else {actual}
    if op == "CONTAINS":
        return OracleTruth.TRUE if value in actual_set else OracleTruth.FALSE
    if op == "SUPERSET":
        return OracleTruth.TRUE if set(value).issubset(actual_set) else OracleTruth.FALSE
    raise ValueError(f"Oracle unsupported operation: {op}")


def oracle_match(attrs: Mapping[str, Any], query: EvalQuery) -> bool:
    return all(eval_node(attrs, node) == OracleTruth.TRUE for node in query.hard)


def oracle_soft_gain(attrs: Mapping[str, Any], query: EvalQuery) -> float:
    return sum(float(item["weight"])
               for item in query.soft
               if eval_node(attrs, item["constraint"]) == OracleTruth.TRUE)


def oracle_truth(products: Iterable[Mapping[str, Any]], query: EvalQuery) -> tuple[list[str], dict[str, float]]:
    rows = list(products)
    gains = {str(product["id"]): oracle_soft_gain(product["attrs"], query) for product in rows}
    ids = [str(product["id"]) for product in rows if oracle_match(product["attrs"], query)]
    ids.sort(key=lambda product_id: (-gains[product_id], product_id))
    return ids, gains


def truth_payload(products: Iterable[Mapping[str, Any]], queries: Iterable[EvalQuery]) -> list[dict[str, Any]]:
    rows = list(products)
    output = []
    for query in queries:
        ids, gains = oracle_truth(rows, query)
        output.append({"id": query.query_id, "ids": ids,
                       "gains": {product_id: gains[product_id] for product_id in ids}})
    return output
