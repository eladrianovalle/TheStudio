import copy
import json
import re
import shutil
from collections import Counter

import pytest

import editor_results as measurement
from test_enforced_rules import JUDGED

OUTCOMES = {"caught", "missed", "repaired", "passed", "false_alarm"}
RESULTS_FILE = "studio/evals/forge_editor/results.json"


def not_measured(provider):
    return (f"{provider} is not measured for the current editor. "
            f"Run `python studio/editor_measure.py run --provider {provider}` from a terminal.")


def check_run_shape(run, provider, names):
    for row in run["cases"]:
        assert row["outcome"] in OUTCOMES, (
            f"{provider}: run {run['run_id']} has case {row['case']} with outcome {row['outcome']}"
        )
        if row.get("ruled"):
            assert row.get("note", "").strip(), f"{provider}: run {run['run_id']} rules case {row['case']} with no note"
    repeated = [name for name, count in Counter(row["case"] for row in run["cases"]).items() if count > 1]
    assert not repeated, f"{provider}: run {run['run_id']} repeats {', '.join(repeated)}"
    assert Counter(row["case"] for row in run["cases"]) == Counter(names), (
        f"{provider}: run {run['run_id']} is missing a case or has an extra one"
    )


def check_mark(results, provider, names):
    mark = results["mark"].get(provider)
    assert mark, f"{provider} has no mark"
    ids = mark["baseline_runs"]
    assert len(ids) == len(set(ids)) == 2, f"{provider}'s mark needs two distinct baseline runs, not {ids}"
    by_id = {run["run_id"]: run for run in results["runs"]}
    for run_id in ids:
        assert run_id in by_id, f"{provider}'s baseline run {run_id} is not recorded"
        measured_on = by_id[run_id].get("provider")
        assert measured_on == provider, (
            f"{provider}'s baseline run {run_id} was measured on {measured_on or 'no provider'}"
        )
        check_run_shape(by_id[run_id], provider, names)
    first, second = (by_id[run_id] for run_id in ids)
    for key in ("prompt_fingerprint", "cases_fingerprint"):
        assert first[key] == second[key], f"{provider}'s baseline runs differ in {key}"
    return mark


def check_link(results, providers, linked):
    assert results["judge"] == measurement.JUDGE
    assert (results["mark"] is not None) == linked, "Set the marks and the editor rule's results link together"
    if results["mark"] is not None:
        assert set(results["mark"]) == set(providers), f"Marks are set for {sorted(results['mark'])}, not {sorted(providers)}"


def check_provider(results, provider, current, names):
    runs = measurement.pooled_runs(results, provider, current)
    suspension = measurement.editor_suspension(results, provider)
    if not runs and suspension is not None:
        check_mark(results, provider, names)
        return
    assert runs, not_measured(provider)
    for run in runs:
        check_run_shape(run, provider, names)
    mark = check_mark(results, provider, names)
    judgment = measurement.pooled_judgment(runs, mark)
    pooled_ids = [run["run_id"] for run in runs]
    run_ids = ", ".join(pooled_ids)
    runs_word = "run" if len(runs) == 1 else "runs"
    measured = (
        f"{provider}: {runs_word} {run_ids} measured {judgment['missed']} missed and {judgment['false_alarms']} "
        f"false alarms in all, against its mark of {judgment['allowed_missed']} and "
        f"{judgment['allowed_false_alarms']} for {len(runs)} {runs_word}"
    )
    if judgment["within"]:
        assert suspension is None, (
            f"{measured}, so it is within its mark but still suspended as the /motora:forge editor. "
            f"Lift the suspension: remove {provider} from \"suspended\" in {RESULTS_FILE}"
        )
    else:
        assert suspension is not None and suspension["run_ids"] == pooled_ids, (
            f"{measured}. Suspend it as the /motora:forge editor on exactly these runs: "
            f"\"suspended\": {{\"{provider}\": {json.dumps(pooled_ids)}}} in {RESULTS_FILE}"
        )


