"""Tests for quicken_investment_export_parser name-based column resolution."""
from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import pandas as pd

_QUICKEN_DIR = Path(__file__).resolve().parent.parent
if str(_QUICKEN_DIR) not in sys.path:
    sys.path.insert(0, str(_QUICKEN_DIR))

import quicken_investment_export_parser as mod

_FIXTURES = Path(__file__).resolve().parent / "fixtures"


class TestPortfolioColumnMapping(unittest.TestCase):
    def test_short_header_parses(self):
        path = _FIXTURES / "portfolio_short_header.csv"
        with redirect_stdout(io.StringIO()):
            df = mod.parse_and_clean_csv(str(path))
        self.assertGreater(len(df), 0)
        self.assertIn("market_value", df.columns)
        self.assertAlmostEqual(df["market_value"].sum(), 1552.40, places=2)
        symbols = set(df["symbol"].str.upper())
        self.assertIn("STOK", symbols)
        self.assertIn("CASH", symbols)
        cash_rows = df[df["symbol"] == "CASH"]
        self.assertFalse(cash_rows["type"].eq("nan").any())
        self.assertTrue((cash_rows["type"] == "Cash").all())
        self.assertNotIn("NAN", symbols)

    def test_long_header_parses(self):
        path = _FIXTURES / "portfolio_long_header.csv"
        with redirect_stdout(io.StringIO()):
            df = mod.parse_and_clean_csv(str(path))
        self.assertAlmostEqual(df["market_value"].sum(), 1552.40, places=2)

    def test_find_label_column(self):
        df = pd.DataFrame(columns=["", "Type", "Account", "Symbol", "Price"])
        self.assertEqual(mod._find_label_column(df, "Type"), "Type")
        self.assertEqual(mod._find_label_column(df, "Price"), "Price")
        with self.assertRaises(ValueError):
            mod._find_label_column(df, "MissingCol")

    def test_extract_raw_total_uses_market_value_column(self):
        path = _FIXTURES / "portfolio_short_header.csv"
        lines = mod._read_csv_lines(str(path))
        header_idx, header_line = mod._find_header_row(lines)
        total = mod.extract_raw_total(lines, header_idx, header_line)
        self.assertAlmostEqual(total, 1552.40, places=2)

    def test_group_order_cash_symbols(self):
        path = _FIXTURES / "portfolio_short_header.csv"
        with redirect_stdout(io.StringIO()):
            df = mod.parse_and_clean_csv(str(path))
            grouped = mod.group_and_order_positions(df)
        symbols = grouped.loc[grouped["symbol"] != "", "symbol"].tolist()
        self.assertEqual(symbols[0], "CASH")
        self.assertIn("STOK", symbols)


class TestRealExportOptional(unittest.TestCase):
    """Run only when the user's export path exists."""

    _REAL = Path.home() / "Downloads" / (
        "QDATAMNY - Investing - Portfolio Value - By Account - 2026-04-04.csv"
    )

    @unittest.skipUnless(_REAL.is_file(), "real Quicken export not present")
    def test_2026_04_04_export(self):
        with redirect_stdout(io.StringIO()):
            df = mod.parse_and_clean_csv(str(self._REAL))
        self.assertFalse(df["market_value"].isna().all())
        self.assertGreater(df["market_value"].sum(), 0)


if __name__ == "__main__":
    unittest.main()
