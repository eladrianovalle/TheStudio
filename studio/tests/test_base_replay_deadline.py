import json

from impl_loop import STUDIO_ROOT
from test_red_on_base import GATE_CONFIG, VALUE_TEST, Unit, record_file, run_impl_loop


def test_a_unit_whose_new_tests_pass_on_base_is_held(tmp_path):
    unit = Unit(tmp_path)
    entry = STUDIO_ROOT / "impl_loop.py"
    launched = run_impl_loop(entry, unit.repo, str(unit.repo / GATE_CONFIG), "--branch", "impl/demo", "--unit", "demo")
    assert launched.returncode == 0, launched.stderr
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")

    checked = run_impl_loop(entry, unit.repo, "--check")

    assert checked.returncode == 1
    report = json.loads(checked.stdout)
    assert report["clean"] is False
    assert [problem["name"] for problem in report["problems"]] == ["tests-pass-on-base"]
    assert (
        f"tests-pass-on-base: every new case in tests/test_value.py passed on {unit.base_sha[:7]}, "
        "the commit this unit started from.\n"
        "  Fix: rebuild from the unit base with a new test that fails there, or first declare "
        "`- **No new behavior:** <reason>` in its approved spec.\n"
        "  See studio/commands/forge.md (`motora prompt forge` prints it)"
    ) in checked.stderr
    assert record_file(unit.repo).exists()
