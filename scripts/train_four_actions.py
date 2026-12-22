"""Train four-action agents offline. Never replace the serving model implicitly."""
import json
from pathlib import Path

from app.rl import dqn_training, ppo_training
from app.rl.dqn import DQN
from app.rl.ppo import PPO
from app.rl.training import fit, evaluate
from app.rl.workshop import EXTRA, MODEL
from scripts.train_dqn import load_days, paired
from scripts.workshop_cases import ACTIONS, OUT, SPLITS


def write(name, value):
    (OUT / name).write_text(json.dumps(value, allow_nan=False, indent=2 if name=="benchmark.json" else None)+"\n")


def main():
    train, val, test = [load_days(OUT, split, n, start) for split, (start, n) in SPLITS.items()]
    if len({d["seed"] for d in train+val+test}) != len(train)+len(val)+len(test):
        raise ValueError("Overlapping splits")
    report = dict(splits=SPLITS, actions=ACTIONS, validation={}, test={}, paired_vs_cp_sat={})
    def assess(model, days):
        return evaluate(model, days, actions=ACTIONS)

    table = max((fit(train, detail, actions=ACTIONS) for detail in (False, True)),
                key=lambda m: assess(m, val)[0]["RL"]["score"])
    report["validation"]["FQI"] = dict(score=assess(table, val)[0]["RL"]["score"], detailed=table.detailed)
    write("fqi.json", table.model_dump())
    agents = {"FQI":table, "DQN3":DQN(json.loads(MODEL.read_bytes()), EXTRA)}
    for name, module, loader in [("DQN",dqn_training,DQN), ("PPO",ppo_training,PPO)]:
        raw, best, _ = module.train(train, val, extra=EXTRA, actions=ACTIONS)
        agents[name] = loader(raw, EXTRA, ACTIONS)
        write(name.lower()+".json", raw)
        report["validation"][name] = best
        print(name, best, flush=True)
    runs = {}
    for name, model in agents.items():
        summary, rows = assess(model, test)
        report["test"][name] = dict(**summary["RL"], version=model.version)
        runs[name] = rows["RL"]
    for action in ACTIONS:
        report["test"][action] = summary[action]
        runs[action] = rows[action]
    for name, values in runs.items():
        report["paired_vs_cp_sat"][name] = paired(values, runs["CP-SAT"])
        print(name, report["test"][name]["score"])
    report["dqn4_vs_dqn3"] = paired(runs["DQN"], runs["DQN3"])
    write("benchmark.json", report)


if __name__ == "__main__":
    main()
