from __future__ import annotations

import json
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from pinned_engine_support import clean_env, copy_engine, set_writable, tree_digests, write_marker

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")

STUDIO_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = STUDIO_DIR.parent
RUN_PHASE = STUDIO_DIR / "run_phase.py"
TOOL = STUDIO_DIR / "packs" / "game" / "tools" / "gltf_named_nodes.mjs"
GAME_DOC = STUDIO_DIR / "packs" / "game" / "ASSET_PIPELINE.md"
PACK_SPEC = REPO_ROOT / "specs" / "pack-mechanism.md"
PINNED_TAG = "v2026.12.10"
GLB_JSON_CHUNK_TYPE = 0x4E4F534A
OPTIMIZED_HERO = "build/optimized/models/hero.glb"
HERO_NODES = ["Root", "Hand_R", "Muzzle"]


def chain_of_nodes(names: list[str]) -> list[dict]:
    nodes = []
    for position, name in enumerate(names):
        node = {"name": name}
        if position + 1 < len(names):
            node["children"] = [position + 1]
        nodes.append(node)
    return nodes


def hero_gltf(names: list[str]) -> dict:
    return {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": chain_of_nodes(names)}


def two_scene_gltf() -> dict:
    nodes = chain_of_nodes(["Root", "Hand_R", "Muzzle"]) + [{"name": "Holster"}]
    return {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}, {"nodes": [3]}], "nodes": nodes}


def glb_bytes(gltf: dict) -> bytes:
    body = json.dumps(gltf).encode("utf-8")
    body += b" " * (-len(body) % 4)
    chunk = struct.pack("<II", len(body), GLB_JSON_CHUNK_TYPE) + body
    return b"glTF" + struct.pack("<II", 2, 12 + len(chunk)) + chunk


def write_model(path: Path, gltf: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix == ".glb":
        path.write_bytes(glb_bytes(gltf))
    else:
        path.write_text(json.dumps(gltf), encoding="utf-8")


def write_required(game: Path, required: dict) -> None:
    path = game / "art" / "required-nodes.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(required), encoding="utf-8")


def run_tool(game: Path, tool: Path = TOOL, route: str = "hand-authored") -> subprocess.CompletedProcess:
    return subprocess.run(
        ["node", str(tool), "--required", "art/required-nodes.json", "--root", "build/optimized", "--route", route],
        cwd=game,
        capture_output=True,
        text=True,
    )


def assert_not_assessed(result: subprocess.CompletedProcess, cause: str, path: str) -> None:
    assert result.returncode == 3
    assert result.stdout == ""
    assert result.stderr.startswith("not assessed: ")
    assert cause in result.stderr
    assert result.stderr.rstrip().endswith(path)


@pytest.fixture
def game(tmp_path) -> Path:
    root = tmp_path / "game"
    root.mkdir()
    return root


@pytest.mark.parametrize("extension", [".gltf", ".glb"])
def test_a_child_in_the_target_scene_is_present_and_a_name_only_in_another_scene_is_missing(game, extension):
    model = "models/hero" + extension
    write_model(game / "build" / "optimized" / model, two_scene_gltf())
    write_required(game, {model: ["Muzzle", "Holster"]})
    result = run_tool(game)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "assets": [
            {
                "id": f"gltf_nodes:build/optimized/{model}",
                "kind": "gltf_nodes",
                "route": "hand-authored",
                "metrics": {"missing_named_nodes": {"value": 1, "max": 0}},
            }
        ]
    }
    assert result.stderr.splitlines() == [f"build/optimized/{model}: missing node Holster"]


@pytest.mark.parametrize("extension", [".gltf", ".glb"])
def test_the_scene_that_scene_names_is_the_one_walked(game, extension):
    model = "models/hero" + extension
    gltf = two_scene_gltf()
    gltf["scene"] = 1
    write_model(game / "build" / "optimized" / model, gltf)
    write_required(game, {model: ["Holster", "Muzzle", "Root"]})
    result = run_tool(game)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["assets"][0]["metrics"] == {"missing_named_nodes": {"value": 2, "max": 0}}
    assert result.stderr.splitlines() == [
        f"build/optimized/{model}: missing node Muzzle",
        f"build/optimized/{model}: missing node Root",
    ]


def test_a_model_with_one_scene_and_no_scene_key_is_walked_and_a_repeated_name_counts_once(game):
    gltf = hero_gltf(["Root", "Muzzle"])
    del gltf["scene"]
    write_model(game / OPTIMIZED_HERO, gltf)
    write_required(game, {"models/hero.glb": ["Muzzle", "Hand_R", "Hand_R"]})
    result = run_tool(game)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["assets"][0]["metrics"] == {"missing_named_nodes": {"value": 1, "max": 0}}
    assert result.stderr.splitlines() == [f"{OPTIMIZED_HERO}: missing node Hand_R"]


