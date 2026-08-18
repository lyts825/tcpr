from __future__ import annotations

import argparse
import random
import time
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from tcpr.engine import Retriever
from tcpr.model import Constraint, ConstraintKind, Hard
from tcpr.normalizer import normalize_product
from tcpr.schema import default_schema


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--products", type=int, default=10000)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    rng = random.Random(args.seed)
    schema = default_schema()
    products = [normalize_product({"id": f"p{i}", "price": rng.randrange(4000, 12000),
                                   # The schema stores RAM in MB; keep the
                                   # fixture input explicitly in GB so the
                                   # benchmark does not silently use MB-sized
                                   # values such as 16 or 32.
                                   "ram": f"{rng.choice([16, 32, 64])} GB", "storage": rng.choice([512, 1024]),
                                   "gpu": rng.choice(["rtx4060", "rtx4070", "integrated"]),
                                   "brand": rng.choice(["lenovo", "dell"])}, schema) for i in range(args.products)]
    retriever = Retriever(products, schema)
    base = [Hard(Constraint.atom("ram_mb", ConstraintKind.GE, 16 * 1024)),
            Hard(Constraint.atom("storage_gb", ConstraintKind.GE, 512)),
            Hard(Constraint.atom("price_cny", ConstraintKind.LE, 12000)),
            Hard(Constraint.atom("brand", ConstraintKind.IN, frozenset({"lenovo", "dell"}))),
            Hard(Constraint.atom("gpu", ConstraintKind.IN, frozenset({"rtx4060", "rtx4070"}))),
            Hard(Constraint.atom("ram_mb", ConstraintKind.LE, 64 * 1024)),
            Hard(Constraint.atom("storage_gb", ConstraintKind.LE, 1024)),
            Hard(Constraint.atom("price_cny", ConstraintKind.GE, 4000)),
            Hard(Constraint.atom("ram_mb", ConstraintKind.NEQ, 0)),
            Hard(Constraint.atom("brand", ConstraintKind.NEQ, "unknown")),
            Hard(Constraint.atom("gpu", ConstraintKind.NEQ, "unknown")),
            Hard(Constraint.atom("storage_gb", ConstraintKind.NEQ, 0)),
            Hard(Constraint.atom("price_cny", ConstraintKind.NEQ, 0)),
            Hard(Constraint.atom("ram_mb", ConstraintKind.GE, 16 * 1024)),
            Hard(Constraint.atom("storage_gb", ConstraintKind.GE, 512)),
            Hard(Constraint.atom("price_cny", ConstraintKind.LE, 12000)),
    ]
    print("constraints,full_scan_ms,indexed_ms,final_set_precision,jaccard_set_error")
    for n in (1, 2, 4, 8, 16):
        query = base[:n]
        t0 = time.perf_counter(); full = retriever.full_scan(query); t1 = time.perf_counter()
        indexed = retriever.search(query); t2 = time.perf_counter()
        full_ids = {h.product.product_id for h in full.hits}
        indexed_ids = {h.product.product_id for h in indexed.hits}
        if indexed_ids != full_ids:
            raise AssertionError(f"indexed/full set mismatch at {n} constraints")
        final_set_precision = len(indexed_ids & full_ids) / len(indexed_ids) if indexed_ids else 1.0
        union = len(full_ids | indexed_ids)
        jaccard_set_error = 1.0 - (len(indexed_ids & full_ids) / union if union else 1.0)
        print(f"{n},{(t1-t0)*1000:.3f},{(t2-t1)*1000:.3f},{final_set_precision:.3f},{jaccard_set_error:.3f}")


if __name__ == "__main__":
    main()