def check_gate(results, current, names, linked):
    check_link(results, current["providers"], linked)
    if results["mark"] is None:
        return
    failures = []
    for provider, provider_current in current["providers"].items():
        try:
            check_provider(results, provider, {**provider_current, "cases_fingerprint": current["cases_fingerprint"]}, names)
        except AssertionError as failure:
            failures.append(str(failure))
    assert not failures, "\n".join(failures)


def editor_row():
    row, = [r for r in JUDGED if r.rule == measurement.RULE]
    return row


def test_tracked_marks_match_rule():
    row = editor_row()
    path = measurement.DATASET / "results.json"
    if row.results is not None:
        assert measurement.STUDIO.parent / row.results == path and path.is_file()
    providers = measurement.settings()["editor_models"]
    results = measurement.read_results(path)
    check_link(results, providers, row.results is not None)
    if results["mark"] is not None:
        names = [path.stem for path in (measurement.DATASET / "cases").glob("*.json")]
        for provider in providers:
            check_mark(results, provider, names)


def test_tracked_results_hold_each_provider_to_its_mark():
    if not shutil.which("node"):
        pytest.skip("computing the current editor fingerprints requires node")
    cases = measurement.DATASET / "cases"
    patches = measurement.DATASET / "patches"
    current = measurement.fingerprints(cases, patches, measurement.settings())
    results = measurement.read_results(measurement.DATASET / "results.json")
    check_gate(results, current, [p.stem for p in cases.glob("*.json")], editor_row().results is not None)


NAMES = ["oak", "elm"]
CURRENT = {"cases_fingerprint": "cases", "providers": {
    "claude": {"pinned_model": "opus", "prompt_fingerprint": "claude-prompt"},
    "codex": {"pinned_model": "gpt-6.2-sol", "prompt_fingerprint": "codex-prompt"},
}}


def hand_run(run_id, provider, outcomes=("caught", "passed")):
    return {"run_id": run_id, "provider": provider, **CURRENT["providers"][provider],
            "cases_fingerprint": "cases",
            "cases": [{"case": name, "outcome": outcome} for name, outcome in zip(NAMES, outcomes)]}


def hand_built():
    legacy = {"run_id": "legacy", "model": "claude-opus", "prompt_fingerprint": "claude-prompt",
              "cases_fingerprint": "cases", "cases": [{"case": "oak", "outcome": "caught"}, {"case": "elm", "outcome": "passed"}]}
    return {"judge": measurement.JUDGE, "mark": {
        "claude": {"max_missed": 1, "max_false_alarms": 0, "baseline_runs": ["claude-1", "claude-2"], "set_on": "2026-12-01"},
        "codex": {"max_missed": 1, "max_false_alarms": 0, "baseline_runs": ["codex-1", "codex-2"], "set_on": "2026-12-01"},
    }, "runs": [legacy, hand_run("claude-1", "claude"), hand_run("codex-1", "codex"),
                hand_run("claude-2", "claude"), hand_run("codex-2", "codex")]}


def gate_failure(results, current=CURRENT):
    with pytest.raises(AssertionError) as failure:
        check_gate(results, current, NAMES, True)
    return str(failure.value)


def test_passes_with_both_providers_measured_and_within_their_marks():
    check_gate(hand_built(), CURRENT, NAMES, True)


def test_fails_naming_the_provider_with_no_run():
    results = hand_built()
    results["runs"] = [run for run in results["runs"] if run.get("provider") != "codex"]
    assert not_measured("codex") in gate_failure(results)


def test_fails_naming_the_provider_measured_on_its_previous_fingerprint():
    current = copy.deepcopy(CURRENT)
    current["providers"]["codex"]["prompt_fingerprint"] = "codex-prompt-next"
    assert not_measured("codex") in gate_failure(hand_built(), current)


def test_fails_naming_the_provider_whose_pin_changed():
    current = copy.deepcopy(CURRENT)
    current["providers"]["claude"]["pinned_model"] = "opus-next"
    assert not_measured("claude") in gate_failure(hand_built(), current)


