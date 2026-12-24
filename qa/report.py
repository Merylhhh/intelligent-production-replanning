"""Synthèse Markdown pour le poste local et GitHub Actions."""
import json
from pathlib import Path
from collections import Counter, defaultdict
from xml.etree import ElementTree

from qa.suites import category


def report():
    counts = defaultdict(Counter)
    for path in Path("reports").glob("*.xml"):
        if path.name == "coverage.xml":
            continue
        for case in ElementTree.parse(path).iter("testcase"):
            module = case.get("classname","").split(".")[-1]
            group = {"test_browser":"browser","test_load":"load"}.get(module, category(module))
            status = "failure" if any(case.find(k) is not None for k in ("error","failure")) else (
                "skipped" if case.find("skipped") is not None else "passed")
            counts[group][status] += 1
    print("| Suite | Réussis | Échecs | Ignorés |")
    print("|---|---:|---:|---:|")
    for name, row in sorted(counts.items()):
        print(f"| {name} | {row['passed']} | {row['failure']} | {row['skipped']} |")
    path = Path("reports/coverage.json")
    if path.exists():
        data = json.loads(path.read_text(encoding="utf8"))
        for prefix in ("app/", "dashboard/"):
            summary = Counter()
            uncovered = []
            for name, item in data["files"].items():
                if name.replace(chr(92),"/").startswith(prefix):
                    metrics = item["summary"]
                    if metrics["num_statements"] and not metrics["covered_lines"]:
                        uncovered.append(name)
                    summary.update({k:v for k,v in metrics.items() if isinstance(v,int)})
            print(f"\n{prefix} · {summary['covered_lines']}/{summary['num_statements']} lignes "
                  f"({100*summary['covered_lines']/max(1,summary['num_statements']):.1f} %)")
            print("Modules sans ligne exécutée", ", ".join(uncovered) or "aucun")


if __name__ == "__main__":
    report()
