"""Comprehensive tests for budget_app service and CLI."""

from __future__ import annotations

import csv
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from budget_app.cli import main as cli_main
from budget_app.errors import ConflictError, NotFoundError, ValidationError
from budget_app.repository import DEFAULT_CATEGORIES
from budget_app.service import BudgetService

REPO_ROOT = Path(__file__).resolve().parent.parent


class BudgetServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name) / "data"
        self.service = BudgetService.from_data_dir(self.data_dir)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_initialize_creates_three_jsonl_files_and_default_categories(self) -> None:
        self.service.initialize()
        self.assertTrue((self.data_dir / "transactions.jsonl").exists())
        self.assertTrue((self.data_dir / "categories.jsonl").exists())
        self.assertTrue((self.data_dir / "budgets.jsonl").exists())

        cats = [c.name for c in self.service.list_categories()]
        self.assertEqual(cats, list(DEFAULT_CATEGORIES))

    def test_add_list_and_persistence_across_reload(self) -> None:
        tx1 = self.service.add_transaction("2024-01-10", "expense", "food", 12000, "점심", "meal")
        tx2 = self.service.add_transaction("2024-01-15", "income", "salary", 3000000, "월급", "pay,jan")
        tx3 = self.service.add_transaction("2024-01-12", "expense", "transport", 20000, "교통비")

        reloaded = BudgetService.from_data_dir(self.data_dir)
        listed = reloaded.list_transactions(limit=2)
        self.assertEqual([tx.id for tx in listed], [tx2.id, tx3.id])
        self.assertEqual(listed[0].tags, ["pay", "jan"])
        self.assertEqual(tx1.id, "TX-000001")

    def test_search_filters_and_generator_streaming(self) -> None:
        self.service.add_transaction("2024-01-05", "expense", "food", 8000, "김밥 점심", "meal,quick")
        self.service.add_transaction("2024-01-15", "expense", "food", 15000, "저녁 파스타", "meal")
        self.service.add_transaction("2024-01-20", "income", "salary", 3000000, "월급", "pay")
        self.service.add_transaction("2024-02-01", "expense", "food", 9000, "점심 라면", "meal")

        stream = self.service.stream_filtered_transactions(
            date_from="2024-01-01",
            date_to="2024-01-31",
            category="food",
            tx_type="expense",
            query="점심",
            tag="quick",
        )
        self.assertTrue(hasattr(stream, "__next__"))
        results = list(stream)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].amount, 8000)

        jan_food = self.service.search_transactions(
            date_from="2024-01-01",
            date_to="2024-01-31",
            category="food",
        )
        self.assertEqual([t.date for t in jan_food], ["2024-01-15", "2024-01-05"])

    def test_update_and_delete_atomic_and_missing_id(self) -> None:
        tx = self.service.add_transaction("2024-01-15", "expense", "food", 15000, "점심", "meal")
        updated = self.service.update_transaction(
            tx.id,
            amount=18000,
            memo="특선 점심",
            tags="meal,company",
        )
        self.assertEqual(updated.amount, 18000)
        self.assertEqual(updated.memo, "특선 점심")
        self.assertEqual(updated.tags, ["meal", "company"])

        reloaded = BudgetService.from_data_dir(self.data_dir)
        self.assertEqual(reloaded.get_transaction(tx.id).amount, 18000)

        deleted = reloaded.delete_transaction(tx.id)
        self.assertEqual(deleted.id, tx.id)
        self.assertEqual(reloaded.list_transactions(), [])

        with self.assertRaises(NotFoundError):
            reloaded.delete_transaction("TX-999999")
        with self.assertRaises(NotFoundError):
            reloaded.get_transaction("TX-999999")

    def test_summary_and_budget_overrun(self) -> None:
        self.service.add_transaction("2024-01-01", "income", "salary", 3000000, "월급")
        self.service.add_transaction("2024-01-03", "expense", "rent", 150000, "월세")
        self.service.add_transaction("2024-01-05", "expense", "food", 45000, "식비")
        self.service.add_transaction("2024-01-08", "expense", "transport", 20000, "교통")
        self.service.set_budget("2024-01", 200000)

        summary = self.service.summarize_month("2024-01", top_n=2)
        self.assertTrue(summary.has_data)
        self.assertEqual(summary.total_income, 3000000)
        self.assertEqual(summary.total_expense, 215000)
        self.assertEqual(summary.balance, 2785000)
        self.assertEqual([(c.category, c.amount) for c in summary.top_expenses], [("rent", 150000), ("food", 45000)])
        self.assertEqual(summary.budget_amount, 200000)
        self.assertAlmostEqual(summary.usage_rate or 0.0, 107.5)
        self.assertEqual(summary.over_budget_amount, 15000)

        empty_summary = self.service.summarize_month("2024-03")
        self.assertFalse(empty_summary.has_data)

    def test_category_add_and_remove_blocked_when_in_use(self) -> None:
        self.service.add_category("hobby")
        self.assertIn("hobby", [c.name for c in self.service.list_categories()])

        tx = self.service.add_transaction("2024-01-10", "expense", "hobby", 30000, "책")
        with self.assertRaises(ConflictError):
            self.service.remove_category("hobby")

        self.service.delete_transaction(tx.id)
        removed = self.service.remove_category("hobby")
        self.assertEqual(removed.name, "hobby")
        self.assertNotIn("hobby", [c.name for c in self.service.list_categories()])

    def test_export_and_import_csv_with_partial_invalid_rows(self) -> None:
        self.service.add_transaction("2024-01-15", "expense", "food", 15000, "점심", "meal,solo")
        self.service.add_transaction("2024-02-01", "expense", "food", 9000, "2월")

        with self.assertRaises(ValidationError):
            self.service.export_csv(self.data_dir / "bad.csv")

        out_csv = self.data_dir / "export_jan.csv"
        exported_count = self.service.export_csv(out_csv, month="2024-01")
        self.assertEqual(exported_count, 1)

        with out_csv.open("r", encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["date"], "2024-01-15")
        self.assertEqual(rows[0]["tags"], "meal,solo")

        import_csv_path = self.data_dir / "import.csv"
        import_csv_path.write_text(
            "date,type,category,amount,memo,tags\n"
            "2024-03-01,expense,food,12000,정상행,lunch\n"
            "2024-13-40,expense,food,12000,잘못된날짜,err\n"
            "2024-03-02,expense,unknown_cat,5000,없는카테고리,\n"
            "2024-03-03,income,salary,-100,음수금액,\n"
            "2024-03-04,income,salary,500000,보너스,\"pay,bonus\"\n",
            encoding="utf-8",
        )

        result = self.service.import_csv(import_csv_path)
        self.assertEqual(result.imported, 2)
        self.assertEqual(result.skipped, 3)
        self.assertEqual(len(result.errors), 3)

        march = self.service.search_transactions(date_from="2024-03-01", date_to="2024-03-31")
        self.assertEqual(len(march), 2)
        self.assertEqual(march[0].tags, ["pay", "bonus"])


class BudgetCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name) / "data"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run_subprocess(
        self, args: list[str], stdin_text: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        return subprocess.run(
            [sys.executable, "-m", "budget_app", "--data-dir", str(self.data_dir), *args],
            cwd=str(REPO_ROOT),
            input=stdin_text,
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=env,
        )

    def test_cli_end_to_end_interactive_add_update_and_summary(self) -> None:
        add_proc = self._run_subprocess(
            ["add"],
            stdin_text="2024-13-40\n2024-01-15\nexpense\nfood\n15000\n점심\nmeal\n",
        )
        self.assertEqual(add_proc.returncode, 0, msg=add_proc.stderr)
        self.assertIn("[오류]", add_proc.stderr)
        self.assertIn("[힌트]", add_proc.stderr)
        self.assertIn("[저장 완료] id=TX-000001", add_proc.stdout)

        update_proc = self._run_subprocess(
            ["update", "--id", "TX-000001"],
            stdin_text="\n\n\n20000\n저녁\n-\n",
        )
        self.assertEqual(update_proc.returncode, 0, msg=update_proc.stderr)
        self.assertIn("[수정 완료] id=TX-000001", update_proc.stdout)

        budget_proc = self._run_subprocess(["budget", "set", "--month", "2024-01", "--amount", "10000"])
        self.assertEqual(budget_proc.returncode, 0, msg=budget_proc.stderr)

        summary_proc = self._run_subprocess(["summary", "--month", "2024-01", "--top", "3"])
        self.assertEqual(summary_proc.returncode, 0, msg=summary_proc.stderr)
        self.assertIn("총 지출: 20000원", summary_proc.stdout)
        self.assertIn("[경고]", summary_proc.stdout)

    def test_cli_errors_have_nonzero_exit_code_and_no_traceback(self) -> None:
        for bad_args in (
            ["delete", "--id", "TX-999999"],
            ["summary", "--month", "2024-13"],
            ["category", "remove", "--name", "nonexistent"],
            ["export", "--out", "out.csv"],
            ["import", "--from", str(self.data_dir / "missing.csv")],
            ["unknown_cmd"],
        ):
            proc = self._run_subprocess(bad_args)
            self.assertNotEqual(proc.returncode, 0, msg=f"Expected failure for {bad_args}")
            self.assertNotIn("Traceback", proc.stderr)
            self.assertNotIn("Traceback", proc.stdout)
            self.assertNotIn("WARNING:", proc.stderr)
            self.assertIn("[오류]", proc.stderr)
            self.assertIn("[힌트]", proc.stderr)

    def test_cli_help_succeeds(self) -> None:
        buf = io.StringIO()
        with patch("sys.stdout", buf):
            with self.assertRaises(SystemExit) as ctx:
                cli_main(["--help"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("budget_app", buf.getvalue())

    def test_jsonl_file_format_valid(self) -> None:
        self._run_subprocess(["budget", "set", "--month", "2024-01", "--amount", "500000"])
        lines = (self.data_dir / "budgets.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0]), {"month": "2024-01", "amount": 500000})


if __name__ == "__main__":
    unittest.main()