@pytest.mark.parametrize("baseline, measured_on", [("codex-1", "codex"), ("legacy", "no provider")])
def test_fails_naming_the_provider_whose_baseline_comes_from_elsewhere(baseline, measured_on):
    results = hand_built()
    results["mark"]["claude"]["baseline_runs"] = ["claude-1", baseline]
    assert f"claude's baseline run {baseline} was measured on {measured_on}" in gate_failure(results)


def test_fails_naming_the_provider_whose_baseline_is_repeated():
    results = hand_built()
    results["mark"]["codex"]["baseline_runs"] = ["codex-2", "codex-2"]
    assert "codex's mark needs two distinct baseline runs" in gate_failure(results)


@pytest.mark.parametrize("outcome", ["needs_ruling", "flagged"])
def test_fails_naming_the_provider_with_a_disallowed_outcome(outcome):
    results = hand_built()
    results["runs"][-1]["cases"][0]["outcome"] = outcome
    assert f"codex: run codex-2 has case oak with outcome {outcome}" in gate_failure(results)


def test_an_older_baseline_awaiting_a_ruling_fails_until_it_is_ruled():
    results = hand_built()
    older = results["runs"][1]
    older["cases"][0]["outcome"] = "needs_ruling"
    assert "claude: run claude-1 has case oak with outcome needs_ruling" in gate_failure(results)

    older["cases"][0].update(outcome="caught", ruled=True, note="The editor named the defect.")
    check_gate(results, CURRENT, NAMES, True)


def test_a_ruled_row_needs_a_note():
    results = hand_built()
    results["runs"][-1]["cases"][0].update(ruled=True, note=" ")
    assert "codex: run codex-2 rules case oak with no note" in gate_failure(results)


@pytest.mark.parametrize("outcome", ["missed", "false_alarm"])
def test_fails_naming_only_the_provider_over_its_mark(outcome):
    results = hand_built()
    for run in results["runs"]:
        if run.get("provider") == "codex":
            run["cases"] = [{"case": "oak", "outcome": outcome}, {"case": "elm", "outcome": outcome}]
    failure = gate_failure(results)
    assert failure.startswith("codex: runs codex-1, codex-2 measured") and "claude" not in failure


def claude_runs(results):
    return {run["run_id"]: run for run in results["runs"] if run.get("provider") == "claude"}


def test_one_run_over_the_mark_passes_when_the_pooled_runs_are_within_it():
    results = hand_built()
    claude_runs(results)["claude-2"]["cases"] = [{"case": "oak", "outcome": "missed"}, {"case": "elm", "outcome": "missed"}]
    check_gate(results, CURRENT, NAMES, True)


def test_pooled_runs_over_the_mark_fail_naming_the_provider_every_run_and_the_pooled_counts():
    results = hand_built()
    runs = claude_runs(results)
    runs["claude-1"]["cases"] = [{"case": "oak", "outcome": "missed"}, {"case": "elm", "outcome": "passed"}]
    runs["claude-2"]["cases"] = [{"case": "oak", "outcome": "missed"}, {"case": "elm", "outcome": "missed"}]
    failure = gate_failure(results)
    assert failure.startswith(
        "claude: runs claude-1, claude-2 measured 3 missed and 0 false alarms in all, against its mark of 2 and 0 for 2 runs"
    )


def test_a_run_at_an_old_fingerprint_does_not_join_the_pool():
    results = hand_built()
    runs = claude_runs(results)
    runs["claude-1"]["cases"] = [{"case": "oak", "outcome": "missed"}, {"case": "elm", "outcome": "passed"}]
    runs["claude-2"]["cases"] = [{"case": "oak", "outcome": "missed"}, {"case": "elm", "outcome": "missed"}]
    old = hand_run("claude-old", "claude")
    old["prompt_fingerprint"] = "claude-prompt-before"
    results["runs"].append(old)
    failure = gate_failure(results)
    assert "claude-old" not in failure and "measured 3 missed" in failure and "for 2 runs" in failure