def test_every_listed_model_gets_its_own_asset_with_the_route_it_was_given(game):
    write_model(game / OPTIMIZED_HERO, hero_gltf(HERO_NODES))
    write_model(game / "build" / "optimized" / "models" / "crate.gltf", hero_gltf(["Crate"]))
    write_required(game, {"models/hero.glb": ["Muzzle"], "models/crate.gltf": ["Lid"]})
    result = run_tool(game, route="generated")
    assert result.returncode == 0, result.stderr
    assets = json.loads(result.stdout)["assets"]
    assert [(asset["id"], asset["route"], asset["metrics"]["missing_named_nodes"]["value"]) for asset in assets] == [
        (f"gltf_nodes:{OPTIMIZED_HERO}", "generated", 0),
        ("gltf_nodes:build/optimized/models/crate.gltf", "generated", 1),
    ]


def test_a_missing_list_is_not_assessed(game):
    write_model(game / OPTIMIZED_HERO, hero_gltf(HERO_NODES))
    assert_not_assessed(run_tool(game), "the required-nodes list does not exist", "art/required-nodes.json")


@pytest.mark.parametrize(
    "required, cause",
    [
        ({}, "the required-nodes list is empty"),
        ({"models/hero.glb": []}, "the required-nodes list names no nodes for models/hero.glb"),
        ({"models/hero.glb": "Muzzle"}, "the required-nodes list names no nodes for models/hero.glb"),
        ({"models/hero.glb": ["Muzzle", ""]}, "the required-nodes list names no nodes for models/hero.glb"),
        (["Muzzle"], "the required-nodes list is not an object of model paths"),
    ],
)
def test_an_empty_or_misshapen_list_is_not_assessed(game, required, cause):
    write_model(game / OPTIMIZED_HERO, hero_gltf(HERO_NODES))
    write_required(game, required)
    assert_not_assessed(run_tool(game), cause, "art/required-nodes.json")


def test_a_list_that_is_not_json_is_not_assessed(game):
    write_required(game, {})
    (game / "art" / "required-nodes.json").write_text("Muzzle, Hand_R\n", encoding="utf-8")
    assert_not_assessed(run_tool(game), "the required-nodes list is not valid JSON", "art/required-nodes.json")


def test_a_model_absent_under_root_is_not_assessed(game):
    write_model(game / "models" / "hero.glb", hero_gltf(HERO_NODES))
    write_required(game, {"models/hero.glb": ["Muzzle"]})
    assert_not_assessed(run_tool(game), "the model does not exist under --root", OPTIMIZED_HERO)


def test_a_source_model_outside_root_cannot_substitute_for_its_optimized_copy(game):
    write_model(game / "models" / "hero.glb", hero_gltf(HERO_NODES))
    model = "../../models/hero.glb"
    write_required(game, {model: ["Muzzle"]})
    assert_not_assessed(run_tool(game), "the model path must be relative to --root", model)


def test_a_directory_at_the_model_path_is_not_assessed(game):
    (game / OPTIMIZED_HERO).mkdir(parents=True)
    write_required(game, {"models/hero.glb": ["Muzzle"]})
    assert_not_assessed(run_tool(game), "the model could not be read", OPTIMIZED_HERO)


@pytest.mark.parametrize(
    "model, content",
    [
        ("models/hero.glb", b"\x89PNG\r\n\x1a\n not a model at all"),
        ("models/hero.gltf", b"just some text"),
        ("models/hero.gltf", json.dumps({"scenes": [{"nodes": []}]}).encode()),
        ("models/hero.gltf", b"[]"),
        ("models/hero.glb", b"glTF\x02\x00\x00\x00"),
        ("models/hero.glb", b"glTF" + struct.pack("<IIII", 2, 24, 4, 0x004E4942) + b"\x00\x00\x00\x00"),
        ("models/hero.glb", b"glTF" + struct.pack("<IIII", 2, 24, 400, GLB_JSON_CHUNK_TYPE) + b"{}  "),
    ],
)
def test_a_file_that_is_not_gltf_is_not_assessed(game, model, content):
    path = game / "build" / "optimized" / model
    path.parent.mkdir(parents=True)
    path.write_bytes(content)
    write_required(game, {model: ["Muzzle"]})
    assert_not_assessed(run_tool(game), "not a glTF file", f"build/optimized/{model}")


