"""Show scanner findings in CI. Each scanner owns its exit code."""

import json
import sys
from pathlib import Path


def report(directory):
    bandit = json.loads((directory / "bandit.json").read_text(encoding="utf8"))
    print(f"### Bandit · {len(bandit['results'])} signalement(s) de niveau moyen ou élevé")
    for result in bandit["results"]:
        print(f"- {result['test_id']} · {result['filename']} ligne {result['line_number']}")
    if bandit["errors"]:
        raise RuntimeError("Analyse Bandit incomplète")
    audit = json.loads((directory / "audit.json").read_text(encoding="utf8"))
    print("### pip-audit")
    for dep in audit["dependencies"]:
        if dep.get("skip_reason"):
            print(f"- {dep['name']} non analysé · {dep['skip_reason']}")
        for issue in dep.get("vulns", []):
            fixes = ", ".join(issue["fix_versions"]) or "aucun correctif indiqué"
            print(f"- {dep['name']} {dep['version']} · {issue['id']} · {fixes}")


if __name__ == "__main__":
    report(Path(sys.argv[1] if len(sys.argv) > 1 else "."))
