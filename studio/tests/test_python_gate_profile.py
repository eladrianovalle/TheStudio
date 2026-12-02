import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import impl_loop  # noqa: E402
import setup  # noqa: E402


class PythonGateProfileTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "conftest.py").write_text("", encoding="utf-8")
        self.addCleanup(self._tmp.cleanup)

    def test_no_mutmut_config_switches_the_gate_off(self):
        profile = impl_loop.resolve_profile(self.root)
        self.assertFalse(
            profile.require_mutation_check,
            "A repo that never told mutmut what to mutate was offered the mutation gate "
            "anyway. That gate cannot pass, and it fails on the unit being built rather "
            "than on the missing config.",
        )
        self.assertEqual(profile.test_command, "pytest -q")
        self.assertEqual(profile.static_checks, ("ruff check {paths}",))

    def test_the_gate_is_off_with_a_note_saying_how_to_turn_it_on(self):
        profile = impl_loop.resolve_profile(self.root)
        self.assertIn("paths_to_mutate", profile.mutation_note)
        self.assertIn("require_mutation_check", profile.mutation_note)

    def test_the_written_config_carries_that_note(self):
        profile = impl_loop.resolve_profile(self.root)
        written = setup._format_loop_toml(profile, self.root)
        self.assertIn("paths_to_mutate", written)
        self.assertIn("require_mutation_check = false", written)

    def test_mutation_command_is_written_even_when_the_gate_is_off(self):
        profile = impl_loop.resolve_profile(self.root)
        self.assertEqual(profile.mutation_command, "mutmut run")
        self.assertIn('mutation_command = "mutmut run"', setup._format_loop_toml(profile, self.root))

    def test_setup_cfg_paths_to_mutate_turns_the_gate_on(self):
        (self.root / "setup.cfg").write_text(
            "[mutmut]\npaths_to_mutate=studio/\n", encoding="utf-8"
        )
        profile = impl_loop.resolve_profile(self.root)
        self.assertTrue(profile.require_mutation_check)
        self.assertEqual(profile.mutation_note, "")

    def test_pyproject_paths_to_mutate_turns_the_gate_on(self):
        (self.root / "pyproject.toml").write_text(
            '[tool.mutmut]\npaths_to_mutate = ["src/"]\n', encoding="utf-8"
        )
        self.assertTrue(impl_loop.resolve_profile(self.root).require_mutation_check)

    def test_a_mutmut_section_without_paths_does_not(self):
        (self.root / "setup.cfg").write_text(
            "[mutmut]\nrunner=python -m pytest -q\n", encoding="utf-8"
        )
        self.assertFalse(impl_loop.resolve_profile(self.root).require_mutation_check)

    def test_a_mutmut_config_module_alone_does_not(self):
        (self.root / "mutmut_config.py").write_text(
            "def pre_mutation(context):\n    pass\n", encoding="utf-8"
        )
        self.assertFalse(impl_loop.resolve_profile(self.root).require_mutation_check)

    def test_the_setting_commented_out_does_not_count(self):
        (self.root / "setup.cfg").write_text(
            "# [mutmut]\n# paths_to_mutate=studio/\n", encoding="utf-8"
        )
        self.assertFalse(impl_loop.resolve_profile(self.root).require_mutation_check)

    def test_the_words_inside_a_pyproject_string_do_not_count(self):
        (self.root / "pyproject.toml").write_text(
            '[project]\nname = "x"\ndescription = "see [tool.mutmut] paths_to_mutate for details"\n',
            encoding="utf-8",
        )
        self.assertFalse(impl_loop.resolve_profile(self.root).require_mutation_check)

    def test_a_pyproject_without_a_mutmut_section_does_not(self):
        (self.root / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
        self.assertFalse(impl_loop.resolve_profile(self.root).require_mutation_check)

    def test_an_unparsable_config_file_does_not_turn_the_gate_on(self):
        (self.root / "setup.cfg").write_bytes(b"\xff\xfe[mutmut]\x00")
        self.assertFalse(impl_loop.resolve_profile(self.root).require_mutation_check)

    def test_a_malformed_pyproject_does_not_turn_the_gate_on(self):
        (self.root / "pyproject.toml").write_text(
            '[tool.mutmut\npaths_to_mutate = ["src/"]\n', encoding="utf-8"
        )
        self.assertFalse(impl_loop.resolve_profile(self.root).require_mutation_check)

    def test_an_empty_setting_is_not_configuration(self):
        for value in ("", "   "):
            with self.subTest(value=repr(value)):
                (self.root / "setup.cfg").write_text(
                    f"[mutmut]\npaths_to_mutate={value}\n", encoding="utf-8"
                )
                self.assertFalse(impl_loop.resolve_profile(self.root).require_mutation_check)

    def test_an_empty_setting_reads_the_same_in_both_formats(self):
        (self.root / "setup.cfg").unlink(missing_ok=True)
        for value in ('""', "[]", '[" "]'):
            with self.subTest(value=value):
                (self.root / "pyproject.toml").write_text(
                    f"[tool.mutmut]\npaths_to_mutate = {value}\n", encoding="utf-8"
                )
                self.assertFalse(impl_loop.resolve_profile(self.root).require_mutation_check)

    def test_the_probe_looks_where_the_stack_was_detected(self):
        repo_root = Path(__file__).resolve().parent.parent.parent
        studio_dir = repo_root / "studio"

        self.assertEqual(
            impl_loop.resolve_profile(repo_root).stacks, (),
            "This repository's top level is expected to carry no stack marker. If one has "
            "been added, move this assertion rather than deleting it: what it guards is that "
            "the gate question is only ever asked of a directory where a stack was found.",
        )
        self.assertEqual(impl_loop.resolve_profile(studio_dir).stacks, ("python",))
        self.assertTrue(impl_loop.resolve_profile(studio_dir).require_mutation_check)

    def test_a_value_that_is_not_a_path_is_not_configuration(self):
        for value in ("{}", "0", "true", "1979-05-27"):
            with self.subTest(value=value):
                (self.root / "pyproject.toml").write_text(
                    f"[tool.mutmut]\npaths_to_mutate = {value}\n", encoding="utf-8"
                )
                self.assertFalse(impl_loop.resolve_profile(self.root).require_mutation_check)

    def test_a_percent_in_a_path_does_not_crash_the_probe(self):
        (self.root / "setup.cfg").write_text(
            "[mutmut]\npaths_to_mutate=src/%s\n", encoding="utf-8"
        )
        self.assertTrue(impl_loop.resolve_profile(self.root).require_mutation_check)

    def test_studio_itself_still_gets_the_gate(self):
        studio_root = Path(__file__).resolve().parent.parent
        self.assertTrue(impl_loop.resolve_profile(studio_root).require_mutation_check)


if __name__ == "__main__":
    unittest.main()
