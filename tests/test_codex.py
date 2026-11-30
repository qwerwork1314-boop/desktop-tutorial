import json
import stat
import sys
import textwrap

import pytest

from gtao_agent.config import CodexSettings
from gtao_agent.core.clock import FakeClock
from gtao_agent.orchestrator.codex import CodexCli, CodexRun, parse_jsonl_events
from gtao_agent.orchestrator.goals import GoalContract, parse_goal_rule_based
from gtao_agent.orchestrator.strategist import Strategist

SAMPLE = [
    '{"type":"thread.started","thread_id":"t1"}',
    '{"type":"turn.started"}',
    '{"type":"item.completed","item":{"id":"i0","type":"mcp_tool_call","server":"gtao","tool":"emergency_stop","status":"completed","arguments":{"reason":"x"}}}',
    '{"type":"item.completed","item":{"id":"i1","type":"agent_message","text":"{\\"ok\\": true}"}}',
    '{"type":"turn.completed","usage":{"input_tokens":120,"cached_input_tokens":0,"output_tokens":30}}',
    "not json",
]


def test_parse_jsonl_events():
    run = parse_jsonl_events(SAMPLE)
    assert run.ok and run.parsed() == {"ok": True}
    assert run.usage["input_tokens"] == 120
    assert run.tool_calls[0]["tool"] == "emergency_stop"


def test_parse_failure_event():
    run = parse_jsonl_events(['{"type":"turn.failed","error":{"message":"usage limit"}}'])
    assert not run.ok and run.error == "usage limit"


def test_build_command_uses_documented_flags():
    cli = CodexCli(CodexSettings(model="gpt-5-codex", extra_args=["--foo"]), FakeClock().monotonic)
    cmd = cli.build_command(None, __import__("pathlib").Path("out.txt"))
    assert cmd[:3] == ["codex", "exec", "--json"]
    assert (
        "--output-last-message" in cmd
        and "--sandbox" in cmd
        and cmd[cmd.index("--sandbox") + 1] == "read-only"
    )
    assert 'mcp_servers.gtao.url="http://127.0.0.1:8765/mcp"' in cmd
    assert cmd[-2:] == ["--foo", "-"]


def test_missing_binary_reported():
    cli = CodexCli(CodexSettings(binary="definitely-not-codex-xyz"), FakeClock().monotonic)
    run = cli.run("hi")
    assert not run.ok and "not found" in run.error


FAKE_CODEX = textwrap.dedent(
    """\
    #!{python}
    import json, sys
    args = sys.argv[1:]
    prompt = sys.stdin.read()
    out = args[args.index("--output-last-message") + 1]
    if "--output-schema" in args:
        msg = json.dumps({{"goal_id": "g1", "raw_text": "", "mode": "online_solo_heist", "require_invite_only": True,
                          "steps": [{{"activity": "cayo_perico", "approach": "stealth", "stop_before": None}}],
                          "duration_hours": None, "optimize": "completion", "pause_for_humans": False, "notes": ""}})
    else:
        msg = "plain"
    open(out, "w").write(msg)
    print(json.dumps({{"type": "item.completed", "item": {{"type": "agent_message", "text": msg}}}}))
    print(json.dumps({{"type": "turn.completed", "usage": {{"input_tokens": len(prompt), "output_tokens": 5}}}}))
    """
)


@pytest.mark.skipif(sys.platform == "win32", reason="shebang-based fake binary")
def test_cli_subprocess_roundtrip_and_rate_limit(tmp_path):
    fake = tmp_path / "codex"
    fake.write_text(FAKE_CODEX.format(python=sys.executable))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    clk = FakeClock()
    cli = CodexCli(CodexSettings(binary=str(fake), min_interval_s=10), clk.monotonic)
    run = cli.run("parse", GoalContract.json_schema_for_codex())
    assert run.ok, run.error
    assert run.parsed()["mode"] == "online_solo_heist"
    assert run.usage["output_tokens"] == 5
    limited = cli.run("again")
    assert not limited.ok and "rate limited" in limited.error
    clk.advance(11)
    assert cli.run("again").final_message == "plain"


class FakeRunner:
    def __init__(self, reply: CodexRun):
        self.reply = reply
        self.prompts: list[str] = []

    def run(self, prompt, output_schema=None):
        self.prompts.append(prompt)
        return self.reply


def test_strategist_goal_parse_codex_and_fallback():
    good = json.dumps(
        {
            "mode": "online_rotation",
            "require_invite_only": True,
            "steps": [],
            "duration_hours": 3,
            "optimize": "gta_per_hour",
            "pause_for_humans": False,
            "notes": "",
            "goal_id": "x",
            "raw_text": "",
        }
    )
    goal, src = Strategist(FakeRunner(CodexRun(True, good))).parse_goal("grind 3h")
    assert src == "codex" and goal.duration_hours == 3 and goal.raw_text == "grind 3h"
    goal, src = Strategist(FakeRunner(CodexRun(True, "not json"))).parse_goal("run cayo stealth")
    assert src == "rules" and goal.steps[0].activity == "cayo_perico"
    goal, src = Strategist(None).parse_goal("run cayo")
    assert src == "rules"


def test_strategist_step_validates_decision():
    decision = json.dumps(
        {
            "status": "blocked",
            "summary": "navigation is a stub",
            "actions_taken": [],
            "next_step": "wait for Phase 2",
            "blockers": ["navigate_to_objective stub"],
        }
    )
    runner = FakeRunner(CodexRun(True, decision, usage={"input_tokens": 9}))
    goal = parse_goal_rule_based("run cayo perico stealth solo")
    rec = Strategist(runner).step(goal, ["skill_finished x: ok"])
    assert rec.run_ok and rec.decision is not None and rec.decision.status == "blocked"
    assert "Never attempt per-frame" in runner.prompts[0] and goal.goal_id in runner.prompts[0]
    bad = Strategist(FakeRunner(CodexRun(True, '{"status":"maybe"}'))).step(goal, [])
    assert not bad.run_ok and "invalid decision" in bad.error


def test_codex_schema_is_strict():
    schema = GoalContract.json_schema_for_codex()
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"])
    step = schema["$defs"]["GoalStep"]
    assert step["additionalProperties"] is False and set(step["required"]) == set(step["properties"])


@pytest.mark.parametrize(
    ("text", "mode", "activities"),
    [
        (
            "Start an Invite-Only session and run a full Cayo Perico Heist stealth solo.",
            "online_solo_heist",
            ["cayo_perico"],
        ),
        (
            "Maximize GTA$/hour for the next 3 hours by rotating Cayo Perico and Cluckin' Bell.",
            "online_rotation",
            ["cayo_perico", "cluckin_bell"],
        ),
        (
            "Complete all Diamond Casino preps for The Big Con and pause at the finale lobby for my friends.",
            "online_coop_heist",
            ["diamond_casino"],
        ),
        (
            "Refill armor and snacks, call the Sparrow, and finish the remaining prep missions.",
            "online_solo_heist",
            ["survival_refill"],
        ),
    ],
)
def test_rule_based_parser_on_spec_examples(text, mode, activities):
    g = parse_goal_rule_based(text)
    assert g.mode == mode
    assert [s.activity for s in g.steps] == activities
    if "3 hours" in text:
        assert g.duration_hours == 3 and g.optimize == "gta_per_hour"
    if "Big Con" in text:
        assert (
            g.steps[0].approach == "big_con"
            and g.steps[0].stop_before == "finale_lobby"
            and g.pause_for_humans
        )
