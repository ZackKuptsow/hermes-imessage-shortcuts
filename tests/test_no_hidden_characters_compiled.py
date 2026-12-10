"""No Python source here compiles to a constant holding a hidden character.

`setup.sh` scans the clone the gateway runs before it runs anything of it (dotfiles
`lib/scan-tree.sh`), and that scan reads every file, the `__pycache__` a test run leaves
behind included. A string literal such as a zero-width space written as an escape holds no
hidden character in the source and does hold one in the compiled file, so the scan passes
once, the tests run, and the next scan refuses the whole clone. A test that needs such a
character builds it when it runs (`chr(0x200B)`), which leaves only a number in the compiled
file.
"""

from __future__ import annotations

import re
import types
import unittest
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parent.parent
SKIPPED_DIRECTORIES = {".git", ".claude", "__pycache__"}


def character_class(*spans: tuple[int, int]) -> str:
    """A regular-expression class of the code points in *spans*, each end included."""
    return "[" + "".join(f"{re.escape(chr(first))}-{re.escape(chr(last))}" for first, last in spans) + "]"


# The characters the scan refuses, as code points: zero-width space and non-joiner, the
# bidirectional embeddings and overrides, two joiners in a row, the word joiner to the
# invisible operators, the bidirectional isolates, the byte-order mark, the tag block and the
# variation-selector supplement.
HIDDEN = re.compile("|".join((
    character_class((0x200B, 0x200C), (0x202A, 0x202E), (0x2060, 0x2064), (0x2066, 0x2069), (0xFEFF, 0xFEFF),
                    (0xE0000, 0xE007F), (0xE0100, 0xE01FF)),
    re.escape(chr(0x200D)) + "{2}",
)))


def text_constants(code: types.CodeType):
    """Every string and bytes constant *code* holds, nested code objects included."""
    for constant in code.co_consts:
        if isinstance(constant, types.CodeType):
            yield from text_constants(constant)
        elif isinstance(constant, str):
            yield constant
        elif isinstance(constant, bytes):
            yield constant.decode("utf-8", errors="ignore")
        elif isinstance(constant, (tuple, frozenset)):
            yield from (item for item in constant if isinstance(item, str))


def python_sources() -> list[Path]:
    return sorted(path for path in REPOSITORY.rglob("*.py")
                  if not SKIPPED_DIRECTORIES.intersection(path.relative_to(REPOSITORY).parts))


class CompiledSourcesTest(unittest.TestCase):
    def test_the_walk_finds_the_plugins_and_the_tests(self):
        names = {path.relative_to(REPOSITORY).parts[0] for path in python_sources()}
        self.assertTrue({"imessage-shortcuts", "imessage-questions", "tests"} <= names)

    def test_the_pattern_finds_a_hidden_character_and_passes_one_joiner(self):
        self.assertTrue(HIDDEN.search("a" + chr(0x200B) + "b"))
        self.assertTrue(HIDDEN.search(chr(0xE0041)))
        self.assertTrue(HIDDEN.search(chr(0x200D) * 2))
        self.assertIsNone(HIDDEN.search("a" + chr(0x200D) + "b"))

    def test_no_source_compiles_to_a_constant_holding_a_hidden_character(self):
        for path in python_sources():
            code = compile(path.read_text(encoding="utf-8"), str(path), "exec")
            holding = [constant for constant in text_constants(code) if HIDDEN.search(constant)]
            with self.subTest(source=str(path.relative_to(REPOSITORY))):
                self.assertEqual(len(holding), 0, "build the character when the test runs, with chr()")


if __name__ == "__main__":
    unittest.main()
