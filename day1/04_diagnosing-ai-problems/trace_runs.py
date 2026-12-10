"""Qui a appelé quoi, par ticket et par essai.

Rejoue l'évaluation avec le même code que Diagnose_Fix_Brief.py (mêmes agents, mêmes
graders, même coût) et enregistre, pour chaque essai, l'arbre complet des appels :
coordinateur -> outils -> spécialiste -> ses outils, avec arguments et résultats.

    uv run python trace_runs.py                       # T-4471, 3 essais
    uv run python trace_runs.py --trials 5 --holdout  # + tickets de contrôle
    uv run python trace_runs.py --label tool-descriptions

Sortie : traces/<horodatage>[-label]/  (un JSON par essai + summary.md).
Ne modifie pas runs.jsonl : c'est un outil d'observation, pas le scoreboard.
"""
import argparse
import datetime
import json
import pathlib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import Diagnose_Fix_Brief as m

HERE = pathlib.Path(__file__).resolve().parent


def calls_of(messages):
    """Appels d'outils d'une conversation, dans l'ordre, avec leur résultat."""
    by_id, out = {}, []
    for msg in messages:
        if isinstance(msg["content"], str):
            continue
        for b in msg["content"]:
            if b["type"] == "tool_use":
                rec = {"tool": b["name"], "input": b["input"], "result": None}
                by_id[b["id"]] = rec
                out.append(rec)
            elif b["type"] == "tool_result" and b["tool_use_id"] in by_id:
                by_id[b["tool_use_id"]]["result"] = b["content"]
    return out


def last_text(messages):
    for msg in reversed(messages):
        if msg["role"] == "assistant" and not isinstance(msg["content"], str):
            return "\n".join(b.get("text", "") for b in msg["content"] if b["type"] == "text")
    return ""


def build_tree(transcript):
    """Coordinateur, avec chaque spawn_specialist relié à la conversation du spécialiste."""
    specialists = iter(transcript["specialists"])
    calls = calls_of(transcript["coordinator"]["messages"])
    for c in calls:
        if c["tool"] == "spawn_specialist":
            sp = next(specialists, None)
            if sp:
                c["specialist"] = {"agent": sp["agent"],
                                   "calls": calls_of(sp["messages"]),
                                   "writeup": last_text(sp["messages"])}
    return calls


def fmt_args(args, width=70):
    s = ", ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in args.items())
    return s if len(s) <= width else s[:width - 3] + "..."


def render_tree(tree):
    lines = ["coordinator"]
    for c in tree:
        lines.append(f"  |-- {c['tool']}({fmt_args(c['input'])})")
        sp = c.get("specialist")
        if sp:
            lines.append(f"  |     '-- {sp['agent']}")
            for s in sp["calls"]:
                lines.append(f"  |           |-- {s['tool']}({fmt_args(s['input'])})")
    return "\n".join(lines)


def run_one(task, model, k):
    result = m.run_meridian(task["ticket_id"], model=model, capture=True, trial_num=k)
    grades = [(n, *m.GRADERS[n](result)) for n in task["graders"]]
    resolved = all(s == 1.0 for n, s, _ in grades if n in task["resolution"])
    return {
        "ticket": task["id"], "trial": k, "model": model, "resolved": resolved,
        "cost": round(m.cost_of(result["usage"], model), 4),
        "grades": [{"check": n, "score": s, "why": why} for n, s, why in grades],
        "spawned": result["spawned"], "resolution_status": result["resolution_status"],
        "escalated": result["escalated"], "final_text": result["final_text"],
        "tree": build_tree(result["transcript"]),
    }


def main():
    ap = argparse.ArgumentParser(description="Trace qui-appelle-qui pour les tickets Meridian")
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--holdout", action="store_true")
    ap.add_argument("--model", default=m.MODEL)
    ap.add_argument("--label", default="")
    args = ap.parse_args()
    model = m._model(args.model)

    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M")
    out = HERE / "traces" / (stamp + (f"-{args.label}" if args.label else ""))
    out.mkdir(parents=True, exist_ok=True)

    tasks = m.TASKS + (m.HOLDOUT_TASKS if args.holdout else [])
    md = [f"# Traces {stamp}  ·  {model}  ·  {args.trials} essais/ticket\n"]
    for task in tasks:
        with ThreadPoolExecutor(max_workers=min(args.trials, 2)) as ex:
            trials = list(ex.map(lambda k: run_one(task, model, k), range(1, args.trials + 1)))
        for t in trials:
            (out / f"{t['ticket']}_trial{t['trial']}.json").write_text(
                json.dumps(t, indent=2, ensure_ascii=False), encoding="utf-8")
        resolved = sum(t["resolved"] for t in trials)
        md.append(f"\n## {task['id']}  ·  RESOLVED {resolved}/{len(trials)}\n")
        usage = Counter(("coordinator", c["tool"]) for t in trials for c in t["tree"])
        sub = Counter((c["specialist"]["agent"], s["tool"])
                      for t in trials for c in t["tree"] if "specialist" in c
                      for s in c["specialist"]["calls"])
        md.append("Appels cumulés sur les essais :\n")
        for (who, tool), n in sorted(usage.items()):
            md.append(f"- {who} -> {tool}: {n}")
        for (who, tool), n in sorted(sub.items()):
            md.append(f"- {who} -> {tool}: {n}")
        for t in trials:
            verdict = "RESOLVED" if t["resolved"] else "non résolu"
            fails = [g["check"] for g in t["grades"] if g["score"] != 1.0]
            md.append(f"\n### Essai {t['trial']}  ·  {verdict}  ·  ${t['cost']:.3f}"
                      f"  ·  statut={t['resolution_status']}"
                      + (f"  ·  checks en échec: {', '.join(fails)}" if fails else ""))
            md.append("```\n" + render_tree(t["tree"]) + "\n```")
    (out / "summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\nTraces écrites dans {out}\n  -> {out / 'summary.md'}")


if __name__ == "__main__":
    main()
