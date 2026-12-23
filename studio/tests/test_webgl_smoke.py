from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from pinned_engine_support import clean_env, copy_engine, set_writable, tree_digests, write_marker

STUDIO_DIR = Path(__file__).resolve().parents[1]
RUN_PHASE = STUDIO_DIR / "run_phase.py"
TOOL = STUDIO_DIR / "packs" / "game" / "tools" / "webgl_smoke.mjs"
GAME_DOC = STUDIO_DIR / "packs" / "game" / "ASSET_PIPELINE.md"
FAKE_PLAYWRIGHT = Path(__file__).resolve().parent / "fixtures" / "fake_playwright"
PINNED_TAG = "v2026.12.10"
PAGE_URL = "http://127.0.0.1:4173/"
WAIT_DEADLINE_MILLISECONDS = 30000
CAPABLE_RENDERER = "ANGLE (Apple, ANGLE Metal Renderer: Apple M2, Unspecified Version)"
SOFTWARE_RENDERERS = [
    "ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (Subzero) (0x0000C0DE)), SwiftShader driver)",
    "llvmpipe (LLVM 15.0.7, 256 bits)",
    "Microsoft Basic Render Driver",
]
METRICS_IN_ORDER = [
    "page_errors",
    "draw_calls_before_loss",
    "context_lost_events",
    "context_restored_events",
    "draw_calls_after_restore",
]


def canvas(name: str = "game", **changes) -> dict:
    description = {
        "name": name,
        "selectors": ["canvas", f"#{name}"],
        "webgl": True,
        "connected": True,
        "draws": True,
        "draws_while_lost": False,
        "cancels_lost": True,
        "redraws_after_restore": True,
    }
    description.update(changes)
    return description


def scenario(**changes) -> dict:
    description = {
        "renderer": CAPABLE_RENDERER,
        "lose_context_extension": True,
        "load": "ok",
        "launch_fails": False,
        "startup_throws": False,
        "patience_milliseconds": 150,
        "canvases": [canvas()],
    }
    description.update(changes)
    return description


def log_path(game: Path) -> Path:
    return game.parent / f"{game.name}-browser-log.jsonl"


def install_fake_playwright(game: Path, description: dict) -> None:
    package = game / "node_modules" / "playwright"
    shutil.copytree(FAKE_PLAYWRIGHT, package)
    description = {**description, "log": str(log_path(game))}
    (package / "scenario.json").write_text(json.dumps(description), encoding="utf-8")


def game_with_page(root: Path, description: dict) -> Path:
    root.mkdir()
    install_fake_playwright(root, description)
    return root


def run_tool(game: Path, *extra: str, tool: Path = TOOL) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["node", str(tool), "--url", PAGE_URL, "--route", "code-built", *extra],
        cwd=game,
        capture_output=True,
        text=True,
        timeout=60,
    )


def browser_log(game: Path) -> list[dict]:
    path = log_path(game)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def events(game: Path, name: str) -> list[dict]:
    return [entry for entry in browser_log(game) if entry["event"] == name]


def event_names(game: Path) -> list[str]:
    return [entry["event"] for entry in browser_log(game)]


def lost_canvases(game: Path) -> list[str]:
    return [entry["canvas"] for entry in events(game, "lose_context")]


def assert_browser_closed(game: Path) -> None:
    names = event_names(game)
    assert names.count("launch") == 1
    assert names[-1] == "close"
    assert names.count("close") == 1


def measured(result: subprocess.CompletedProcess) -> dict:
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    report = json.loads(result.stdout)
    (asset,) = report["assets"]
    assert {key: asset[key] for key in ("id", "kind", "route")} == {
        "id": "webgl_page",
        "kind": "webgl_page",
        "route": "code-built",
    }
    assert list(asset["metrics"]) == METRICS_IN_ORDER
    assert asset["metrics"]["page_errors"]["max"] == 0
    for metric in METRICS_IN_ORDER[1:]:
        assert asset["metrics"][metric]["min"] == 1
    for measurement in asset["metrics"].values():
        assert len(measurement) == 2
    return {metric: measurement["value"] for metric, measurement in asset["metrics"].items()}