@pytest.mark.parametrize("header_offset", [4, 8], ids=["version", "length"])
def test_a_glb_with_an_invalid_header_cannot_report_a_clean_measurement(game, header_offset):
    path = game / OPTIMIZED_HERO
    write_model(path, hero_gltf(HERO_NODES))
    content = bytearray(path.read_bytes())
    struct.pack_into("<I", content, header_offset, 99)
    path.write_bytes(content)
    write_required(game, {"models/hero.glb": ["Muzzle"]})
    assert_not_assessed(run_tool(game), "not a glTF file", OPTIMIZED_HERO)


@pytest.mark.parametrize("extension", [".gltf", ".glb"])
def test_several_scenes_with_no_scene_is_not_assessed(game, extension):
    model = "models/hero" + extension
    gltf = two_scene_gltf()
    del gltf["scene"]
    write_model(game / "build" / "optimized" / model, gltf)
    write_required(game, {model: ["Muzzle"]})
    assert_not_assessed(run_tool(game), 'several scenes and no "scene"', f"build/optimized/{model}")


@pytest.mark.parametrize(
    "change, cause",
    [
        ({"scenes": []}, "the model has no scene to walk"),
        ({"scene": 4}, 'the model\'s "scene" names a scene it does not have'),
        ({"scenes": [None]}, "the model's selected scene is not an object"),
        ({"scenes": [{"nodes": 0}]}, "the selected scene's nodes are not a list"),
        ({"scenes": [{"nodes": [{}]}]}, "the scene refers to a node by a non-integer index"),
        ({"scenes": [{"nodes": [9]}]}, "the scene refers to node 9, which the model does not have"),
        ({"nodes": [None]}, "the model's node 0 is not an object"),
        ({"nodes": [{"children": 1}]}, "node 0's children are not a list"),
    ],
)
def test_a_model_whose_scene_cannot_be_walked_is_not_assessed(game, change, cause):
    gltf = hero_gltf(HERO_NODES)
    gltf.update(change)
    write_model(game / OPTIMIZED_HERO, gltf)
    write_required(game, {"models/hero.glb": ["Muzzle"]})
    assert_not_assessed(run_tool(game), cause, OPTIMIZED_HERO)


def test_nodes_that_point_at_each_other_are_walked_once(game):
    gltf = hero_gltf(HERO_NODES)
    gltf["nodes"][2]["children"] = [0]
    write_model(game / OPTIMIZED_HERO, gltf)
    write_required(game, {"models/hero.glb": ["Muzzle", "Hand_R"]})
    result = run_tool(game)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["assets"][0]["metrics"]["missing_named_nodes"]["value"] == 0


@pytest.mark.parametrize(
    "arguments, named",
    [
        (["--required", "art/required-nodes.json", "--root", "build/optimized"], "--route"),
        (["--required", "art/required-nodes.json", "--route", "hand-authored"], "--root"),
        (["--root", "build/optimized", "--route", "hand-authored"], "--required"),
        (["--required", "art/required-nodes.json", "--root", "build/optimized", "--route"], "--route"),
        (["--sheet", "x", "--required", "art/required-nodes.json", "--root", "build/optimized"], "--sheet"),
    ],
)
def test_a_call_without_all_of_its_options_is_not_assessed(game, arguments, named):
    result = subprocess.run(["node", str(TOOL), *arguments], cwd=game, capture_output=True, text=True)
    assert_not_assessed(result, "", named)


def git(repo: Path, *arguments: str) -> str:
    return subprocess.run(["git", *arguments], cwd=repo, capture_output=True, text=True, check=True).stdout


def asset_command_source(tool: Path, route: str) -> str:
    tool_arguments = [str(tool), "--required", "art/required-nodes.json", "--root", "build/optimized", "--route", route]
    return (
        "import { spawnSync } from 'node:child_process';\n"
        f"const toolArguments = {json.dumps(tool_arguments)};\n"
        "const result = spawnSync(process.execPath, toolArguments, { stdio: 'inherit' });\n"
        "process.exit(result.status ?? 1);\n"
    )


