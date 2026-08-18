import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from benchmarks.retrieval_quality import binary_set_metrics
from benchmarks.tcpr_eval_common import (
    AUDIT_QUERY_COUNT,
    OracleTruth,
    PRESSURE_QUERY_COUNT,
    SEED,
    EvalQuery,
    atom,
    compound,
    make_audit_queries,
    make_pressure_queries,
    make_products,
    oracle_match,
    oracle_truth,
    product_payload,
    sha256_json,
)
from tcpr.engine import Retriever
from tcpr.model import Hard, Soft, SparseProduct
from tcpr.parser import parse_ast
from tcpr.schema import default_schema


class RetrievalQualityTests(unittest.TestCase):
    def test_metric_hand_calculation(self):
        metrics = binary_set_metrics(["a", "b"], ["b", "c"])
        self.assertEqual((metrics["tp"], metrics["fp"], metrics["fn"]), (1, 1, 1))
        self.assertEqual(metrics["precision"], 0.5)
        self.assertEqual(metrics["recall"], 0.5)
        self.assertEqual(metrics["f1"], 0.5)
        self.assertAlmostEqual(metrics["jaccard_set_error"], 2 / 3)
        self.assertTrue(binary_set_metrics([], []) ["exact_set_match"])

    def test_fixture_is_fixed_and_has_32_anchors(self):
        left = make_products(100, SEED)
        right = make_products(100, SEED)
        self.assertEqual(len(left), 100)
        self.assertEqual(len({row["id"] for row in left}), 100)
        self.assertEqual(sha256_json(product_payload(left)), sha256_json(product_payload(right)))
        self.assertEqual(sum(row["id"].startswith("anchor-") for row in left), 32)
        empty_features = [row for row in left if row["attrs"].get("features") == frozenset()]
        self.assertTrue(empty_features)
        self.assertIn("features", empty_features[0]["attrs"])
        self.assertNotIn("features", left[12]["attrs"])
        self.assertNotIn("gpu", left[8]["attrs"])

    def test_query_strata_and_coverage(self):
        audits = make_audit_queries()
        pressure = make_pressure_queries()
        self.assertEqual(len(audits), AUDIT_QUERY_COUNT)
        self.assertEqual(len(pressure), PRESSURE_QUERY_COUNT)
        self.assertEqual({len(q.hard) for q in pressure}, {1, 2, 4, 8})
        self.assertEqual({width: sum(len(q.hard) == width for q in pressure)
                          for width in (1, 2, 4, 8)}, {1: 50, 2: 50, 4: 50, 8: 50})
        operations = {node["op"] for query in audits for node in query.hard
                      if "attr" in node}
        self.assertTrue({"EQ", "NEQ", "IN", "NOT_IN", "RANGE", "GE", "LE",
                         "EXISTS", "CONTAINS", "SUPERSET"}.issubset(operations))

    def test_oracle_kleene_missing_and_nested_logic(self):
        missing = {"id": "missing", "attrs": {"price_cny": 7000}}
        eq_gpu = atom("gpu", "EQ", "rtx4060")
        self.assertEqual(OracleTruth.UNKNOWN,
                         __import__("benchmarks.tcpr_eval_common", fromlist=["eval_node"]).eval_node(missing["attrs"], eq_gpu))
        self.assertFalse(oracle_match(missing["attrs"], EvalQuery("q", "test", (compound("NOT", eq_gpu),), ())))
        self.assertTrue(oracle_match(missing["attrs"], EvalQuery(
            "q", "test", (compound("OR", eq_gpu, atom("price_cny", "GE", 7000)),), ())))

    def test_engine_matches_independent_oracle_and_candidate_contains_truth(self):
        raw_products = make_products(128, SEED)
        products = [SparseProduct(row["id"], row["attrs"]) for row in raw_products]
        schema = default_schema()
        retriever = Retriever(products, schema)
        # Include every audit operation, including multi-value CONTAINS and
        # SUPERSET, without using full_scan as the expected answer.
        for query in make_audit_queries():
            hard = [Hard(parse_ast(node, schema)) for node in query.hard]
            soft = [Soft(parse_ast(item["constraint"], schema), item["weight"])
                    for item in query.soft]
            result = retriever.search(hard, soft)
            expected, _ = oracle_truth(raw_products, query)
            actual = [hit.product.product_id for hit in result.hits]
            self.assertEqual(set(actual), set(expected), query.query_id)
            self.assertEqual(actual, expected, query.query_id)

    def test_soft_changes_order_not_membership(self):
        raw_products = make_products(128, SEED)
        products = [SparseProduct(row["id"], row["attrs"]) for row in raw_products]
        schema = default_schema()
        retriever = Retriever(products, schema)
        query = next(query for query in make_audit_queries() if query.query_id == "audit-37-mixed-soft-price")
        hard = [Hard(parse_ast(node, schema)) for node in query.hard]
        no_soft = retriever.search(hard)
        soft = [Soft(parse_ast(item["constraint"], schema), item["weight"])
                for item in query.soft]
        with_soft = retriever.search(hard, soft)
        self.assertEqual({hit.product.product_id for hit in no_soft.hits},
                         {hit.product.product_id for hit in with_soft.hits})
        self.assertNotEqual([hit.product.product_id for hit in no_soft.hits],
                            [hit.product.product_id for hit in with_soft.hits])


if __name__ == "__main__":
    unittest.main()