def assert_healthy(values: dict) -> None:
    assert values["page_errors"] == 0
    assert values["draw_calls_before_loss"] >= 1
    assert values["context_lost_events"] == 1
    assert values["context_restored_events"] == 1
    assert values["draw_calls_after_restore"] >= 1


def assert_not_assessed(result: subprocess.CompletedProcess, cause: str, affected: str) -> None:
    assert result.returncode == 3, result.stdout + result.stderr
    assert result.stdout == ""
    assert len(result.stderr.splitlines()) == 1
    assert result.stderr.startswith("not assessed: ")
    assert cause in result.stderr
    assert result.stderr.rstrip().endswith(affected)


def test_a_recovering_page_prints_the_healthy_fragment_and_closes_the_browser(tmp_path):
    game = game_with_page(tmp_path / "game", scenario())
    assert_healthy(measured(run_tool(game)))
    assert_browser_closed(game)
    assert events(game, "launch") == [{"event": "launch", "headless": True}]


def test_a_page_that_throws_at_startup_reports_one_page_error(tmp_path):
    game = game_with_page(tmp_path / "game", scenario(startup_throws=True))
    values = measured(run_tool(game))
    assert values["page_errors"] == 1
    assert values["draw_calls_after_restore"] >= 1
    assert_browser_closed(game)


def test_a_page_that_throws_before_it_makes_a_canvas_reports_the_error_and_no_draws(tmp_path):
    game = game_with_page(tmp_path / "game", scenario(startup_throws=True, canvases=[]))
    assert measured(run_tool(game)) == {
        "page_errors": 1,
        "draw_calls_before_loss": 0,
        "context_lost_events": 0,
        "context_restored_events": 0,
        "draw_calls_after_restore": 0,
    }
    assert_browser_closed(game)


def test_a_page_that_never_restores_reports_no_restored_event_and_no_draw_after_it(tmp_path):
    game = game_with_page(tmp_path / "game", scenario(canvases=[canvas(cancels_lost=False)]))
    values = measured(run_tool(game))
    assert values["page_errors"] == 0
    assert values["draw_calls_before_loss"] >= 1
    assert values["context_lost_events"] == 1
    assert values["context_restored_events"] == 0
    assert values["draw_calls_after_restore"] == 0
    assert_browser_closed(game)


def test_draws_the_page_makes_while_its_context_is_lost_are_not_counted(tmp_path):
    stubborn = canvas(cancels_lost=False, draws_while_lost=True)
    game = game_with_page(tmp_path / "game", scenario(canvases=[stubborn]))
    values = measured(run_tool(game))
    (loss,) = events(game, "lose_context")
    assert loss["draw_calls_so_far"] >= 1
    assert values["draw_calls_before_loss"] == loss["draw_calls_so_far"]
    assert values["draw_calls_after_restore"] == 0


@pytest.mark.parametrize("renderer", [CAPABLE_RENDERER, "", None], ids=["named", "empty-name", "no-name"])
def test_a_capable_renderer_that_never_draws_reports_zero_draws(tmp_path, renderer):
    game = game_with_page(tmp_path / "game", scenario(renderer=renderer, canvases=[canvas(draws=False)]))
    assert measured(run_tool(game)) == {
        "page_errors": 0,
        "draw_calls_before_loss": 0,
        "context_lost_events": 0,
        "context_restored_events": 0,
        "draw_calls_after_restore": 0,
    }
    assert events(game, "lose_context") == []
    assert_browser_closed(game)


def test_a_software_renderer_that_draws_is_measured(tmp_path):
    game = game_with_page(tmp_path / "game", scenario(renderer=SOFTWARE_RENDERERS[0]))
    assert_healthy(measured(run_tool(game)))


