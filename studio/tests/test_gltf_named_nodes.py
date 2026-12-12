from __future__ import annotations

import copy
import json
import shlex
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from pinned_engine_support import REPO, copy_engine, git, init_repository
from test_launcher import Machine, _commit_all, _pinned

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="the measuring tool runs on node")

STUDIO_DIR = REPO / "studio"
RUN_PHASE = STUDIO_DIR / "run_phase.py"
TOOL_IN_ENGINE = Path("packs") / "game" / "tools" / "gltf_named_nodes.mjs"
TOOL = STUDIO_DIR / TOOL_IN_ENGINE
GAME_DOC = STUDIO_DIR / "packs" / "game" / "ASSET_PIPELINE.md"
PACK_SPEC = REPO / "specs" / "pack-mechanism.md"
AMENDED_PACK_RULE = "No pack-specific logic in Studio's own code, but a pack may carry a measuring tool."
RELEASE_TAG = "v1.0.0"
REQUIRED_LIST = "art/required-nodes.json"
OPTIMIZED_ROOT = "build/optimized"
ROUTE = "hand-authored"

HERO = {
    "asset": {"version": "2.0"},
    "scene": 0,
    "scenes": [{"nodes": [0]}, {"nodes": [3]}],
    "nodes": [
        {"name": "Hero", "children": [1, 2]},
        {"name": "Muzzle"},
        {"name": "Hand_R"},
        {"name": "Spare"},
    ],
}


def without_name(document: dict, name: str) -> dict:
    changed = copy.deepcopy(document)
    for node in changed["nodes"]:
        if node.get("name") == name:
            del node["name"]
    return changed


def glb_bytes(document: dict) -> bytes:
    text = json.dumps(document).encode("utf-8")
    text += b" " * (-len(text) % 4)
    chunk = struct.pack("<II", len(text), 0x4E4F534A) + text
    return struct.pack("<III", 0x46546C67, 2, 12 + len(chunk)) + chunk


def write_model(path: Path, document: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix == ".glb":
        path.write_bytes(glb_bytes(document))
    else:
        path.write_text(json.dumps(document), encoding="utf-8")


def write_required(game: Path, required: object) -> None:
    path = game / REQUIRED_LIST
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(required), encoding="utf-8")


def run_tool(game: Path, tool: Path = TOOL, route: str | None = ROUTE) -> subprocess.CompletedProcess:
    arguments = ["node", str(tool), "--required", REQUIRED_LIST, "--root", OPTIMIZED_ROOT]
    if route is not None:
        arguments += ["--route", route]
    return subprocess.run(arguments, cwd=game, capture_output=True, text=True)


def expected_report(model: str, missing: int) -> dict:
    return {
        "assets": [
            {
                "id": f"gltf_nodes:{OPTIMIZED_ROOT}/{model}",
                "kind": "gltf_nodes",
                "route": ROUTE,
                "metrics": {"missing_named_nodes": {"value": missing, "max": 0}},
            }
        ]
    }


@pytest.fixture
def game(tmp_path) -> Path:
    root = tmp_path / "game"
    root.mkdir()
    return root


@pytest.mark.parametrize("model", ["models/hero.gltf", "models/hero.glb"])
def test_a_required_child_node_in_the_target_scene_is_present(game, model):
    write_model(game / OPTIMIZED_ROOT / model, HERO)
    write_required(game, {model: ["Hand_R", "Muzzle"]})

    result = run_tool(game)

    assert (result.returncode, result.stderr) == (0, "")
    assert json.loads(result.stdout) == expected_report(model, 0)


@pytest.mark.parametrize("model", ["models/hero.gltf", "models/hero.glb"])
def test_a_name_reachable_only_from_another_scene_is_missing(game, model):
    write_model(game / OPTIMIZED_ROOT / model, HERO)
    write_required(game, {model: ["Hand_R", "Spare"]})

    result = run_tool(game)

    assert result.returncode == 0
    assert json.loads(result.stdout) == expected_report(model, 1)
    assert result.stderr == f"{OPTIMIZED_ROOT}/{model}: missing node Spare\n"


