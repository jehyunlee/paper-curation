"""validate_papers flags a bold that a cut-off generation left open."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from validate_papers import _unclosed_bold  # noqa: E402


class UnclosedBoldTests(unittest.TestCase):
    def test_cut_off_bold_is_flagged(self):
        self.assertTrue(_unclosed_bold("- **Approach"))
        self.assertTrue(_unclosed_bold("- **Why**: 이유이며 **핵심 병목"))

    def test_closed_bold_passes(self):
        self.assertFalse(_unclosed_bold("- **Approach**: agent가 TS 후보를 만든다."))

    def test_literal_double_asterisk_after_a_word_passes(self):
        # Basis-set notation: "**" before a space or the line end cannot open bold.
        line = "- **Approach**: 외부 B3LYP/6-311G** verifier가 검증한다."
        self.assertFalse(_unclosed_bold(line))
        self.assertFalse(_unclosed_bold("B3LYP/6-311G**"))

    def test_math_and_statistics_notation_passes(self):
        for line in ("f**(x) = f(x)를 보인다", "결합확률 P(N*, N**)를 비교", "ρ=+0.91**, 음의 상관",
                     '"**"→"*" 병합', "*** p < 0.001."):
            self.assertFalse(_unclosed_bold(line), line)

    def test_open_bold_after_literal_notation_is_still_flagged(self):
        self.assertTrue(_unclosed_bold("N** 이후 **잘린 강조"))


if __name__ == "__main__":
    unittest.main()