def test_suppressing_only_the_targets_recovery_reports_no_draw_after_restore_beside_a_drawing_decoy(tmp_path):
    canvases = [canvas("decoy"), canvas("game", redraws_after_restore=False)]
    game = game_with_page(tmp_path / "game", scenario(canvases=canvases))
    values = measured(run_tool(game, "--canvas", "#game"))
    assert values["draw_calls_before_loss"] >= 1
    assert values["context_lost_events"] == 1
    assert values["context_restored_events"] == 1
    assert values["draw_calls_after_restore"] == 0
    assert lost_canvases(game) == ["game"]
    assert_browser_closed(game)


def test_a_recovering_target_beside_a_drawing_decoy_is_healthy(tmp_path):
    canvases = [canvas("decoy"), canvas("game")]
    game = game_with_page(tmp_path / "game", scenario(canvases=canvases))
    assert_healthy(measured(run_tool(game, "--canvas", "#game")))
    assert lost_canvases(game) == ["game"]


def test_a_target_that_never_draws_reports_zero_beside_a_drawing_decoy(tmp_path):
    canvases = [canvas("decoy"), canvas("game", draws=False)]
    game = game_with_page(tmp_path / "game", scenario(canvases=canvases))
    assert measured(run_tool(game, "--canvas", "#game"))["draw_calls_before_loss"] == 0
    assert events(game, "lose_context") == []


def test_instrumentation_and_the_page_error_listener_are_installed_before_navigation(tmp_path):
    game = game_with_page(tmp_path / "game", scenario())
    measured(run_tool(game))
    names = event_names(game)
    assert names.count("goto") == 1
    assert names.index("pageerror_listener") < names.index("goto")
    assert names.index("init_script") < names.index("goto")
    assert events(game, "goto")[0]["url"] == PAGE_URL


def test_only_the_page_cancels_the_lost_event(tmp_path):
    game = game_with_page(tmp_path / "game", scenario())
    measured(run_tool(game))
    assert events(game, "prevent_default") == [{"event": "prevent_default", "by": "page", "canvas": "game"}]


def test_restore_is_requested_once_after_the_lost_events_dispatch_completes(tmp_path):
    game = game_with_page(tmp_path / "game", scenario())
    measured(run_tool(game))
    assert events(game, "restore_requested") == [
        {"event": "restore_requested", "canvas": "game", "during_lost_dispatch": False, "lost_dispatch_finished": True}
    ]
    names = event_names(game)
    assert names.index("dispatch_webglcontextlost") < names.index("restore_requested")


def test_a_page_that_does_not_cancel_the_lost_event_gets_no_restored_event(tmp_path):
    game = game_with_page(tmp_path / "game", scenario(canvases=[canvas(cancels_lost=False)]))
    values = measured(run_tool(game))
    assert values["context_restored_events"] == 0
    assert events(game, "prevent_default") == []
    assert len(events(game, "restore_requested")) == 1
    assert events(game, "dispatch_webglcontextrestored") == []


def test_a_page_that_cancels_the_lost_event_gets_one_restored_event(tmp_path):
    game = game_with_page(tmp_path / "game", scenario())
    assert measured(run_tool(game))["context_restored_events"] == 1
    assert events(game, "dispatch_webglcontextrestored") == [
        {"event": "dispatch_webglcontextrestored", "canvas": "game"}
    ]


@pytest.mark.parametrize(
    "description",
    [scenario(), scenario(canvases=[canvas(cancels_lost=False)]), scenario(canvases=[canvas(draws=False)])],
    ids=["recovers", "never-restores", "never-draws"],
)
def test_every_wait_has_the_same_fixed_deadline(tmp_path, description):
    game = game_with_page(tmp_path / "game", description)
    measured(run_tool(game))
    waits = events(game, "goto") + events(game, "wait")
    assert len(waits) >= 2
    assert {wait["timeout"] for wait in waits} == {WAIT_DEADLINE_MILLISECONDS}