def test_the_scene_entry_picks_which_scene_is_walked(game):
    write_model(game / OPTIMIZED_ROOT / "hero.gltf", dict(HERO, scene=1))
    write_required(game, {"hero.gltf": ["Spare", "Hand_R", "Muzzle"]})

    result = run_tool(game)

    assert json.loads(result.stdout) == expected_report("hero.gltf", 2)
    assert result.stderr.splitlines() == [
        f"{OPTIMIZED_ROOT}/hero.gltf: missing node Hand_R",
        f"{OPTIMIZED_ROOT}/hero.gltf: missing node Muzzle",
    ]


def test_the_only_scene_is_walked_when_no_scene_entry_names_one(game):
    document = {key: value for key, value in HERO.items() if key != "scene"}
    document["scenes"] = [{"nodes": [0]}]
    write_model(game / OPTIMIZED_ROOT / "hero.glb", document)
    write_required(game, {"hero.glb": ["Hand_R", "Spare"]})

    result = run_tool(game)

    assert json.loads(result.stdout) == expected_report("hero.glb", 1)


def test_a_name_listed_twice_counts_once(game):
    write_model(game / OPTIMIZED_ROOT / "hero.glb", HERO)
    write_required(game, {"hero.glb": ["Gone", "Gone"]})

    result = run_tool(game)

    assert json.loads(result.stdout) == expected_report("hero.glb", 1)


def test_every_listed_model_gets_its_own_asset(game):
    write_model(game / OPTIMIZED_ROOT / "hero.glb", HERO)
    write_model(game / OPTIMIZED_ROOT / "props" / "crate.gltf", without_name(HERO, "Muzzle"))
    write_required(game, {"hero.glb": ["Muzzle"], "props/crate.gltf": ["Muzzle"]})

    result = run_tool(game)

    measured = {asset["id"]: asset["metrics"]["missing_named_nodes"]["value"]
                for asset in json.loads(result.stdout)["assets"]}
    assert measured == {
        f"gltf_nodes:{OPTIMIZED_ROOT}/hero.glb": 0,
        f"gltf_nodes:{OPTIMIZED_ROOT}/props/crate.gltf": 1,
    }


def no_list(game: Path) -> None:
    write_model(game / OPTIMIZED_ROOT / "hero.glb", HERO)


def empty_list(game: Path) -> None:
    write_required(game, {})


def list_with_no_names(game: Path) -> None:
    write_required(game, {"hero.glb": []})


def model_absent_under_root(game: Path) -> None:
    write_model(game / "hero.glb", HERO)
    write_required(game, {"hero.glb": ["Muzzle"]})


def model_path_leaving_root(game: Path) -> None:
    write_model(game / "build" / "hero.glb", HERO)
    write_required(game, {"../hero.glb": ["Muzzle"]})


def text_that_is_not_gltf(game: Path) -> None:
    (game / OPTIMIZED_ROOT).mkdir(parents=True)
    (game / OPTIMIZED_ROOT / "hero.glb").write_text("solid hero\nendsolid hero\n", encoding="utf-8")
    write_required(game, {"hero.glb": ["Muzzle"]})


def json_that_is_not_gltf(game: Path) -> None:
    write_model(game / OPTIMIZED_ROOT / "hero.gltf", {"nodes": [{"name": "Muzzle"}], "scenes": [{"nodes": [0]}]})
    write_required(game, {"hero.gltf": ["Muzzle"]})


def json_without_an_asset_version(game: Path) -> None:
    write_model(game / OPTIMIZED_ROOT / "hero.gltf", dict(HERO, asset={}))
    write_required(game, {"hero.gltf": ["Muzzle"]})


def binary_without_a_json_chunk(game: Path) -> None:
    (game / OPTIMIZED_ROOT).mkdir(parents=True)
    (game / OPTIMIZED_ROOT / "hero.glb").write_bytes(struct.pack("<IIIII", 0x46546C67, 2, 20, 0, 0x004E4942))
    write_required(game, {"hero.glb": ["Muzzle"]})


