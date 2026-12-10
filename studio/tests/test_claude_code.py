from __future__ import annotations

import json
from pathlib import Path

import pytest

import run_phase
from conftest import record_fixture_roles, make_prepare_args, make_finalize_args

REPO_ROOT = Path(__file__).resolve().parents[2]
COMMAND_FILE = REPO_ROOT / ".claude" / "commands" / "run-phase.md"
STUDIO_COMMAND_FILE = REPO_ROOT / ".claude" / "commands" / "run-studio-phase.md"


class TestSlashCommand:
    @pytest.fixture(autouse=True)
    def _load_command(self):
        assert COMMAND_FILE.exists(), f"Missing {COMMAND_FILE}"
        self.content = COMMAND_FILE.read_text()

    def test_command_references_prepare(self):
        assert "studio prepare " in self.content

    def test_command_references_finalize(self):
        assert "studio finalize " in self.content

    def test_command_references_agent_separation(self):
        assert "debate-role" in self.content
        assert "separate" in self.content.lower()

    def test_command_references_verdict(self):
        assert "VERDICT: APPROVED" in self.content
        assert "VERDICT: REJECTED" in self.content

    def test_command_passes_the_users_arguments_without_a_placeholder(self):
        assert "<the user's arguments>" in self.content
        assert "$ARGUMENTS" not in self.content


class TestMarketPhaseE2E:
    def test_market_prepare_execute_finalize(self, studio_root):
        run_id = run_phase.prepare_run(
            make_prepare_args(phase="market", text="A cozy farming sim")
        )
        run_dir = studio_root / "output" / "market" / run_id

        assert run_dir.exists()
        assert (run_dir / "instructions.md").exists()
        assert (run_dir / "run.json").exists()

        instructions = (run_dir / "instructions.md").read_text()
        assert "Market Growth Strategist" in instructions
        assert "Reality Check" in instructions

        (run_dir / "advocate_1.md").write_text(
            "# Market Advocate Proposal\n\n"
            "## Target Audience\n\n"
            "Casual gamers aged 18-35 who enjoy relaxation games.\n\n"
            "## Value Proposition\n\n"
            "Unique blend of farming mechanics with social deduction.\n\n"
            "## Go-to-Market\n\n"
            "Steam Early Access with Discord community building.\n\n"
            "## KPIs\n\n"
            "- Wishlist conversions > 15%\n"
            "- D7 retention > 25%\n"
        )

        (run_dir / "contrarian_1.md").write_text(
            "# Market Contrarian Review\n\n"
            "The proposal has promise but critical gaps:\n\n"
            "VERDICT: REJECTED\n\n"
            "1. No competitive analysis — similar games exist\n"
            "2. TAM estimate missing entirely\n"
            "3. Discord-only GTM is too narrow\n"
        )

        (run_dir / "advocate_2.md").write_text(
            "# Market Advocate Proposal (Revised)\n\n"
            "## Competitive Analysis\n\n"
            "Compared to Stardew Valley, Among Us, and Phasmophobia.\n\n"
            "## TAM\n\n"
            "Farming sim market: $2B. Social deduction: $500M. Overlap niche: ~$200M.\n\n"
            "## Expanded GTM\n\n"
            "Steam + Discord + TikTok influencer partnerships + Reddit community.\n\n"
            "## Target Audience\n\n"
            "Core: 18-35 casual. Secondary: Among Us fans seeking depth.\n\n"
            "## KPIs\n\n"
            "- Wishlist conversions > 15%\n"
            "- D7 retention > 25%\n"
        )

        (run_dir / "contrarian_2.md").write_text(
            "# Market Contrarian Review (Round 2)\n\n"
            "The revised proposal addresses key concerns:\n"
            "- Competitive analysis is solid\n"
            "- TAM estimate is conservative and defensible\n"
            "- Multi-channel GTM is realistic\n\n"
            "VERDICT: APPROVED\n\n"
            "Proceed with implementation phase.\n"
        )

        (run_dir / "implementation.md").write_text(
            "# Market Research Implementation\n\n"
            "## Target Audience Profile\n\nCore segment defined.\n"
            "## Competitor Analysis\n\n3 comparables analyzed.\n"
            "## Value Proposition\n\nUnique blend articulated.\n"
            "## Go-to-Market Plan\n\nMulti-channel approach.\n"
            "## Success Metrics\n\nKPIs established.\n"
        )

        (run_dir / "summary.md").write_text(
            "# Run Summary\n\n"
            "## Input\nA cozy farming sim with social deduction mechanics.\n\n"
            "## Iterations\n2 rounds. First rejected for missing competitive analysis.\n\n"
            "## Verdict\nAPPROVED after addressing gaps.\n\n"
            "## Key Recommendations\n"
            "- Target 18-35 casual gamers\n"
            "- Multi-channel GTM (Steam, Discord, TikTok, Reddit)\n"
            "- Conservative $200M niche TAM\n\n"
            "## Hand-off\nReview the plan.\n"
        )

        record_fixture_roles(run_dir)
        run_phase.finalize_run(
            make_finalize_args(
                phase="market", run_id=run_id,
                verdict="APPROVED",
            )
        )

        meta = json.loads((run_dir / "run.json").read_text())
        assert meta["status"] == "COMPLETED"
        assert meta["verdict"] == "APPROVED"
        assert meta["iterations_run"] == 2

        index = (studio_root / "output" / "index.md").read_text()
        assert run_id in index