def test_a_canvas_outside_the_page_or_without_webgl_is_not_a_candidate(tmp_path):
    canvases = [canvas("offscreen", connected=False), canvas("hud", webgl=False), canvas("game")]
    game = game_with_page(tmp_path / "game", scenario(canvases=canvases))
    assert_healthy(measured(run_tool(game)))
    assert lost_canvases(game) == ["game"]


def test_several_eligible_canvases_without_a_selector_are_not_assessed(tmp_path):
    game = game_with_page(tmp_path / "game", scenario(canvases=[canvas("decoy"), canvas("game")]))
    assert_not_assessed(run_tool(game), "2 canvases on the page have a WebGL context", PAGE_URL)
    assert events(game, "lose_context") == []
    assert_browser_closed(game)


def test_a_selector_the_browser_cannot_read_is_not_assessed(tmp_path):
    game = game_with_page(tmp_path / "game", scenario(canvases=[canvas("game")]))
    result = run_tool(game, "--canvas", "[")
    assert_not_assessed(result, "--canvas is not a CSS selector the browser can read", "[")
    assert events(game, "wait") == []
    assert events(game, "lose_context") == []
    assert_browser_closed(game)


@pytest.mark.parametrize("selector, matched", [("#missing", 0), ("canvas", 2)])
def test_a_selector_that_does_not_match_exactly_one_element_is_not_assessed(tmp_path, selector, matched):
    game = game_with_page(tmp_path / "game", scenario(canvases=[canvas("decoy"), canvas("game")]))
    result = run_tool(game, "--canvas", selector)
    assert_not_assessed(result, f"--canvas must match one element and matched {matched}", selector)
    assert events(game, "lose_context") == []
    assert_browser_closed(game)