def consuming_repo(
    root: Path,
    optimized_nodes: list[str],
    tool: Path = TOOL,
    tool_route: str = "hand-authored",
) -> Path:
    root.mkdir()
    write_model(root / "models" / "hero.glb", hero_gltf(HERO_NODES))
    write_model(root / OPTIMIZED_HERO, hero_gltf(optimized_nodes))
    write_required(root, {"models/hero.glb": ["Muzzle", "Hand_R"]})
    (root / "tools").mkdir()
    (root / "tools" / "measure-assets.mjs").write_text(asset_command_source(tool, tool_route), encoding="utf-8")
    (root / ".studio").mkdir()
    (root / ".studio" / "VERSION").write_text(PINNED_TAG + "\n", encoding="utf-8")
    (root / ".studio" / "implementation_loop.toml").write_text(
        "[packs.game.art]\n"
        'asset_command = "node tools/measure-assets.mjs"\n'
        'routes = ["hand-authored"]\n'
        'required_kinds = ["gltf_nodes"]\n',
        encoding="utf-8",
    )
    git(root, "init", "-q")
    git(root, "config", "user.email", "test@example.org")
    git(root, "config", "user.name", "Test")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "a game with an optimized model")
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


def test_an_optimized_copy_that_lost_a_required_node_fails_check_packs_naming_the_copy_and_the_node(tmp_path):
    repo = consuming_repo(tmp_path / "game", ["Root", "Muzzle"])
    result = check_packs(repo)
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout.splitlines() == [
        f"game.art: gltf_nodes:{OPTIMIZED_HERO}: metric missing_named_nodes is 1, above its max 0",
        f"See {GAME_DOC}",
    ]
    assert f"{OPTIMIZED_HERO}: missing node Hand_R" in result.stderr.splitlines()


def test_an_optimized_copy_that_kept_every_required_node_passes_check_packs(tmp_path):
    repo = consuming_repo(tmp_path / "game", HERO_NODES)
    result = check_packs(repo)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines() == ["game.art: 1 assets within budget"]
    assert result.stderr == ""


def test_a_tool_route_the_repository_does_not_declare_fails_check_packs(tmp_path):
    repo = consuming_repo(tmp_path / "game", HERO_NODES, tool_route="generated")
    result = check_packs(repo)
    assert result.returncode == 1
    assert result.stdout.splitlines()[0] == (
        f"game.art: gltf_nodes:{OPTIMIZED_HERO}: route \"generated\" is not in this repository's routes (hand-authored)"
    )


def test_a_model_the_tool_could_not_assess_fails_check_packs_with_the_cause(tmp_path):
    repo = consuming_repo(tmp_path / "game", HERO_NODES)
    (repo / OPTIMIZED_HERO).unlink()
    git(repo, "commit", "-qam", "the optimizer dropped the model")
    result = check_packs(repo)
    assert result.returncode == 1
    assert result.stdout.splitlines()[0] == "game.art: asset command exited 3: node tools/measure-assets.mjs"
    assert f"not assessed: the model does not exist under --root: {OPTIMIZED_HERO}" in result.stderr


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


def test_the_pinned_engines_copy_of_the_tool_runs_from_a_consuming_repository(pinned_engine, tmp_path):
    engine_tool = pinned_engine / "packs" / "game" / "tools" / "gltf_named_nodes.mjs"
    repo = consuming_repo(tmp_path / "game", ["Root", "Muzzle"], tool=engine_tool)
    measured = run_tool(repo, tool=engine_tool)
    assert measured.returncode == 0, measured.stderr
    assert json.loads(measured.stdout)["assets"][0]["metrics"] == {"missing_named_nodes": {"value": 1, "max": 0}}
    result = check_packs(repo, run_phase=pinned_engine / "run_phase.py")
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout.splitlines() == [
        f"game.art: gltf_nodes:{OPTIMIZED_HERO}: metric missing_named_nodes is 1, above its max 0",
        f"See {pinned_engine / 'packs' / 'game' / 'ASSET_PIPELINE.md'}",
    ]
    assert f"{OPTIMIZED_HERO}: missing node Hand_R" in result.stderr.splitlines()
    assert git(repo, "status", "--porcelain", "--untracked-files=all") == ""


AMENDED_RULE = "No pack-specific logic in Studio's own code, but a pack may carry a measuring tool."


@pytest.mark.parametrize("document", [GAME_DOC, PACK_SPEC])
def test_the_amended_pack_rule_is_stated(document):
    text = " ".join(document.read_text(encoding="utf-8").split())
    assert AMENDED_RULE in text
    assert "No pack-specific Python." not in text


def test_the_game_doc_lists_the_gltf_nodes_kind_its_tool_and_required_kinds():
    text = GAME_DOC.read_text(encoding="utf-8")
    assert "| `gltf_nodes` | `missing_named_nodes` |" in text
    assert "packs/game/tools/gltf_named_nodes.mjs" in text
    assert 'required_kinds = ["gltf_nodes"]' in text
    assert "not assessed:" in text
