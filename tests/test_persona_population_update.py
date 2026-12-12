import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from math import log, sqrt
from pathlib import Path
from unittest.mock import patch

from scripts import update_persona_population as calibration


class PersonaPopulationUpdateTest(unittest.TestCase):
    def test_normal_inverse_gamma_update_uses_ten_prior_observations(self):
        self.assertEqual(calibration.update([], 1, 2), (1, 2))
        mean, sd = calibration.update([2, -1], 1, 2)
        self.assertAlmostEqual(mean, 11 / 12)
        self.assertAlmostEqual(sd, sqrt((40 + 4.5 + 5 / 12) / 12))

    def test_read_shares_accepts_missing_values_in_reordered_columns_and_clamps_edges(self):
        shares = calibration.read_shares(io.StringIO("controller,delegator,marathoner,builder\n,25.5,100,0\n"))
        self.assertEqual(shares["controller"], [])
        self.assertAlmostEqual(shares["delegator"][0], log(25.5 / 74.5))
        self.assertAlmostEqual(shares["marathoner"][0], log(199))
        self.assertAlmostEqual(shares["builder"][0], -log(199))

    def test_read_shares_rejects_bad_columns_rows_and_numbers(self):
        for row in ("1,2,3", "1,2,3,4,5", "1,2,text,4", "1,2,nan,4", "1,2,-1,4", "1,2,101,4"):
            with self.subTest(row=row), self.assertRaises(ValueError):
                calibration.read_shares(io.StringIO(f"builder,delegator,controller,marathoner\n{row}\n"))
        with self.assertRaises(ValueError):
            calibration.read_shares(io.StringIO("builder,delegator,controller,controller\n1,2,3,4\n"))

    def test_script_prints_updated_parameters_without_modifying_the_frozen_method(self):
        source = calibration.card.DATA / "persona-populations.json"
        before = source.read_bytes()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "example.csv"
            path.write_text("builder,delegator,controller,marathoner\n50,,,\n", encoding="utf-8")
            output = io.StringIO()
            with patch.object(sys, "argv", ["update_persona_population", str(path)]), redirect_stdout(output):
                calibration.main()
        result = json.loads(output.getvalue())
        self.assertEqual(set(result), {"builder", "delegator", "controller", "marathoner"})
        self.assertAlmostEqual(result["builder"]["mean"], -10 * log(3) / 11)
        self.assertAlmostEqual(result["builder"]["sd"], sqrt((10 * .98**2 + 10 * log(3)**2 / 11) / 11))
        self.assertAlmostEqual(result["controller"]["mean"], -log(9))
        self.assertEqual(result["controller"]["sd"], 1.04)
        self.assertEqual(source.read_bytes(), before)