class TestTechPhaseE2E:
    def test_tech_prepare_execute_finalize(self, studio_root):
        run_id = run_phase.prepare_run(
            make_prepare_args(phase="tech", text="Build multiplayer lobby system")
        )
        run_dir = studio_root / "output" / "tech" / run_id

        instructions = (run_dir / "instructions.md").read_text()
        assert "Technical Architect" in instructions
        assert "SRE" in instructions

        (run_dir / "advocate_1.md").write_text(
            "# Tech Advocate\n\n"
            "## Architecture\n\nWebSocket-based lobby with Redis pub/sub.\n\n"
            "## Stack\n\nNode.js + Socket.io + Redis.\n\n"
            "## Testing\n\nIntegration tests for connection lifecycle.\n"
        )

        (run_dir / "contrarian_1.md").write_text(
            "# Tech Contrarian\n\n"
            "Architecture is sound. WebSocket + Redis is proven.\n"
            "Minor concern: add connection pooling limits.\n\n"
            "VERDICT: APPROVED\n"
        )

        (run_dir / "implementation.md").write_text(
            "# Technical Implementation\n\n"
            "## Architecture\n\nWebSocket lobby server.\n"
            "## Stack\n\nNode.js, Socket.io, Redis.\n"
            "## Tests\n\nConnection lifecycle tests.\n"
            "## Code\n\nLobby manager implementation.\n"
        )

        (run_dir / "summary.md").write_text(
            "# Summary\n\nApproved in 1 iteration. WebSocket + Redis architecture.\n\n## Hand-off\nReview the plan.\n"
        )

        record_fixture_roles(run_dir)
        run_phase.finalize_run(
            make_finalize_args(
                phase="tech", run_id=run_id,
                verdict="APPROVED",
            )
        )

        meta = json.loads((run_dir / "run.json").read_text())
        assert meta["status"] == "COMPLETED"
        assert meta["verdict"] == "APPROVED"
        assert meta["iterations_run"] == 1


class TestPersonaOverrides:
    def test_personas_toml_overrides_tech_advocate(self, studio_root):
        studio_dir = studio_root / ".studio"
        studio_dir.mkdir(exist_ok=True)
        (studio_dir / "personas.toml").write_text(
            "[tech]\n"
            'advocate = "Rust Systems Architect — define a performant ECS '
            'architecture for the Turbo Genesis SDK."\n'
            "\n"
            "[tech.implementer]\n"
            'title = "Rust Systems Architect & Code Generator"\n',
            encoding="utf-8",
        )

        run_id = run_phase.prepare_run(
            make_prepare_args(phase="tech", text="Build multiplayer lobby system")
        )
        run_dir = studio_root / "output" / "tech" / run_id
        instructions = (run_dir / "instructions.md").read_text()

        assert "Rust Systems Architect" in instructions
        assert "Technical Architect" not in instructions


class TestInstructionContent:
    def test_instructions_contain_finalize_command(self, studio_root):
        run_id = run_phase.prepare_run(
            make_prepare_args(phase="tech", text="Build API")
        )
        run_dir = studio_root / "output" / "tech" / run_id
        instructions = (run_dir / "instructions.md").read_text()

        assert "run_phase.py" in instructions
        assert "finalize --phase tech" in instructions
        assert run_id in instructions


class TestStudioSlashCommand:
    @pytest.fixture(autouse=True)
    def _load_command(self):
        assert STUDIO_COMMAND_FILE.exists(), f"Missing {STUDIO_COMMAND_FILE}"
        self.content = STUDIO_COMMAND_FILE.read_text()

    def test_command_references_studio_phase(self):
        assert "--phase studio" in self.content

    def test_command_references_role_pack(self):
        assert "role-pack" in self.content or "role_pack" in self.content

    def test_command_references_agent_separation(self):
        assert "separate" in self.content.lower()

    def test_command_references_integrator(self):
        assert "Integrator" in self.content
        assert "integrator.md" in self.content

    def test_command_references_role_file_naming(self):
        assert "advocate--" in self.content
        assert "contrarian--" in self.content

    def test_command_passes_the_users_arguments_without_a_placeholder(self):
        assert "<the user's arguments>" in self.content
        assert "$ARGUMENTS" not in self.content

    def test_command_references_sequential_processing(self):
        assert "sequentially" in self.content.lower() or "sequential" in self.content.lower()

    def test_command_references_integrator_duel(self):
        assert "Integrator Advocate" in self.content
        assert "Integrator Contrarian" in self.content


