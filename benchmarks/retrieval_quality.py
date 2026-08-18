"""Reproducible offline recall/accuracy evaluation for TCPR.

The benchmark has two separate paths:

* ``tcpr`` is used only for candidate lookup, exact retrieval, and the legacy
  full scan comparison.
* ``tcpr_eval_common`` constructs canonical fixtures and evaluates an
  independent Oracle over plain dictionaries.

No network, database, LLM, production data, or external storage is used.  The
script writes machine-readable artifacts under ``docs/evaluation``
and prints a deterministic summary plus a separate latency line.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
import math
import platform
from pathlib import Path
import sys
import time
from typing import Any, Iterable, Mapping

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from tcpr.engine import Retriever
from tcpr.model import AND, Hard, Soft
from tcpr.optimizer import UnsatisfiableQuery, optimize
from tcpr.parser import parse_ast
from tcpr.schema import default_schema

try:
    from benchmarks.tcpr_eval_common import (
        AUDIT_QUERY_COUNT,
        K_VALUES,
        PRESSURE_QUERY_COUNT,
        PRODUCT_COUNT,
        EvalQuery,
        make_audit_queries,
        make_pressure_queries,
        make_products,
        oracle_match,
        oracle_soft_gain,
        oracle_truth,
        product_payload,
        query_payload,
        sha256_json,
        stable_json,
        truth_payload,
    )
except ModuleNotFoundError:  # Direct execution from the benchmarks folder.
    from tcpr_eval_common import (  # type: ignore[no-redef]
        AUDIT_QUERY_COUNT,
        K_VALUES,
        PRESSURE_QUERY_COUNT,
        PRODUCT_COUNT,
        EvalQuery,
        make_audit_queries,
        make_pressure_queries,
        make_products,
        oracle_match,
        oracle_soft_gain,
        oracle_truth,
        product_payload,
        query_payload,
        sha256_json,
        stable_json,
        truth_payload,
    )


EVALUATION_DIR = ROOT / "docs" / "evaluation"


def _fraction(numerator: int, denominator: int, *, default: float = 1.0) -> dict[str, Any]:
    return {
        "numerator": numerator,
        "denominator": denominator,
        "value": (numerator / denominator) if denominator else default,
    }


def _f1(precision: float, recall: float) -> float:
    return 2.0 * precision * recall / (precision + recall) if precision + recall else 0.0


def binary_set_metrics(truth_ids: Iterable[str], actual_ids: Iterable[str]) -> dict[str, Any]:
    """Return hand-auditable set metrics for one query."""
    truth = set(truth_ids)
    actual = set(actual_ids)
    tp = len(truth & actual)
    fp = len(actual - truth)
    fn = len(truth - actual)
    precision = tp / len(actual) if actual else (1.0 if not truth else 0.0)
    recall = tp / len(truth) if truth else (1.0 if not actual else 0.0)
    f1 = _f1(precision, recall)
    union = len(truth | actual)
    jaccard_error = 1.0 - (tp / union if union else 1.0)
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "exact_set_match": truth == actual,
        "jaccard_set_error": jaccard_error,
    }


def _ids_hash(ids: Iterable[str]) -> str:
    return sha256_json(list(ids))


def _engine_query(query: EvalQuery, schema):
    hard = [Hard(parse_ast(node, schema)) for node in query.hard]
    soft = [Soft(parse_ast(item["constraint"], schema), float(item["weight"]))
            for item in query.soft]
    return hard, soft


def _candidate_ids(retriever: Retriever, hard: list[Hard]) -> tuple[set[str], list[str]]:
    combined = AND(*(item.constraint for item in hard))
    try:
        optimized = optimize(combined, retriever.schema)
    except UnsatisfiableQuery:
        return set(), ["UNSAT"]
    rows, operations = retriever.index.candidates(optimized.constraint)
    return {retriever.products[row].product_id for row in rows}, operations


def _dcg(ids: Iterable[str], gains: Mapping[str, float], k: int) -> float:
    return sum((2.0 ** gains.get(product_id, 0.0) - 1.0) / math.log2(rank + 2)
               for rank, product_id in enumerate(list(ids)[:k]))


def _query_row(products: list[dict[str, Any]], retriever: Retriever, query: EvalQuery,
               k_values: tuple[int, ...]) -> tuple[dict[str, Any], dict[str, float]]:
    hard, soft = _engine_query(query, retriever.schema)
    truth_ids, all_gains = oracle_truth(products, query)
    truth_set = set(truth_ids)

    start = time.perf_counter()
    result = retriever.search(hard, soft)
    indexed_ms = (time.perf_counter() - start) * 1000.0
    start = time.perf_counter()
    full_scan = retriever.full_scan(hard, soft)
    full_scan_ms = (time.perf_counter() - start) * 1000.0

    candidate_ids, operations = _candidate_ids(retriever, hard)
    result_ids = [hit.product.product_id for hit in result.hits]
    full_ids = [hit.product.product_id for hit in full_scan.hits]
    set_stats = binary_set_metrics(truth_ids, result_ids)
    candidate_stats = binary_set_metrics(truth_ids, candidate_ids)
    returned_truth = sum(1 for product in products
                         if product["id"] in result_ids and oracle_match(product["attrs"], query))
    returned_total = len(result_ids)

    topk: dict[str, Any] = {}
    for k in k_values:
        actual_k = result_ids[:k]
        actual_k_set = set(actual_k)
        tp_k = len(actual_k_set & truth_set)
        ideal_count = min(k, len(truth_ids))
        recall_k = tp_k / len(truth_ids) if truth_ids else (1.0 if not actual_k else 0.0)
        precision_k = tp_k / k
        f1_k = _f1(precision_k, recall_k)
        ideal_recall_k = ideal_count / len(truth_ids) if truth_ids else 1.0
        ideal_precision_k = ideal_count / k
        ideal_f1_k = _f1(ideal_precision_k, ideal_recall_k)
        completeness = (tp_k / ideal_count if ideal_count else (1.0 if not actual_k else 0.0))
        ideal_ids = truth_ids[:k]
        ideal_dcg = _dcg(ideal_ids, all_gains, k)
        ndcg = (_dcg(actual_k, all_gains, k) / ideal_dcg
                if ideal_dcg else (1.0 if set(actual_k) == set(ideal_ids) else 0.0))
        topk[str(k)] = {
            "tp": tp_k,
            "truth_count": len(truth_ids),
            "precision_at_k": precision_k,
            "recall_at_k": recall_k,
            "theoretical_recall_at_k": ideal_recall_k,
            "recall_gap": ideal_recall_k - recall_k,
            "f1_at_k": f1_k,
            "theoretical_f1_at_k": ideal_f1_k,
            "topk_completeness": completeness,
            "topk_exact_order": actual_k == ideal_ids,
            "ndcg_at_k": ndcg,
        }

    row = {
        "id": query.query_id,
        "family": query.family,
        "hard_count": len(query.hard),
        "soft_count": len(query.soft),
        "truth_count": len(truth_ids),
        "candidate_count": len(candidate_ids),
        "result_count": len(result_ids),
        "full_scan_count": len(full_ids),
        "truth_ids_sha256": _ids_hash(truth_ids),
        "candidate_ids_sha256": _ids_hash(sorted(candidate_ids)),
        "result_ids_sha256": _ids_hash(result_ids),
        "full_scan_ids_sha256": _ids_hash(full_ids),
        "truth_first_ids": truth_ids[:5],
        "result_first_ids": result_ids[:5],
        "candidate_first_ids": sorted(candidate_ids)[:5],
        "candidate_contains_truth": truth_set.issubset(candidate_ids),
        "candidate_recall": candidate_stats["recall"],
        "candidate_precision": candidate_stats["precision"],
        "final": set_stats,
        "full_scan_set_match": set(full_ids) == truth_set,
        "returned_valid_hard": returned_truth,
        "returned_total": returned_total,
        "csp": returned_truth / returned_total if returned_total else 1.0,
        "cvr": (returned_total - returned_truth) / returned_total if returned_total else 0.0,
        "candidate_reduction": 1.0 - (len(candidate_ids) / len(products)),
        "topk": topk,
        "index_operations": operations,
        "plan_status": result.plan.get("status"),
        "indexed_ms": indexed_ms,
        "full_scan_ms": full_scan_ms,
    }
    result_set = set(result_ids)
    row["_candidate_tp"] = len(truth_set & candidate_ids)
    row["_final_tp"] = len(truth_set & result_set)
    row["_final_fp"] = len(result_set - truth_set)
    row["_final_fn"] = len(truth_set - result_set)
    return row, all_gains


def _summarize(rows: list[dict[str, Any]], product_count: int, k_values: tuple[int, ...]) -> dict[str, Any]:
    total = len(rows)
    nonempty = [row for row in rows if row["truth_count"] > 0]
    empty = [row for row in rows if row["truth_count"] == 0]

    # Counts below are reconstructed from exact set cardinalities, not the
    # truncated display samples in each JSONL row.
    # candidate recall is represented per-query, while numerator/denominator
    # are calculated from those ratios and exact truth/candidate membership in
    # the benchmark loop's hidden counters.
    # The loop stores exact counts in the private fields below and removes them
    # from the serialized row after this function returns.
    candidate_tp = sum(row["_candidate_tp"] for row in rows)
    candidate_total = sum(row["candidate_count"] for row in rows)
    truth_total = sum(row["truth_count"] for row in rows)
    final_tp = sum(row["_final_tp"] for row in rows)
    final_fp = sum(row["_final_fp"] for row in rows)
    final_fn = sum(row["_final_fn"] for row in rows)
    returned_valid = sum(row["returned_valid_hard"] for row in rows)
    returned_total = sum(row["returned_total"] for row in rows)

    micro_precision = final_tp / (final_tp + final_fp) if final_tp + final_fp else 1.0
    micro_recall = final_tp / (final_tp + final_fn) if final_tp + final_fn else 1.0
    macro_precision = sum(row["final"]["precision"] for row in nonempty) / len(nonempty) if nonempty else 1.0
    macro_recall = sum(row["final"]["recall"] for row in nonempty) / len(nonempty) if nonempty else 1.0
    macro_f1 = sum(row["final"]["f1"] for row in nonempty) / len(nonempty) if nonempty else 1.0

    metrics: dict[str, Any] = {
        "query_count": total,
        "nonempty_truth_query_count": len(nonempty),
        "zero_truth_query_count": len(empty),
        "candidate": {
            "recall": _fraction(candidate_tp, truth_total),
            "precision": _fraction(candidate_tp, candidate_total),
            "recall_on_nonempty_truth_only": _fraction(
                sum(row["_candidate_tp"] for row in nonempty),
                sum(row["truth_count"] for row in nonempty),
            ),
            "candidate_reduction_mean": sum(row["candidate_reduction"] for row in rows) / total,
            "truth_subset_count": sum(1 for row in rows if row["candidate_contains_truth"]),
        },
        "final_full_result": {
            "micro_precision": _fraction(final_tp, final_tp + final_fp),
            "micro_recall": _fraction(final_tp, final_tp + final_fn),
            "micro_f1": _f1(micro_precision, micro_recall),
            "macro_precision_nonempty_truth": macro_precision,
            "macro_recall_nonempty_truth": macro_recall,
            "macro_f1_nonempty_truth": macro_f1,
            "exact_set_match": _fraction(sum(1 for row in rows if row["final"]["exact_set_match"]), total),
            "jaccard_set_error_mean": sum(row["final"]["jaccard_set_error"] for row in rows) / total,
            "full_scan_set_match": _fraction(sum(1 for row in rows if row["full_scan_set_match"]), total),
        },
        "constraint_satisfaction": {
            "CSP": _fraction(returned_valid, returned_total),
            "CVR": _fraction(returned_total - returned_valid, returned_total, default=0.0),
            "returned_valid_hard": returned_valid,
            "returned_total": returned_total,
        },
        "empty_result_accuracy": _fraction(
            sum(1 for row in empty if row["result_count"] == 0), len(empty)
        ),
        "topk": {},
    }
    for k in k_values:
        key = str(k)
        topk_rows = [row["topk"][key] for row in rows]
        nonempty_topk = [row for row in topk_rows if row["truth_count"] > 0]
        recall_num = sum(row["tp"] for row in nonempty_topk)
        recall_den = sum(row["truth_count"] for row in nonempty_topk)
        theoretical_num = sum(min(k, row["truth_count"]) for row in nonempty_topk)
        metrics["topk"][key] = {
            "precision_at_k": _fraction(sum(row["tp"] for row in topk_rows), k * total, default=0.0),
            "recall_at_k": _fraction(recall_num, recall_den),
            "theoretical_recall_at_k": _fraction(theoretical_num, recall_den),
            "recall_gap": (theoretical_num - recall_num) / recall_den if recall_den else 0.0,
            "f1_at_k_mean": sum(row["f1_at_k"] for row in topk_rows) / total,
            "theoretical_f1_at_k_mean": sum(row["theoretical_f1_at_k"] for row in topk_rows) / total,
            "topk_completeness_mean": sum(row["topk_completeness"] for row in topk_rows) / total,
            "topk_exact_order": _fraction(sum(1 for row in topk_rows if row["topk_exact_order"]), total),
            "soft_nDCG_mean": sum(row["ndcg_at_k"] for row in topk_rows) / total,
        }
    return metrics


def _strip_private(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if not key.startswith("_")}


def run_evaluation(products_count: int = PRODUCT_COUNT, pressure_count: int = PRESSURE_QUERY_COUNT,
                   seed: int = 20260817, k_values: tuple[int, ...] = K_VALUES,
                   output_dir: Path = EVALUATION_DIR) -> dict[str, Any]:
    if products_count != PRODUCT_COUNT:
        raise ValueError(f"products must be exactly {PRODUCT_COUNT} for the acceptance run")
    if pressure_count != PRESSURE_QUERY_COUNT:
        raise ValueError(f"queries must be exactly {PRESSURE_QUERY_COUNT} pressure queries")
    products = make_products(products_count, seed)
    queries = make_audit_queries() + make_pressure_queries(pressure_count, seed)
    schema = default_schema()
    engine_products = []
    for product in products:
        # Keep the Oracle data path as plain dictionaries and create a separate
        # engine-only representation for the tested implementation.
        from tcpr.model import SparseProduct
        engine_products.append(SparseProduct(product["id"], product["attrs"]))
    retriever = Retriever(engine_products, schema)

    product_hash = sha256_json(product_payload(products))
    query_hash = sha256_json(query_payload(queries))
    truth_records = truth_payload(products, queries)
    truth_hash = sha256_json(truth_records)

    rows: list[dict[str, Any]] = []
    indexed_ms = 0.0
    full_scan_ms = 0.0
    for query in queries:
        row, _ = _query_row(products, retriever, query, k_values)
        indexed_ms += row["indexed_ms"]
        full_scan_ms += row["full_scan_ms"]
        rows.append(row)

    summary = _summarize(rows, len(products), k_values)
    serial_rows = [_strip_private(row) for row in rows]
    deterministic_rows = [
        {key: value for key, value in row.items()
         if key not in {"indexed_ms", "full_scan_ms"}}
        for row in serial_rows
    ]
    deterministic = {
        "config": {
            "seed": seed,
            "products": len(products),
            "audit_queries": AUDIT_QUERY_COUNT,
            "pressure_queries": PRESSURE_QUERY_COUNT,
            "total_queries": len(queries),
            "pressure_hard_atom_strata": {str(width): PRESSURE_QUERY_COUNT // 4 for width in (1, 2, 4, 8)},
            "k": list(k_values),
        },
        "hashes": {
            "products_sha256": product_hash,
            "queries_sha256": query_hash,
            "truth_sha256": truth_hash,
        },
        "summary": summary,
        "query_result_sha256": sha256_json(deterministic_rows),
    }
    deterministic["deterministic_sha256"] = sha256_json(deterministic)
    payload = {
        **deterministic,
        "environment": {
            "python": platform.python_version(),
            "implementation": platform.python_implementation(),
            "platform": platform.platform(),
        },
        "query_definitions": query_payload(queries),
        "rows_file": "retrieval_quality_seed20260817.jsonl",
        "timing_ms": {
            "indexed_total": indexed_ms,
            "full_scan_total": full_scan_ms,
        },
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "retrieval_quality_seed20260817.json"
    jsonl_path = output_dir / "retrieval_quality_seed20260817.jsonl"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    jsonl_path.write_text("".join(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
                                      for row in serial_rows), encoding="utf-8")

    print("TCPR_RETRIEVAL_QUALITY")
    print("config=" + stable_json(deterministic["config"]))
    print("hashes=" + stable_json(deterministic["hashes"]))
    print("deterministic_sha256=" + deterministic["deterministic_sha256"])
    print("summary=" + stable_json(summary))
    print("latency_ms=" + stable_json({"indexed_total": round(indexed_ms, 3), "full_scan_total": round(full_scan_ms, 3)}))
    print("artifacts=" + stable_json({"json": str(json_path), "jsonl": str(jsonl_path)}))
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--products", type=int, default=PRODUCT_COUNT)
    parser.add_argument("--queries", type=int, default=PRESSURE_QUERY_COUNT)
    parser.add_argument("--seed", type=int, default=20260817)
    parser.add_argument("--k", default=",".join(str(k) for k in K_VALUES))
    parser.add_argument("--output-dir", type=Path, default=EVALUATION_DIR)
    args = parser.parse_args(argv)
    k_values = tuple(int(item) for item in args.k.split(",") if item.strip())
    if not k_values or any(k <= 0 for k in k_values):
        parser.error("--k must contain positive integers")
    run_evaluation(args.products, args.queries, args.seed, k_values, args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
