from __future__ import annotations

from dataclasses import dataclass
from .model import AND, Constraint, ConstraintKind
from .schema import Schema


class UnsatisfiableQuery(ValueError):
    pass


@dataclass(frozen=True)
class OptimizedQuery:
    constraint: Constraint
    atoms: tuple[Constraint, ...]
    unsat: bool = False


def _flatten_and(c: Constraint) -> list[Constraint]:
    if c.attr == "AND" and c.kind is None:
        result: list[Constraint] = []
        for child in c.children:
            result.extend(_flatten_and(child))
        return result
    return [c]


def _unique(values) -> list:
    """Deduplicate normalized values without requiring them to be hashable."""
    result = []
    for value in values:
        if not any(value == existing for existing in result):
            result.append(value)
    return result


def _in_range(value, low, high) -> bool:
    return (low is None or value >= low) and (high is None or value <= high)


def optimize(constraint: Constraint, schema: Schema) -> OptimizedQuery:
    if constraint.attr == "OR" or constraint.attr == "NOT":
        return OptimizedQuery(constraint, constraint.atoms())
    atoms = _flatten_and(constraint)
    grouped: dict[str, list[Constraint]] = {}
    for atom in atoms:
        if atom.kind is None:
            return OptimizedQuery(constraint, tuple(atoms))
        schema.field(atom.attr or "")
        grouped.setdefault(atom.attr or "", []).append(atom)
    result: list[Constraint] = []
    for attr, group in grouped.items():
        lowers = [c.value for c in group if c.kind is ConstraintKind.GE]
        uppers = [c.value for c in group if c.kind is ConstraintKind.LE]
        ranges = [c for c in group if c.kind is ConstraintKind.RANGE]
        low = high = None
        if lowers or uppers or ranges:
            low = max([*lowers, *[c.value for c in ranges if c.value is not None]], default=None)
            high = min([*uppers, *[c.value2 for c in ranges if c.value2 is not None]], default=None)
            if low is not None and high is not None and low > high:
                raise UnsatisfiableQuery(f"{attr}: empty range")

        equal_values = _unique(c.value for c in group if c.kind is ConstraintKind.EQ)
        if len(equal_values) > 1:
            raise UnsatisfiableQuery(f"{attr}: conflicting equality values")
        in_groups = [set(c.value) for c in group if c.kind is ConstraintKind.IN]
        allowed = set(in_groups[0]) if in_groups else None
        for values in in_groups[1:]:
            allowed.intersection_update(values)
        if equal_values:
            allowed = {equal_values[0]} if allowed is None else allowed & {equal_values[0]}

        excluded = set()
        for atom in group:
            if atom.kind is ConstraintKind.NEQ:
                excluded.add(atom.value)
            elif atom.kind is ConstraintKind.NOT_IN:
                excluded.update(atom.value)

        if allowed is not None:
            allowed = {value for value in allowed
                       if value not in excluded and _in_range(value, low, high)}
            if not allowed:
                raise UnsatisfiableQuery(f"{attr}: no allowed values")
            if len(allowed) == 1:
                result.append(Constraint.atom(attr, ConstraintKind.EQ, next(iter(allowed))))
            else:
                result.append(Constraint.atom(attr, ConstraintKind.IN, frozenset(allowed)))
        else:
            if lowers or uppers or ranges:
                result.append(Constraint.atom(attr, ConstraintKind.RANGE, low, high))
            if excluded:
                if len(excluded) == 1:
                    result.append(Constraint.atom(attr, ConstraintKind.NEQ, next(iter(excluded))))
                else:
                    result.append(Constraint.atom(attr, ConstraintKind.NOT_IN, frozenset(excluded)))

        # EXISTS is implied by every other atom on the same field: missing
        # values evaluate to UNKNOWN and therefore cannot satisfy Hard AND.
        passthrough = [
            atom for atom in group
            if atom.kind not in {
                ConstraintKind.EQ, ConstraintKind.IN,
                ConstraintKind.GE, ConstraintKind.LE, ConstraintKind.RANGE,
                ConstraintKind.NEQ, ConstraintKind.NOT_IN, ConstraintKind.EXISTS,
            }
        ]
        result.extend(passthrough)
        produced_non_exists = (allowed is not None or bool(excluded)
                               or bool(lowers or uppers or ranges) or bool(passthrough))
        if not produced_non_exists:
            # The group contained EXISTS only.
            result.append(Constraint.atom(attr, ConstraintKind.EXISTS))
    return OptimizedQuery(AND(*result), tuple(result))