def binary_with_a_truncated_json_chunk(game: Path) -> None:
    model = game / OPTIMIZED_ROOT / "hero.glb"
    write_model(model, HERO)
    data = bytearray(model.read_bytes())
    chunk_length = struct.unpack_from("<I", data, 12)[0]
    struct.pack_into("<I", data, 12, chunk_length + 4)
    model.write_bytes(data)
    write_required(game, {"hero.glb": ["Muzzle"]})


def several_scenes_and_no_scene_entry(game: Path) -> None:
    document = {key: value for key, value in HERO.items() if key != "scene"}
    write_model(game / OPTIMIZED_ROOT / "hero.glb", document)
    write_required(game, {"hero.glb": ["Muzzle"]})


def scene_reaching_a_node_the_model_lacks(game: Path) -> None:
    write_model(game / OPTIMIZED_ROOT / "hero.glb", dict(HERO, scenes=[{"nodes": [9]}]))
    write_required(game, {"hero.glb": ["Muzzle"]})


@pytest.mark.parametrize(
    "arrange, cause, path",
    [
        (no_list, "the required-nodes list is missing", REQUIRED_LIST),
        (empty_list, "the required-nodes list is empty", REQUIRED_LIST),
        (list_with_no_names, "the required-nodes list names no nodes for hero.glb", REQUIRED_LIST),
        (model_absent_under_root, "the model is missing", f"{OPTIMIZED_ROOT}/hero.glb"),
        (model_path_leaving_root, "the model path is outside --root", "build/hero.glb"),
        (text_that_is_not_gltf, "the model is not a glTF file", f"{OPTIMIZED_ROOT}/hero.glb"),
        (json_that_is_not_gltf, "the model is not a glTF file", f"{OPTIMIZED_ROOT}/hero.gltf"),
        (json_without_an_asset_version, "the model is not a glTF file", f"{OPTIMIZED_ROOT}/hero.gltf"),
        (binary_without_a_json_chunk, "the model is not a glTF file", f"{OPTIMIZED_ROOT}/hero.glb"),
        (binary_with_a_truncated_json_chunk, "the model is not a glTF file", f"{OPTIMIZED_ROOT}/hero.glb"),
        (
            several_scenes_and_no_scene_entry,
            "the model has 2 scenes and no scene entry saying which one loads",
            f"{OPTIMIZED_ROOT}/hero.glb",
        ),
        (scene_reaching_a_node_the_model_lacks, "the model's scene reaches node 9", f"{OPTIMIZED_ROOT}/hero.glb"),
    ],
)
def test_an_input_that_cannot_be_measured_is_not_assessed(game, arrange, cause, path):
    arrange(game)

    result = run_tool(game)

    assert (result.returncode, result.stdout) == (3, "")
    assert result.stderr.startswith(f"not assessed: {cause}")
    assert result.stderr.endswith(f": {path}\n")


def test_a_run_without_a_route_is_not_assessed(game):
    write_model(game / OPTIMIZED_ROOT / "hero.glb", HERO)
    write_required(game, {"hero.glb": ["Muzzle"]})

    result = run_tool(game, route=None)

    assert (result.returncode, result.stdout) == (3, "")
    assert result.stderr == "not assessed: --route is missing\n"


@pytest.fixture
def repository(game, tmp_path, monkeypatch) -> Path:
    empty_config = tmp_path / "empty.gitconfig"
    empty_config.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty_config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    write_model(game / "models" / "hero.glb", HERO)
    write_required(game, {"models/hero.glb": ["Muzzle", "Hand_R"]})
    measure = game / "tools" / "measure-assets.sh"
    measure.parent.mkdir()
    measure.write_text(
        f"exec node {shlex.quote(str(TOOL))} --required {REQUIRED_LIST} --root {OPTIMIZED_ROOT} --route {ROUTE}\n",
        encoding="utf-8",
    )
    (game / ".studio").mkdir()
    (game / ".studio" / "implementation_loop.toml").write_text(
        "[packs.game.art]\n"
        'asset_command = "sh tools/measure-assets.sh"\n'
        f'routes = ["{ROUTE}"]\n'
        'required_kinds = ["gltf_nodes"]\n',
        encoding="utf-8",
    )
    init_repository(game)
    return game