def test_no_playwright_from_the_working_directory_is_not_assessed(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    result = run_tool(game)
    assert_not_assessed(result, "Playwright could not be loaded from the working directory", str(game.resolve()))


def test_playwright_beside_the_tool_is_not_used_when_the_working_directory_has_none(tmp_path):
    tool_home = tmp_path / "studio-copy"
    tool_home.mkdir()
    install_fake_playwright(tool_home, scenario())
    copied_tool = tool_home / "webgl_smoke.mjs"
    shutil.copy2(TOOL, copied_tool)
    game = tmp_path / "elsewhere" / "game"
    game.mkdir(parents=True)
    result = run_tool(game, tool=copied_tool)
    assert_not_assessed(result, "Playwright could not be loaded from the working directory", str(game.resolve()))
    assert browser_log(tool_home) == []


def test_no_chromium_is_not_assessed(tmp_path):
    game = game_with_page(tmp_path / "game", scenario(launch_fails=True))
    result = run_tool(game)
    assert_not_assessed(result, "Chromium could not be started", str(game.resolve()))
    assert "Executable doesn't exist" in result.stderr
    assert event_names(game) == ["launch"]


def test_a_url_not_loaded_by_the_deadline_is_not_assessed(tmp_path):
    game = game_with_page(tmp_path / "game", scenario(load="timeout"))
    assert_not_assessed(run_tool(game), "the URL was not loaded by the deadline of 30 seconds", PAGE_URL)
    assert_browser_closed(game)


@pytest.mark.parametrize("draws", [True, False], ids=["draws", "idle"])
def test_a_browser_without_the_lose_context_extension_is_not_assessed(tmp_path, draws):
    game = game_with_page(tmp_path / "game", scenario(lose_context_extension=False, canvases=[canvas(draws=draws)]))
    assert_not_assessed(run_tool(game), "the browser has no WEBGL_lose_context", PAGE_URL)
    assert events(game, "lose_context") == []
    assert_browser_closed(game)


@pytest.mark.parametrize("renderer", SOFTWARE_RENDERERS, ids=["swiftshader", "llvmpipe", "basic-render-driver"])
@pytest.mark.parametrize("canvases", [[canvas(draws=False)], []], ids=["idle-canvas", "no-canvas"])
def test_a_software_renderer_that_drew_nothing_is_not_assessed(tmp_path, renderer, canvases):
    game = game_with_page(tmp_path / "game", scenario(renderer=renderer, canvases=canvases))
    assert_not_assessed(run_tool(game), "the software renderer drew nothing by the deadline", renderer)
    assert events(game, "lose_context") == []
    assert_browser_closed(game)


@pytest.mark.parametrize(
    "arguments, named",
    [
        (["--url", PAGE_URL], "--route"),
        (["--route", "code-built"], "--url"),
        (["--url", PAGE_URL, "--route", "code-built", "--canvas"], "--canvas"),
        (["--url", PAGE_URL, "--route", "code-built", "--id", "page"], "--id"),
    ],
)
def test_a_call_without_its_options_is_not_assessed_and_starts_no_browser(tmp_path, arguments, named):
    game = game_with_page(tmp_path / "game", scenario())
    result = subprocess.run(["node", str(TOOL), *arguments], cwd=game, capture_output=True, text=True, timeout=60)
    assert_not_assessed(result, "", named)
    assert browser_log(game) == []


def git(repo: Path, *arguments: str) -> str:
    return subprocess.run(["git", *arguments], cwd=repo, capture_output=True, text=True, check=True).stdout


def asset_command_source(tool: Path) -> str:
    tool_arguments = [str(tool), "--url", PAGE_URL, "--route", "code-built"]
    return (
        "import { spawnSync } from 'node:child_process';\n"
        f"const toolArguments = {json.dumps(tool_arguments)};\n"
        "const result = spawnSync(process.execPath, toolArguments, { stdio: 'inherit' });\n"
        "process.exit(result.status ?? 1);\n"
    )


def consuming_repo(root: Path, description: dict, tool: Path = TOOL) -> Path:
    game_with_page(root, description)
    (root / "tools").mkdir()
    (root / "tools" / "measure-assets.mjs").write_text(asset_command_source(tool), encoding="utf-8")
    (root / ".studio").mkdir()
    (root / ".studio" / "VERSION").write_text(PINNED_TAG + "\n", encoding="utf-8")
    (root / ".studio" / "implementation_loop.toml").write_text(
        "[packs.game.art]\n"
        'asset_command = "node tools/measure-assets.mjs"\n'
        'routes = ["code-built"]\n'
        'required_kinds = ["webgl_page"]\n',
        encoding="utf-8",
    )
    git(root, "init", "-q")
    git(root, "config", "user.email", "test@example.org")
    git(root, "config", "user.name", "Test")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "a game with a built page")
    return root


def check_packs(repo: Path, run_phase: Path = RUN_PHASE) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(run_phase), "check-packs"],
        cwd=repo,
        capture_output=True,
        text=True,
        env=clean_env(),
    )


@pytest.fixture(autouse=True)
def isolated_git(tmp_path, monkeypatch):
    empty_config = tmp_path / "empty.gitconfig"
    empty_config.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty_config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def test_a_recovering_page_passes_check_packs(tmp_path):
    repo = consuming_repo(tmp_path / "game", scenario())
    result = check_packs(repo)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines() == ["game.art: 1 assets within budget"]
    assert_browser_closed(repo)


def test_a_throwing_page_fails_check_packs(tmp_path):
    repo = consuming_repo(tmp_path / "game", scenario(startup_throws=True))
    result = check_packs(repo)
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout.splitlines() == [
        "game.art: webgl_page: metric page_errors is 1, above its max 0",
        f"See {GAME_DOC}",
    ]


