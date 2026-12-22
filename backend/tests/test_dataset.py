import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "1797832421911-twiggy_genie_v1" / "twiggy_genie_v1"


class DatasetCheck(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        shutil.copytree(SOURCE, self.folder, dirs_exist_ok=True)

    def check(self):
        return subprocess.run(
            [sys.executable, str(ROOT / "backend/check_dataset.py"), str(self.folder)],
            capture_output=True, text=True,
        )

    def change(self, filename, field, value):
        path = self.folder / filename
        data = json.loads(path.read_text(encoding="utf-8"))
        data[0][field] = value
        path.write_text(json.dumps(data), encoding="utf-8")

    def expect_failure(self, reason):
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(reason, result.stderr)

    def test_original_catalogue_passes(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("3000 dishes", result.stdout)

    def test_duplicate_dish_id(self):
        self.change("dishes.json", "id", "D0002")
        self.expect_failure("dish IDs")

    def test_missing_restaurant(self):
        self.change("dishes.json", "restaurant_id", "R999")
        self.expect_failure("R999")

    def test_unbalanced_menu(self):
        self.change("dishes.json", "restaurant_id", "R002")
        self.expect_failure("25 dishes")

    def test_csv_price_drift(self):
        self.change("dishes.json", "price", 344)
        self.expect_failure("dishes.csv")

    def test_duplicate_intent(self):
        self.change("intents.json", "id", 2)
        self.expect_failure("intent IDs")

    def test_missing_csv(self):
        (self.folder / "restaurants.csv").unlink()
        self.expect_failure("restaurants.csv")