def optimize(repository: Path, document: dict) -> None:
    write_model(repository / OPTIMIZED_ROOT / "models" / "hero.glb", document)
    _commit_all(repository, "optimized models")


def check_packs(repository: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(RUN_PHASE), "check-packs"], cwd=repository, capture_output=True, text=True
    )


def saved_stdout(repository: Path) -> dict:
    git_dir = Path(git(repository, "rev-parse", "--absolute-git-dir"))
    saved = json.loads((git_dir / "studio" / "pack-reports" / "game-art.json").read_text(encoding="utf-8"))
    return json.loads(saved["stdout"])


def test_an_optimized_copy_that_lost_a_required_name_fails_check_packs(repository):
    optimize(repository, without_name(HERO, "Hand_R"))

    result = check_packs(repository)

    optimized_copy = f"{OPTIMIZED_ROOT}/models/hero.glb"
    assert result.returncode == 1
    assert result.stdout.splitlines() == [
        f"game.art: gltf_nodes:{optimized_copy}: metric missing_named_nodes is 1, above its max 0",
        f"See {GAME_DOC}",
    ]
    assert result.stderr == f"{optimized_copy}: missing node Hand_R\n"
    assert saved_stdout(repository) == expected_report("models/hero.glb", 1)


def test_an_optimized_copy_that_kept_every_required_name_passes_check_packs(repository):
    optimize(repository, HERO)

    result = check_packs(repository)

    assert (result.returncode, result.stderr) == (0, "")
    assert result.stdout == "game.art: 1 assets within budget\n"
    assert saved_stdout(repository)["assets"][0]["route"] == ROUTE


def test_a_model_the_optimizer_never_wrote_fails_check_packs_as_not_assessed(repository):
    _commit_all(repository, "no optimized models")

    result = check_packs(repository)

    assert result.returncode == 1
    assert result.stdout.splitlines()[0] == "game.art: asset command exited 3: sh tools/measure-assets.sh"
    assert result.stderr == f"not assessed: the model is missing: {OPTIMIZED_ROOT}/models/hero.glb\n"


@pytest.fixture(scope="module")
def release_remote(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("gltf-release").resolve()
    source = root / "studio-source"
    source.mkdir()
    copy_engine(source)
    init_repository(source)
    _commit_all(source, "release one")
    git(source, "tag", "-a", RELEASE_TAG, "-m", "release one")
    remote = root / "remote.git"
    git(root, "clone", "-q", "--bare", str(source), str(remote))
    return remote


def test_the_pinned_engines_copy_measures_a_consuming_repository(release_remote, tmp_path):
    machine = Machine((tmp_path / "cache").resolve(), release_remote)
    project = _pinned(tmp_path / "game", RELEASE_TAG)
    write_model(project / OPTIMIZED_ROOT / "models" / "hero.glb", without_name(HERO, "Hand_R"))
    write_required(project, {"models/hero.glb": ["Muzzle", "Hand_R"]})
    where = machine.run(project, "where", "--engine-dir")
    assert where.returncode == 0, where.stderr
    pinned_tool = Path(where.stdout.strip()) / TOOL_IN_ENGINE
    assert pinned_tool != TOOL

    result = run_tool(project, tool=pinned_tool)

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == expected_report("models/hero.glb", 1)
    assert result.stderr == f"{OPTIMIZED_ROOT}/models/hero.glb: missing node Hand_R\n"


@pytest.mark.parametrize("document", [GAME_DOC, PACK_SPEC])
def test_the_amended_pack_rule_is_stated(document):
    assert AMENDED_PACK_RULE in " ".join(document.read_text(encoding="utf-8").split())


def test_the_game_doc_runs_the_tool_from_the_pinned_engine():
    doc = GAME_DOC.read_text(encoding="utf-8")
    assert f'node "$(motora where --engine-dir)/{TOOL_IN_ENGINE.as_posix()}"' in doc