def over_the_claude_mark():
    results = hand_built()
    runs = claude_runs(results)
    runs["claude-1"]["cases"] = [{"case": "oak", "outcome": "missed"}, {"case": "elm", "outcome": "passed"}]
    runs["claude-2"]["cases"] = [{"case": "oak", "outcome": "missed"}, {"case": "elm", "outcome": "missed"}]
    return results


def test_a_provider_over_its_mark_passes_once_suspended_on_exactly_its_pooled_runs():
    results = over_the_claude_mark()
    results["suspended"] = {"claude": ["claude-1", "claude-2"]}
    check_gate(results, CURRENT, NAMES, True)


def test_a_provider_over_its_mark_and_not_suspended_fails_naming_the_suspension_to_record():
    failure = gate_failure(over_the_claude_mark())
    assert failure.startswith("claude: runs claude-1, claude-2 measured 3 missed")
    assert 'Suspend it as the /motora:forge editor on exactly these runs: "suspended": {"claude": ["claude-1", "claude-2"]}' in failure


def test_a_suspension_on_other_runs_than_the_pool_fails():
    results = over_the_claude_mark()
    results["suspended"] = {"claude": ["claude-1"]}
    failure = gate_failure(results)
    assert '"suspended": {"claude": ["claude-1", "claude-2"]}' in failure


def test_a_suspended_provider_within_its_mark_fails_until_the_suspension_is_lifted():
    results = hand_built()
    results["suspended"] = {"claude": ["claude-1", "claude-2"]}
    failure = gate_failure(results)
    assert failure.startswith("claude: runs claude-1, claude-2 measured 0 missed and 0 false alarms in all")
    assert 'within its mark but still suspended as the /motora:forge editor' in failure
    assert 'remove claude from "suspended"' in failure and "codex" not in failure
    del results["suspended"]["claude"]
    check_gate(results, CURRENT, NAMES, True)


def moved_claude_editor():
    current = copy.deepcopy(CURRENT)
    current["providers"]["claude"]["prompt_fingerprint"] = "claude-prompt-next"
    return current


def suspended_claude_measured_again(outcomes):
    results = over_the_claude_mark()
    results["suspended"] = {"claude": ["claude-1", "claude-2"]}
    for run_id in ("claude-3", "claude-4"):
        run = hand_run(run_id, "claude", outcomes)
        run["prompt_fingerprint"] = "claude-prompt-next"
        results["runs"].append(run)
    return results


def test_a_suspended_provider_passes_with_no_run_on_its_changed_editor():
    results = over_the_claude_mark()
    results["suspended"] = {"claude": ["claude-1", "claude-2"]}
    check_gate(results, moved_claude_editor(), NAMES, True)


def test_a_suspended_provider_measured_over_its_mark_again_passes_suspended_on_exactly_the_new_runs():
    results = suspended_claude_measured_again(("missed", "missed"))
    results["suspended"] = {"claude": ["claude-3", "claude-4"]}
    check_gate(results, moved_claude_editor(), NAMES, True)


def test_a_suspension_on_earlier_runs_fails_once_the_changed_editor_is_measured_over_its_mark():
    failure = gate_failure(suspended_claude_measured_again(("missed", "missed")), moved_claude_editor())
    assert failure.startswith("claude: runs claude-3, claude-4 measured 4 missed and 0 false alarms in all")
    assert 'Suspend it as the /motora:forge editor on exactly these runs: "suspended": {"claude": ["claude-3", "claude-4"]}' in failure


def test_a_suspension_on_earlier_runs_fails_once_the_changed_editor_is_measured_within_its_mark():
    failure = gate_failure(suspended_claude_measured_again(("caught", "passed")), moved_claude_editor())
    assert failure.startswith("claude: runs claude-3, claude-4 measured 0 missed and 0 false alarms in all")
    assert 'within its mark but still suspended as the /motora:forge editor' in failure
    assert 'remove claude from "suspended"' in failure


