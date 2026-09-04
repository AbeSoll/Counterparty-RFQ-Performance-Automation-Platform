"""
tests/test_bbg_extractor.py — Unit tests for Bloomberg BOP Extractor & Ingestion
"""
import unittest
from bbg_extractor import BloombergBOPExtractor


class TestBloombergBOPExtractor(unittest.TestCase):
    def setUp(self):
        self.extractor = BloombergBOPExtractor()
        self.tenors = ["Jan27", "Feb27", "Mar27", "Q127"]
        self.bands = ["-5", "-10"]

    def test_check_connection_returns_dict(self):
        status = self.extractor.check_connection()
        self.assertIsInstance(status, dict)
        self.assertIn("available", status)
        self.assertIn("connected", status)

    def test_parse_raw_bop_ids_list(self):
        raw_text = "BOP10001, BOP10002, BOP10003, BOP10004, BOP10005, BOP10006, BOP10007, BOP10008"
        result = self.extractor.parse_raw_bop_input(raw_text, active_tenors=self.tenors, active_bands=self.bands)

        self.assertTrue(result["success"])
        self.assertEqual(result["source"], "BOP_ID_LIST")
        self.assertEqual(len(result["benchmarks"]), 8)
        self.assertEqual(result["benchmarks"]["Jan27|-5"]["bop_id"], "BOP10001")
        self.assertEqual(result["benchmarks"]["Jan27|-10"]["bop_id"], "BOP10002")
        self.assertEqual(result["benchmarks"]["Feb27|-5"]["bop_id"], "BOP10003")
        self.assertEqual(result["benchmarks"]["Q127|-10"]["bop_id"], "BOP10008")

    def test_parse_ovml_table_paste(self):
        raw_table = """
        Jan27\t-5\t74.25\t69.25\t2.54\t74.25\t16:34:59\tBOP9901
        Jan27\t-10\t74.25\t64.25\t3.85\t74.25\t16:34:59\tBOP9902
        Feb27\t-5\t73.80\t68.80\t2.60\t73.80\t16:34:59\tBOP9903
        Feb27\t-10\t73.80\t63.80\t3.95\t73.80\t16:34:59\tBOP9904
        Mar27\t-5\t73.40\t68.40\t2.68\t73.40\t16:34:59\tBOP9905
        Mar27\t-10\t73.40\t63.40\t4.05\t73.40\t16:34:59\tBOP9906
        Q127\t-5\t73.82\t68.82\t2.61\t73.82\t16:34:59\tBOP9907
        Q127\t-10\t73.82\t63.82\t3.95\t73.82\t16:34:59\tBOP9908
        """
        result = self.extractor.parse_raw_bop_input(raw_table, active_tenors=self.tenors, active_bands=self.bands)

        self.assertTrue(result["success"])
        self.assertEqual(result["source"], "TABLE_PASTE")
        self.assertEqual(len(result["benchmarks"]), 8)

        jan5 = result["benchmarks"]["Jan27|-5"]
        self.assertEqual(jan5["atm_strike"], 74.25)
        self.assertEqual(jan5["lower_strike"], 69.25)
        self.assertEqual(jan5["premium"], 2.54)
        self.assertEqual(jan5["swap_ref"], 74.25)
        self.assertEqual(jan5["bop_id"], "BOP9901")

        q1_10 = result["benchmarks"]["Q127|-10"]
        self.assertEqual(q1_10["atm_strike"], 73.82)
        self.assertEqual(q1_10["lower_strike"], 63.82)
        self.assertEqual(q1_10["premium"], 3.95)
        self.assertEqual(q1_10["bop_id"], "BOP9908")

    def test_parse_ovml_table_preserves_premium_beyond_three_decimals(self):
        raw_table = """
        Jan27\t-5\t74.25\t69.25\t4.3527\t74.25\t16:34:59\tBOP9901
        Feb27\t-5\t73.80\t68.80\t2.1234\t73.80\t16:34:59\tBOP9902
        """

        result = self.extractor.parse_raw_bop_input(
            raw_table,
            active_tenors=self.tenors,
            active_bands=self.bands,
        )

        self.assertTrue(result["success"])
        self.assertEqual(result["benchmarks"]["Jan27|-5"]["premium"], 4.3527)
        self.assertEqual(result["benchmarks"]["Feb27|-5"]["premium"], 2.1234)


if __name__ == "__main__":
    unittest.main()
