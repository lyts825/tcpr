import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from tcpr.engine import Retriever
from tcpr.index import InMemoryIndex
from tcpr.model import AND, OR, NOT, Constraint, ConstraintKind, Hard, Soft, SparseProduct, TriValue
from tcpr.normalizer import normalize_product
from tcpr.optimizer import UnsatisfiableQuery, optimize
from tcpr.parser import QueryError, parse_ast, parse_text
from tcpr.schema import SchemaError, default_schema
from tcpr.validator import project, validate


class TCPRTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = default_schema()
        cls.products = [normalize_product(x, cls.schema) for x in [
            {"id": "a", "price": "6999 元", "ram": "32 GB", "storage": "1 TB", "gpu": "RTX 4060", "os": "Windows 11", "features": ["雷电", "指纹"]},
            {"id": "b", "price": "8999 元", "ram": "64 GB", "storage": "1 TB", "gpu": "RTX 4070", "os": "Windows 11"},
            {"id": "missing", "price": "7000 元", "ram": "32 GB", "storage": "512 GB", "os": "Windows 11"},
        ]]
        cls.retriever = Retriever(cls.products, cls.schema)

    def test_schema_alias_units_and_sparse(self):
        self.assertEqual(self.products[0].attrs["ram_mb"], 32768)
        self.assertEqual(self.products[0].attrs["storage_gb"], 1024)
        self.assertEqual(self.products[0].attrs["gpu"], "rtx4060")
        self.assertNotIn("brand", self.products[0].attrs)
        with self.assertRaises(SchemaError):
            self.schema.normalize_value("ram", "3 XB")

    def test_kleene_logic_and_missing(self):
        missing_gpu = Constraint.atom("gpu", ConstraintKind.EQ, "rtx4060")
        self.assertIs(validate(self.products[2], missing_gpu), TriValue.UNKNOWN)
        self.assertIs(TriValue.UNKNOWN & TriValue.FALSE, TriValue.FALSE)
        self.assertIs(TriValue.UNKNOWN | TriValue.TRUE, TriValue.TRUE)
        self.assertIs(NOT(missing_gpu).evaluate(self.products[2]), TriValue.UNKNOWN)

    def test_all_atomic_operators(self):
        p = self.products[0]
        checks = [
            (ConstraintKind.EQ, "rtx4060", True), (ConstraintKind.NEQ, "rtx4070", True),
            (ConstraintKind.IN, frozenset({"rtx4060", "rtx4070"}), True),
            (ConstraintKind.NOT_IN, frozenset({"integrated"}), True),
            (ConstraintKind.RANGE, (30000, 40000), True), (ConstraintKind.GE, 32000, True),
            (ConstraintKind.LE, 33000, True), (ConstraintKind.EXISTS, None, True),
            (ConstraintKind.CONTAINS, "thunderbolt", True),
            (ConstraintKind.SUPERSET, frozenset({"thunderbolt", "fingerprint"}), True),
        ]
        for kind, value, expected in checks:
            if kind is ConstraintKind.RANGE:
                c = Constraint.atom("ram_mb", kind, *value)
            elif kind is ConstraintKind.EXISTS:
                c = Constraint.atom("ram_mb", kind)
            elif kind in {ConstraintKind.CONTAINS, ConstraintKind.SUPERSET}:
                c = Constraint.atom("features", kind, value)
            else:
                c = Constraint.atom("gpu" if kind not in {ConstraintKind.GE, ConstraintKind.LE} else "ram_mb", kind, value)
            self.assertIs(validate(p, c), TriValue.TRUE, kind)

    def test_ast_parser_and_text_parser(self):
        q = parse_ast({"op": "AND", "children": [
            {"attr": "ram", "op": "GE", "value": {"value": 32, "unit": "GB"}},
            {"attr": "gpu", "op": "IN", "value": ["RTX 4060"]},
        ]}, self.schema)
        self.assertEqual(q.evaluate(self.products[0]), TriValue.TRUE)
        hard, soft = parse_text("内存>=32 GB 且 价格<=8000 元", self.schema)
        self.assertEqual(len(hard), 2)
        self.assertFalse(soft)

    def test_chinese_relations_g_units_and_soft(self):
        hard, soft = parse_text("内存至少 16G 且 存储不低于512GB 且 显卡=4060", self.schema)
        self.assertEqual([item.constraint.kind for item in hard],
                         [ConstraintKind.GE, ConstraintKind.GE, ConstraintKind.EQ])
        self.assertEqual(hard[0].constraint.value, 16 * 1024)
        self.assertEqual(hard[1].constraint.value, 512)
        self.assertEqual(hard[2].constraint.value, "rtx4060")
        self.assertFalse(soft)

        hard, soft = parse_text("价格最好 8000 以内", self.schema)
        self.assertFalse(hard)
        self.assertEqual(len(soft), 1)
        self.assertIs(soft[0].constraint.kind, ConstraintKind.LE)
        self.assertEqual(soft[0].constraint.value, 8000)

        hard, _ = parse_text("内存16g以上", self.schema)
        self.assertIs(hard[0].constraint.kind, ConstraintKind.GE)
        with self.assertRaises(QueryError):
            parse_text("显卡4060以上", self.schema)

    def test_or_not_candidates_match_full_scan_and_unknown_is_excluded(self):
        gpu_4060 = Constraint.atom("gpu", ConstraintKind.EQ, "rtx4060")
        gpu_4070 = Constraint.atom("gpu", ConstraintKind.EQ, "rtx4070")
        missing_gpu = Constraint.atom("gpu", ConstraintKind.EQ, "rtx4060")
        queries = [
            [Hard(OR(gpu_4060, gpu_4070))],
            [Hard(NOT(missing_gpu))],
            [Hard(OR(NOT(missing_gpu), Constraint.atom("ram_mb", ConstraintKind.GE, 65536)))],
        ]
        for hard in queries:
            indexed = self.retriever.search(hard)
            full = self.retriever.full_scan(hard)
            self.assertEqual({x.product.product_id for x in indexed.hits},
                             {x.product.product_id for x in full.hits})
        self.assertEqual({x.product.product_id for x in self.retriever.search([Hard(NOT(missing_gpu))]).hits},
                         {"b"})

    def test_optimizer_conflict(self):
        with self.assertRaises(UnsatisfiableQuery):
            optimize(AND(Constraint.atom("ram_mb", ConstraintKind.GE, 32768),
                          Constraint.atom("ram_mb", ConstraintKind.LE, 16384)), self.schema)
        with self.assertRaises(UnsatisfiableQuery):
            optimize(AND(Constraint.atom("gpu", ConstraintKind.EQ, "rtx4060"),
                         Constraint.atom("gpu", ConstraintKind.IN, frozenset({"rtx4070"}))), self.schema)

    def test_optimizer_intersects_exact_domains(self):
        optimized = optimize(AND(
            Constraint.atom("gpu", ConstraintKind.IN, frozenset({"rtx4060", "rtx4070"})),
            Constraint.atom("gpu", ConstraintKind.IN, frozenset({"rtx4060", "integrated"})),
            Constraint.atom("gpu", ConstraintKind.NEQ, "integrated"),
        ), self.schema)
        self.assertEqual(len(optimized.atoms), 1)
        self.assertIs(optimized.atoms[0].kind, ConstraintKind.EQ)
        self.assertEqual(optimized.atoms[0].value, "rtx4060")

    def test_index_matches_full_scan_and_projection(self):
        hard = [Hard(Constraint.atom("ram_mb", ConstraintKind.GE, 32768)),
                Hard(Constraint.atom("gpu", ConstraintKind.IN, frozenset({"rtx4060", "rtx4070"}))),
                Hard(Constraint.atom("os", ConstraintKind.EXISTS))]
        indexed = self.retriever.search(hard)
        full = self.retriever.full_scan(hard)
        self.assertEqual([x.product.product_id for x in indexed.hits], ["a", "b"])
        self.assertEqual({x.product.product_id for x in indexed.hits}, {x.product.product_id for x in full.hits})
        for product in self.products:
            q = AND(*(x.constraint for x in hard))
            self.assertEqual(validate(product, q), validate(project(product, q), q))

    def test_soft_only_ranks(self):
        hard = [Hard(Constraint.atom("ram_mb", ConstraintKind.GE, 32768))]
        soft = [Soft(Constraint.atom("price_cny", ConstraintKind.LE, 8000), 1.0)]
        result = self.retriever.search(hard, soft)
        self.assertEqual({x.product.product_id for x in result.hits}, {"a", "b", "missing"})
        self.assertEqual(result.hits[0].product.product_id, "a")

    def test_negative_candidates_exclude_missing_rows(self):
        neq = self.retriever.search([
            Hard(Constraint.atom("gpu", ConstraintKind.NEQ, "rtx4060"))
        ])
        negated = self.retriever.search([
            Hard(NOT(Constraint.atom("gpu", ConstraintKind.EQ, "rtx4060")))
        ])
        self.assertEqual(neq.plan["candidate_count"], 1)
        self.assertEqual(negated.plan["candidate_count"], 1)
        self.assertEqual([hit.product.product_id for hit in neq.hits], ["b"])
        self.assertEqual([hit.product.product_id for hit in negated.hits], ["b"])

    def test_empty_collection_presence_survives_index_round_trip(self):
        products = [
            SparseProduct("empty", {"features": frozenset()}),
            SparseProduct("filled", {"features": frozenset({"thunderbolt"})}),
            SparseProduct("missing", {}),
        ]
        index = InMemoryIndex(products)
        hydrated = InMemoryIndex.from_payload(products, index.to_payload())
        retriever = Retriever(products, self.schema, hydrated)
        result = retriever.search([
            Hard(Constraint.atom("features", ConstraintKind.EXISTS))
        ])
        self.assertEqual(result.plan["candidate_count"], 2)
        self.assertEqual({hit.product.product_id for hit in result.hits}, {"empty", "filled"})

    def test_unsat_plan(self):
        result = self.retriever.search([Hard(Constraint.atom("ram_mb", ConstraintKind.GE, 32768)),
                                        Hard(Constraint.atom("ram_mb", ConstraintKind.LE, 16384))])
        self.assertEqual(result.plan["status"], "UNSAT")


if __name__ == "__main__":
    unittest.main()