def test_a_page_that_never_restores_fails_check_packs(tmp_path):
    repo = consuming_repo(tmp_path / "game", scenario(canvases=[canvas(cancels_lost=False)]))
    result = check_packs(repo)
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout.splitlines() == [
        "game.art: webgl_page: metric context_restored_events is 0, below its min 1",
        "game.art: webgl_page: metric draw_calls_after_restore is 0, below its min 1",
        f"See {GAME_DOC}",
    ]


def test_a_capable_renderer_that_never_draws_fails_check_packs(tmp_path):
    repo = consuming_repo(tmp_path / "game", scenario(canvases=[canvas(draws=False)]))
    result = check_packs(repo)
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout.splitlines() == [
        "game.art: webgl_page: metric draw_calls_before_loss is 0, below its min 1",
        "game.art: webgl_page: metric context_lost_events is 0, below its min 1",
        "game.art: webgl_page: metric context_restored_events is 0, below its min 1",
        "game.art: webgl_page: metric draw_calls_after_restore is 0, below its min 1",
        f"See {GAME_DOC}",
    ]


def test_a_page_that_could_not_be_assessed_fails_check_packs_with_the_cause(tmp_path):
    repo = consuming_repo(tmp_path / "game", scenario(launch_fails=True))
    result = check_packs(repo)
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout.splitlines()[0] == "game.art: asset command exited 3: node tools/measure-assets.mjs"
    assert "not assessed: Chromium could not be started" in result.stderr


@pytest.fixture(scope="module")
def pinned_engine(tmp_path_factory):
    checkout = tmp_path_factory.mktemp("engine-checkout").resolve()
    studio = copy_engine(checkout)
    write_marker(checkout, PINNED_TAG)
    set_writable(checkout, False)
    before = tree_digests(checkout)
    yield studio
    after = tree_digests(checkout)
    set_writable(checkout, True)
    assert after == before


def test_the_installed_copy_of_the_tool_resolves_playwright_from_the_consuming_repository(pinned_engine, tmp_path):
    engine_tool = pinned_engine / "packs" / "game" / "tools" / "webgl_smoke.mjs"
    repo = consuming_repo(tmp_path / "game", scenario(), tool=engine_tool)
    assert_healthy(measured(run_tool(repo, tool=engine_tool)))
    assert_browser_closed(repo)
    log_path(repo).unlink()
    result = check_packs(repo, run_phase=pinned_engine / "run_phase.py")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines() == ["game.art: 1 assets within budget"]
    assert_browser_closed(repo)
    assert git(repo, "status", "--porcelain", "--untracked-files=all") == ""


def test_the_game_doc_lists_the_webgl_page_kind_its_metrics_and_its_tool():
    text = GAME_DOC.read_text(encoding="utf-8")
    for metric in METRICS_IN_ORDER:
        assert f"| `webgl_page` | `{metric}` |" in text
    assert "packs/game/tools/webgl_smoke.mjs" in text
    assert "--url" in text and "--canvas" in text
    assert 'required_kinds = ["webgl_page"]' in text


@pytest.mark.parametrize(
    "statement",
    [
        "The repository's asset command builds the page, serves it, runs the tool on the ready URL and always stops the server.",
        "The tool takes a URL that is already serving the built page",
        "every wait has the same fixed deadline of 30 seconds",
        "Version one covers three.js drawing through WebGL only.",
        "A draw count is not a picture.",
        "a writer's failing check holds the unit, even when the host's own run of that check passes.",
    ],
)
def test_the_game_doc_states_what_the_smoke_does_and_does_not_cover(statement):
    text = " ".join(GAME_DOC.read_text(encoding="utf-8").split())
    assert statement in text


def test_the_deadline_the_doc_states_is_the_one_the_tool_waits_for():
    assert f"const WAIT_DEADLINE_MILLISECONDS = {WAIT_DEADLINE_MILLISECONDS};" in TOOL.read_text(encoding="utf-8")
