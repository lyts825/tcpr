from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from typing import Iterable

from .model import Constraint, ConstraintKind, MissingValue, SparseProduct


def _jsonable_value(value):
    if isinstance(value, MissingValue):
        return {"__tcpr_missing__": value.kind}
    if isinstance(value, (set, frozenset, tuple)):
        return [_jsonable_value(item) for item in value]
    return value


def value_key(value) -> str:
    """Stable, JSON-compatible key for persisted postings."""
    import json
    return json.dumps(_jsonable_value(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def value_from_key(value: str):
    import json
    parsed = json.loads(value)
    if isinstance(parsed, dict) and set(parsed) == {"__tcpr_missing__"}:
        return MissingValue(str(parsed["__tcpr_missing__"]))
    return parsed


class RangeIndex:
    def __init__(self, entries: Iterable[tuple[float, int]] = ()):
        self.entries = sorted(entries)
        self.values = [x[0] for x in self.entries]

    def between(self, low=None, high=None) -> set[int]:
        left = bisect_left(self.values, low) if low is not None else 0
        right = bisect_right(self.values, high) if high is not None else len(self.entries)
        return {row for _, row in self.entries[left:right]}

    def count_between(self, low=None, high=None) -> int:
        """Return range cardinality without materializing its row set."""
        left = bisect_left(self.values, low) if low is not None else 0
        right = bisect_right(self.values, high) if high is not None else len(self.entries)
        return right - left


class InMemoryIndex:
    """Set postings backend; a RoaringBitmap backend can implement the same operations."""
    def __init__(self, products: list[SparseProduct]):
        self.products = products
        self.all_rows = set(range(len(products)))
        self.postings: dict[str, dict[object, set[int]]] = defaultdict(lambda: defaultdict(set))
        self.present_rows: dict[str, set[int]] = defaultdict(set)
        self.collection_attrs: set[str] = set()
        range_entries: dict[str, list[tuple[float, int]]] = defaultdict(list)
        for row, product in enumerate(products):
            for attr, value in product.attrs.items():
                # Keep an empty posting map for declared-but-entirely-missing
                # attributes.  It distinguishes an empty index from an old or
                # incomplete payload in the compatibility path below.
                self.postings[attr]
                if isinstance(value, MissingValue):
                    continue
                self.present_rows[attr].add(row)
                if isinstance(value, (set, frozenset, list, tuple)):
                    self.collection_attrs.add(attr)
                values = value if isinstance(value, (set, frozenset, list, tuple)) else (value,)
                for item in values:
                    self.postings[attr][item].add(row)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    range_entries[attr].append((value, row))
        self.ranges = {attr: RangeIndex(entries) for attr, entries in range_entries.items()}

    @classmethod
    def from_payload(cls, products: list[SparseProduct], payload: dict) -> "InMemoryIndex":
        """Hydrate an index from a persisted payload without rebuilding it.

        Search uses this path so a persisted posting/range index is actually
        consumed; it never silently regenerates postings from database rows.
        """
        result = cls.__new__(cls)
        result.products = products
        result.all_rows = set(range(len(products)))
        result.postings = defaultdict(lambda: defaultdict(set))
        for attr, values in payload.get("postings", {}).items():
            for encoded, rows in values.items():
                result.postings[attr][value_from_key(encoded)] = set(int(row) for row in rows)
        result.ranges = {
            attr: RangeIndex((item[0], int(item[1])) for item in entries)
            for attr, entries in payload.get("ranges", {}).items()
        }
        if "missing_rows" in payload:
            result.present_rows = {
                attr: result.all_rows - {int(row) for row in rows}
                for attr, rows in payload.get("missing_rows", {}).items()
            }
        else:
            # Snapshots created before presence metadata existed need this
            # one-time compatibility reconstruction.  New snapshots hydrate
            # presence directly from the compact missing-row lists.
            result.present_rows = defaultdict(set)
            for row, product in enumerate(products):
                for attr, value in product.attrs.items():
                    if not isinstance(value, MissingValue):
                        result.present_rows[attr].add(row)
        result.collection_attrs = set(payload.get("collection_attrs", ()))
        if "collection_attrs" not in payload:
            result.collection_attrs = {
                attr for product in products for attr, value in product.attrs.items()
                if isinstance(value, (set, frozenset, list, tuple))
            }
        return result

    def to_payload(self) -> dict:
        return {
            "postings": {
                attr: {value_key(value): sorted(rows) for value, rows in values.items()}
                for attr, values in self.postings.items()
            },
            "ranges": {
                attr: [[value, row] for value, row in index.entries]
                for attr, index in self.ranges.items()
            },
            # Missing rows are normally much sparser than present rows and
            # also preserve EXISTS semantics for an empty collection.
            "missing_rows": {
                attr: sorted(self.all_rows - self.present_rows.get(attr, set()))
                for attr in self.postings
            },
            "collection_attrs": sorted(self.collection_attrs),
        }

    def _present(self, attr: str) -> set[int]:
        if attr in self.postings or attr in self.present_rows:
            return set(self.present_rows.get(attr, set()))
        # An unknown physical attribute can mean an old/incomplete payload.
        # Returning the universe is conservative: final validation still
        # prevents false positives, while recall cannot be lost.
        return set(self.all_rows)

    def lookup_atom(self, atom: Constraint) -> tuple[set[int], list[str]]:
        attr, kind = atom.attr, atom.kind
        assert attr is not None and kind is not None
        if kind is ConstraintKind.EXISTS:
            return self._present(attr), [f"EXISTS({attr})"]
        if kind is ConstraintKind.RANGE:
            if attr not in self.ranges:
                return self._present(attr), [f"FULL({attr})"]
            return self.ranges[attr].between(atom.value, atom.value2), [f"RANGE({attr})"]
        if kind in {ConstraintKind.GE, ConstraintKind.LE}:
            return self.lookup_atom(Constraint.atom(attr, ConstraintKind.RANGE,
                                                    atom.value if kind is ConstraintKind.GE else None,
                                                    atom.value if kind is ConstraintKind.LE else None))
        if attr not in self.postings:
            return set(self.all_rows), [f"FULL({attr})"]
        if kind is ConstraintKind.EQ:
            if attr in self.collection_attrs and isinstance(atom.value, (set, frozenset, list, tuple)):
                return self._present(attr), [f"FULL({attr})"]
            return set(self.postings[attr].get(atom.value, set())), [f"EQ({attr})"]
        if kind is ConstraintKind.IN:
            if attr in self.collection_attrs:
                return self._present(attr), [f"FULL({attr})"]
            out = set()
            for value in atom.value:
                out.update(self.postings[attr].get(value, ()))
            return out, [f"IN({attr})"]
        if kind is ConstraintKind.CONTAINS:
            return set(self.postings[attr].get(atom.value, set())), [f"CONTAINS({attr})"]
        if kind is ConstraintKind.SUPERSET:
            posting_sets = [self.postings[attr].get(value, set()) for value in atom.value]
            if not posting_sets:
                return self._present(attr), [f"SUPERSET({attr})"]
            posting_sets.sort(key=len)
            out = set(posting_sets[0])
            for rows in posting_sets[1:]:
                out.intersection_update(rows)
                if not out:
                    break
            return out, [f"SUPERSET({attr})"]
        if kind in {ConstraintKind.NEQ, ConstraintKind.NOT_IN}:
            present = self._present(attr)
            if attr in self.collection_attrs:
                return present, [f"FULL({attr})"]
            excluded = (atom.value,) if kind is ConstraintKind.NEQ else atom.value
            for value in excluded:
                present.difference_update(self.postings[attr].get(value, ()))
            return present, [f"{kind.value}({attr})"]
        return self._present(attr), [f"FULL({attr})"]

    def _lookup_atom_false(self, atom: Constraint) -> tuple[set[int], list[str]]:
        """Candidate rows on which an atom may be FALSE (not UNKNOWN)."""
        attr, kind = atom.attr, atom.kind
        assert attr is not None and kind is not None
        present = self._present(attr)
        if kind is ConstraintKind.EXISTS:
            return set(), [f"NOT_EXISTS({attr})"]
        if attr not in self.postings:
            return present, [f"FULL_NOT({attr})"]
        if attr in self.collection_attrs and kind in {
            ConstraintKind.EQ, ConstraintKind.NEQ, ConstraintKind.IN, ConstraintKind.NOT_IN,
        }:
            return present, [f"FULL_NOT({attr})"]
        if kind in {ConstraintKind.EQ, ConstraintKind.IN, ConstraintKind.CONTAINS, ConstraintKind.SUPERSET}:
            true_rows, _ = self.lookup_atom(atom)
            present.difference_update(true_rows)
            return present, [f"NOT_{kind.value}({attr})"]
        if kind in {ConstraintKind.NEQ, ConstraintKind.NOT_IN}:
            values = (atom.value,) if kind is ConstraintKind.NEQ else atom.value
            out: set[int] = set()
            for value in values:
                out.update(self.postings[attr].get(value, ()))
            return out, [f"NOT_{kind.value}({attr})"]
        if kind in {ConstraintKind.RANGE, ConstraintKind.GE, ConstraintKind.LE}:
            if attr not in self.ranges:
                return present, [f"FULL_NOT({attr})"]
            true_rows, _ = self.lookup_atom(atom)
            present.difference_update(true_rows)
            return present, [f"NOT_{kind.value}({attr})"]
        return present, [f"FULL_NOT({attr})"]

    def _estimate(self, constraint: Constraint, want_true: bool = True) -> int:
        """Cheap cardinality estimate used only to order intersections."""
        if constraint.kind is not None:
            attr, kind = constraint.attr, constraint.kind
            assert attr is not None
            present_count = len(self.present_rows.get(attr, self.all_rows))
            if kind is ConstraintKind.EXISTS:
                estimate = present_count
            elif kind is ConstraintKind.EQ and attr not in self.collection_attrs:
                estimate = len(self.postings.get(attr, {}).get(constraint.value, ()))
            elif kind is ConstraintKind.IN and attr not in self.collection_attrs:
                estimate = min(present_count, sum(
                    len(self.postings.get(attr, {}).get(value, ())) for value in constraint.value
                ))
            elif kind is ConstraintKind.CONTAINS:
                estimate = len(self.postings.get(attr, {}).get(constraint.value, ()))
            elif kind is ConstraintKind.SUPERSET:
                sizes = [len(self.postings.get(attr, {}).get(value, ())) for value in constraint.value]
                estimate = min(sizes, default=present_count)
            elif kind is ConstraintKind.NEQ and attr not in self.collection_attrs:
                estimate = present_count - len(
                    self.postings.get(attr, {}).get(constraint.value, ())
                )
            elif kind is ConstraintKind.NOT_IN and attr not in self.collection_attrs:
                estimate = present_count - sum(
                    len(self.postings.get(attr, {}).get(value, ())) for value in constraint.value
                )
            elif kind in {ConstraintKind.RANGE, ConstraintKind.GE, ConstraintKind.LE} and attr in self.ranges:
                low = constraint.value if kind is not ConstraintKind.LE else None
                high = constraint.value2 if kind is ConstraintKind.RANGE else (
                    constraint.value if kind is ConstraintKind.LE else None
                )
                estimate = self.ranges[attr].count_between(low, high)
            else:
                estimate = present_count
            return estimate if want_true else max(0, present_count - estimate)
        if constraint.attr == "NOT":
            return self._estimate(constraint.children[0], not want_true)
        child_estimates = [self._estimate(child, want_true) for child in constraint.children]
        uses_intersection = (constraint.attr == "AND") == want_true
        return (min(child_estimates, default=len(self.all_rows)) if uses_intersection
                else min(len(self.all_rows), sum(child_estimates)))

    def _candidate_rows(self, constraint: Constraint, want_true: bool) -> tuple[set[int], list[str]]:
        if constraint.kind is not None:
            return self.lookup_atom(constraint) if want_true else self._lookup_atom_false(constraint)
        if constraint.attr == "NOT":
            return self._candidate_rows(constraint.children[0], not want_true)

        uses_intersection = (constraint.attr == "AND") == want_true
        children = list(constraint.children)
        if uses_intersection:
            children.sort(key=lambda child: self._estimate(child, want_true))
        rows: set[int] | None = None
        operations: list[str] = []
        for child in children:
            # An intersection input estimated as the universe cannot narrow
            # the result.  Defer it to final typed validation instead of
            # allocating and intersecting another N-row set.
            if uses_intersection and self._estimate(child, want_true) >= len(self.all_rows):
                operations.append(f"VERIFY({child.attr or 'compound'})")
                continue
            child_rows, child_ops = self._candidate_rows(child, want_true)
            operations.extend(child_ops)
            if rows is None:
                rows = child_rows
            elif uses_intersection:
                rows.intersection_update(child_rows)
            else:
                rows.update(child_rows)
            if uses_intersection and not rows:
                break
            if not uses_intersection and len(rows) == len(self.all_rows):
                break
        if rows is None:
            return (set(self.all_rows) if uses_intersection else set()), operations
        return rows, operations

    def candidates(self, constraint: Constraint) -> tuple[set[int], list[str]]:
        return self._candidate_rows(constraint, True)