class TestStudioPhaseE2E:
    @pytest.fixture
    def studio_prepared(self, studio_root):
        run_id = run_phase.prepare_run(
            make_prepare_args(phase="studio", text="Improve Studio workflow")
        )
        run_dir = studio_root / "output" / "studio" / run_id
        return run_dir

    def test_studio_prepare_has_role_menu(self, studio_prepared):
        instructions = (studio_prepared / "instructions.md").read_text()
        assert "Role Menu" in instructions
        assert "Marketing Lead" in instructions
        assert "Engineering Lead" in instructions
        assert "advocate--marketing--" in instructions

        meta = json.loads((studio_prepared / "run.json").read_text())
        assert "studio_roles" in meta
        assert "marketing" in meta["studio_roles"]["invited"]
        assert "engineering" in meta["studio_roles"]["invited"]

    def test_studio_full_workflow(self, studio_root):
        run_id = run_phase.prepare_run(
            make_prepare_args(
                phase="studio",
                text="Add AI-powered critique engine",
                roles=["+marketing", "+engineering", "-design"],
            )
        )
        run_dir = studio_root / "output" / "studio" / run_id
        meta = json.loads((run_dir / "run.json").read_text())
        invited = meta["studio_roles"]["invited"]
        assert "marketing" in invited
        assert "engineering" in invited

        (run_dir / "advocate--marketing--01.md").write_text(
            "# Marketing Advocate\n\n"
            "## Audience\n\nIndie developers seeking AI feedback.\n\n"
            "## GTM\n\nProduct Hunt launch + dev community outreach.\n\n"
            "## KPIs\n\n- 500 signups in first month\n"
        )
        (run_dir / "contrarian--marketing--01.md").write_text(
            "# Marketing Contrarian\n\n"
            "Solid approach for indie market.\n\n"
            "VERDICT: APPROVED\n"
        )

        (run_dir / "advocate--engineering--01.md").write_text(
            "# Engineering Advocate\n\n"
            "## Architecture\n\nLLM pipeline with async processing.\n\n"
            "## Stack\n\nPython + FastAPI + Claude API.\n"
        )
        (run_dir / "contrarian--engineering--01.md").write_text(
            "# Engineering Contrarian\n\n"
            "VERDICT: REJECTED\n\n"
            "1. No cost controls on API calls\n"
            "2. Missing fallback for API outages\n"
        )
        (run_dir / "advocate--engineering--02.md").write_text(
            "# Engineering Advocate (Revised)\n\n"
            "## Architecture\n\nLLM pipeline with rate limiting and circuit breaker.\n\n"
            "## Cost Controls\n\nPer-request budget cap, daily spending limit.\n\n"
            "## Fallbacks\n\nGraceful degradation to rule-based critique.\n"
        )
        (run_dir / "contrarian--engineering--02.md").write_text(
            "# Engineering Contrarian (Round 2)\n\n"
            "Cost controls and fallbacks address concerns.\n\n"
            "VERDICT: APPROVED\n"
        )

        (run_dir / "integrator.md").write_text(
            "# Integrator\n\n"
            "### Integrator Advocate\n\n"
            "Phase 1: Build critique pipeline with cost controls.\n"
            "Phase 2: Launch to indie developers via Product Hunt.\n"
            "Phase 3: Iterate based on usage data.\n\n"
            "### Integrator Contrarian\n\n"
            "Plan is sound but Phase 2 needs success criteria before launch.\n\n"
            "VERDICT: APPROVED\n\n"
            "### Integrated Plan\n\n"
            "1. Build pipeline with rate limiting (2 weeks)\n"
            "2. Define launch success criteria (1 week)\n"
            "3. Product Hunt launch (1 day)\n"
            "4. Monitor and iterate (ongoing)\n"
        )

        integrator = (run_dir / "integrator.md").read_text()
        for stance, following in [("Advocate", "Integrator Contrarian"), ("Contrarian", "Integrated Plan")]:
            section = integrator.split(f"### Integrator {stance}\n", 1)[1].split("### " + following, 1)[0]
            (run_dir / f"integrator-{stance.lower()}_1.md").write_text(section.strip())

        (run_dir / "summary.md").write_text(
            "# Studio Run Summary\n\n"
            "## Roles\n"
            "- Marketing: APPROVED (1 iteration)\n"
            "- Engineering: APPROVED (2 iterations)\n\n"
            "## Integrated Plan\n"
            "4-phase rollout for AI critique engine.\n\n"
            "## Hand-off\nReview the plan.\n"
        )

        record_fixture_roles(run_dir)
        run_phase.finalize_run(
            make_finalize_args(
                phase="studio", run_id=run_id,
                verdict="APPROVED",
            )
        )

        final_meta = json.loads((run_dir / "run.json").read_text())
        assert final_meta["status"] == "COMPLETED"
        assert final_meta["verdict"] == "APPROVED"
        assert "marketing" in final_meta["studio_roles"]["completed"]
        assert "engineering" in final_meta["studio_roles"]["completed"]

    def test_studio_instructions_have_integrator_duel(self, studio_prepared):
        instructions = (studio_prepared / "instructions.md").read_text()

        assert "Integrator Duel" in instructions
        assert "Integrator Advocate" in instructions
        assert "Integrator Contrarian" in instructions
        assert "integrator.md" in instructions
