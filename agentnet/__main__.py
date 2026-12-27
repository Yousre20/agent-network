"""Command line: python -m agentnet demo | attack NAME | dashboard"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .attacks import ATTACKS, Report, run_attack
from .brain import brain_from_settings
from .scenario import World, build_world
from .studyguide import to_markdown

RUNS = Path(__file__).resolve().parent.parent / "runs"


def show_events(world: World) -> None:
    for e in world.network.ledger.entries:
        if e["kind"] != "join":
            print(f"  {e['seq']:>3}  {e['actor']:<10} {e['what']}" + (f"\n       why: {e['why']}" if e["why"] else ""))


def show_scores(world: World) -> None:
    print("\nReputation (newcomers start at 50)")
    for agent in world.network.snapshot()["agents"]:
        if not agent["human"]:
            print(f"  {agent['name']:<10} {agent['score']:>5.1f}" + ("  quarantined" if agent["quarantined"] else ""))


def show_report(report: Report) -> None:
    print(f"\n=== Attack: {report.attack} ===")
    for step in report.steps:
        print(f"  [{'BLOCKED' if step.blocked else 'ALLOWED'}] {step.tried}\n            {step.response}")
    print(f"  {report.attacker}'s reputation: {report.before:.0f} -> {report.after:.0f}")
    for note in report.notes:
        print(f"  Note: {note}")


def demo(seed: int) -> int:
    brain = brain_from_settings()
    world = build_world(seed, brain)
    print(f"Thinking with: {brain.label}\nMaya asks for a study guide. No person picks the agents.\n")
    contract = world.request_guide()
    show_events(world)
    show_scores(world)
    world.network.ledger.save(RUNS / "demo-log.jsonl")
    if contract is None:
        print("\nNo agent could finish the guide. See the log above.")
        return 1
    path = RUNS / "study-guide.md"
    path.write_text(to_markdown(contract.result), encoding="utf-8")
    print(f"\nStudy guide: {path}\nActivity log intact: {world.network.ledger.intact()}")
    return 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="agentnet", description="A social network for AI agents.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="three agents make a study guide").add_argument("--seed", type=int, default=7)
    attack = commands.add_parser("attack", help="run an attack")
    attack.add_argument("name", choices=[*ATTACKS, "all"])
    attack.add_argument("--seed", type=int, default=7)
    commands.add_parser("dashboard", help="open the control page").add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    if args.command == "demo":
        return demo(args.seed)
    if args.command == "attack":
        for name in ATTACKS if args.name == "all" else [args.name]:
            world, report = run_attack(name, args.seed)
            show_report(report)
            world.network.ledger.save(RUNS / f"attack-{name}-log.jsonl")
        return 0
    from .dashboard import serve
    serve(args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
