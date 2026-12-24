"""仅使用合成数据，不读取真实账户。"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parent))
from collect import wallet


class Redaction(unittest.TestCase):
    def setUp(self):
        self.row = dict(currency="CNY", totalExact="1.125000001", total=1.125,
                        recharge=1, bonus=0.125, extra="NOT_FOR_STORAGE")
        self.data = dict(ok=True, checkedAt="2026-01-01T00:00:00.000Z",
                         wallets=[self.row, dict(currency="USD", extra="NOT_FOR_STORAGE")],
                         account="NOT_FOR_STORAGE")

    def read(self):
        return wallet(json.dumps(self.data).encode())

    def test_allowlist(self):
        result = self.read()
        self.assertNotIn("NOT_FOR_STORAGE", json.dumps(result))
        self.assertEqual(result["wallets"][0]["totalExact"], "1.125000001")
        self.assertEqual(len(result["wallets"]),1)

    def test_reject_failure(self):
        self.data["ok"] = False
        self.assertRaises(ValueError,self.read)

    def test_reject_unknown_amount(self):
        self.row["totalExact"] = "NOT_FOR_STORAGE"
        self.assertRaises(ValueError,self.read)

    def test_reject_duplicate(self):
        self.data["wallets"].append(self.row)
        self.assertRaises(ValueError,self.read)


if __name__ == "__main__":
    unittest.main(verbosity=2)