def test_a_suspension_does_not_excuse_the_other_provider_from_measuring_its_changed_editor():
    results = over_the_claude_mark()
    results["suspended"] = {"claude": ["claude-1", "claude-2"]}
    current = moved_claude_editor()
    current["providers"]["codex"]["prompt_fingerprint"] = "codex-prompt-next"
    failure = gate_failure(results, current)
    assert not_measured("codex") in failure and "claude" not in failure


def test_report_names_the_suspension(capsys):
    results = over_the_claude_mark()
    results["suspended"] = {"claude": ["claude-1", "claude-2"]}
    for run in claude_runs(results).values():
        run["cases"] = [{**row, "kind": "clean", "gate": {"passed": True}} for row in run["cases"]]
    measurement.report(results, claude_runs(results)["claude-2"])
    output = capsys.readouterr().out
    assert "Pooled over claude-1, claude-2: missed 3/2, false alarms 0/0, over the claude mark" in output
    assert "claude is suspended as the /motora:forge editor on runs claude-1, claude-2" in output


def test_report_prints_the_pooled_judgment(capsys):
    results = hand_built()
    for run in claude_runs(results).values():
        run["cases"] = [{**row, "kind": "clean", "gate": {"passed": True}} for row in run["cases"]]
    for row in claude_runs(results)["claude-2"]["cases"]:
        row["outcome"] = "missed"
    measurement.report(results, claude_runs(results)["claude-2"])
    output = capsys.readouterr().out
    assert "Missed 2/1, false alarms 0/0 against the claude mark" in output
    assert "Pooled over claude-1, claude-2: missed 2/2, false alarms 0/0, within the claude mark" in output


def test_marks_are_set_for_every_provider_and_only_with_the_link():
    results = hand_built()
    with pytest.raises(AssertionError, match="together"):
        check_gate(results, CURRENT, NAMES, False)
    del results["mark"]["codex"]
    with pytest.raises(AssertionError, match=re.escape("Marks are set for ['claude']")):
        check_gate(results, CURRENT, NAMES, True)
    results["mark"] = None
    check_gate(results, CURRENT, NAMES, False)
    with pytest.raises(AssertionError, match="together"):
        check_gate(results, CURRENT, NAMES, True)


def test_the_current_run_holds_every_case_once():
    results = hand_built()
    results["runs"][-1]["cases"].append({"case": "oak", "outcome": "caught"})
    assert "codex: run codex-2 repeats oak" in gate_failure(results)
    results["runs"][-1]["cases"] = [{"case": "oak", "outcome": "caught"}]
    assert "codex: run codex-2 is missing a case" in gate_failure(results)


def test_report_and_spread_use_the_run_providers_own_mark(capsys):
    results = hand_built()
    results["runs"][-1]["cases"] = [{**row, "kind": "clean", "gate": {"passed": True}} for row in results["runs"][-1]["cases"]]
    results["runs"][2]["cases"] = [{**row, "kind": "clean", "gate": {"passed": True}, "outcome": "false_alarm"}
                                   for row in results["runs"][2]["cases"]]
    measurement.report(results, results["runs"][-1])
    output = capsys.readouterr().out
    assert "against the codex mark" in output and "Spread from codex-1: 2 oak, elm" in output


def test_a_baseline_missing_a_case_fails_naming_the_provider_and_the_run():
    results = hand_built()
    baseline = next(run for run in results["runs"] if run["run_id"] == "claude-1")
    baseline["cases"] = [row for row in baseline["cases"] if row["case"] != "elm"]
    failure = gate_failure(results)
    assert "claude" in failure and "claude-1" in failure and "missing a case" in failure


def test_a_change_that_moves_both_fingerprints_names_both_providers():
    moved = copy.deepcopy(CURRENT)
    for provider in moved["providers"].values():
        provider["prompt_fingerprint"] += "-edited"
    failure = gate_failure(hand_built(), moved)
    assert not_measured("claude") in failure and not_measured("codex") in failure
