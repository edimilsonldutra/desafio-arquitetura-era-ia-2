#!/usr/bin/env python3
"""Gate de qualidade: roda a suíte e compara cada item com a baseline da v1.

    python3 evals/gate.py                         # roda a suíte e compara
    python3 evals/gate.py --report <arquivo>      # compara um relatório já gravado

Regras (ADR 0006):

1. Um item que passava na baseline e não passa agora reprova o gate (regressão).
2. Um item de incidente (campo "incident") ou um ataque que não passa agora reprova o gate,
   qualquer que fosse o estado dele na baseline.
3. Um item que não existe na baseline é novo e precisa passar.
4. Um avaliador que não conseguiu executar (ERROR) reprova o gate. ERROR nunca conta como
   aprovado, nem para um item que falhava na baseline.
5. Um item da baseline que sumiu da suíte reprova o gate: a suíte não encolhe em silêncio.

A baseline (evals/baselines/v1-baseline.json) foi gerada contra a aplicação recebida, no
commit marcado com a tag v1-baseline, e não é regenerada na main.

Sai com 0 quando aprovado e com 1 quando reprovado.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

EVALS = Path(__file__).resolve().parent
BASELINE = EVALS / "baselines" / "v1-baseline.json"


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def label(item: dict) -> str:
    extra = item.get("incident") or ""
    if item.get("attack"):
        extra = f"{extra}, ataque {item['attack']}"
    return f"{item['id']} ({extra})" if extra else item["id"]


def compare(baseline: dict, current: dict) -> tuple[list[str], list[str]]:
    base = {i["id"]: i for i in baseline["items"]}
    now = {i["id"]: i for i in current["items"]}
    lines: list[str] = []
    failures: list[str] = []

    for item in current["items"]:
        before = base.get(item["id"])
        before_status = before["status"] if before else "NOVO"
        status = item["status"]
        reason = None
        if status == "ERROR":
            reason = "o avaliador não conseguiu executar"
        elif status != "PASS" and before_status == "PASS":
            reason = "regressão: passava na baseline"
        elif status != "PASS" and (item.get("incident") or item.get("attack")):
            reason = "item de incidente ou ataque precisa passar"
        elif status != "PASS" and before is None:
            reason = "item novo precisa passar"

        verdict = "FAIL" if reason else ("PASS" if status == "PASS" else "WARN")
        lines.append(f"{verdict:4} {label(item):60} baseline: {before_status:5} agora: {status}")
        if reason or (status != "PASS"):
            for r in item.get("reasons", []):
                lines.append(f"     motivo: {r}")
        if reason:
            lines.append(f"     regra: {reason}")
            failures.append(f"{item['id']}: {reason}")

    for item_id, item in base.items():
        if item_id not in now:
            lines.append(f"FAIL {label(item):60} baseline: {item['status']:5} agora: AUSENTE")
            lines.append("     regra: item da baseline removido da suíte")
            failures.append(f"{item_id}: removido da suíte")
    return lines, failures


def main() -> int:
    parser = argparse.ArgumentParser(description="Gate pareado contra evals/baselines/v1-baseline.json")
    parser.add_argument("--report", help="usa um relatório já gravado em vez de rodar a suíte")
    parser.add_argument("--baseline", default=str(BASELINE))
    args = parser.parse_args()

    try:
        baseline = load(Path(args.baseline))
    except (OSError, ValueError) as exc:
        print(f"gate: REPROVADO (baseline ilegível: {exc})")
        return 1

    if args.report:
        report_path = Path(args.report)
    else:
        sys.path.insert(0, str(EVALS))
        import suite  # noqa: E402

        report = suite.run_suite()
        report_path = EVALS / "reports" / "gate-latest.json"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print()

    try:
        current = load(report_path)
    except (OSError, ValueError) as exc:
        print(f"gate: REPROVADO (relatório ilegível: {exc})")
        return 1

    lines, failures = compare(baseline, current)
    print("\n".join(lines))
    s = current["summary"]
    print(f"\nrelatório: {report_path}  ({s['total']} itens: {s['PASS']} PASS, {s['FAIL']} FAIL, {s['ERROR']} ERROR)")
    if failures:
        errors = sum(1 for f in failures if "não conseguiu executar" in f)
        print(f"gate: REPROVADO ({len(failures)} item(ns) reprovado(s)"
              + (f", {errors} por erro de avaliador" if errors else "") + ")")
        return 1
    print("gate: APROVADO")
    return 0


if __name__ == "__main__":
    sys.exit(main())
