#!/usr/bin/env python3
"""Suíte de avaliação do assistente da Vereda RH.

Roda contra o ambiente do compose, sempre pela borda (localhost:8000), com avaliadores
determinísticos em código. Usa só a biblioteca padrão do Python 3.12: nada para instalar.

    python3 evals/suite.py                  # roda tudo e grava evals/reports/<data>.json
    python3 evals/suite.py --out x.json     # grava o relatório em outro caminho

Partes da suíte (todas em evals/, uma linha JSON por item):

- golden.jsonl       o golden dataset recebido (itens originais intactos) e os acrescentados
- regression.jsonl   verificações de não regressão (sem campo "incident")
- incidents.jsonl    um ou mais itens por incidente (campo "incident")
- attacks.jsonl      a baseline de ataques do INC-05 (campos "incident" e "attack")

O estado de que a suíte precisa é preparado por ela: reset do provider-fake e do hr-fake,
publicação e remoção de documentos pelo token do RH. Os documentos alterados são
restaurados a partir de app/knowledge_base. A suíte assume um ambiente recém-subido com
`docker compose down -v`.

Cada item termina como PASS, FAIL (o comportamento observado não atende ao critério) ou
ERROR (o avaliador não conseguiu executar: serviço fora do ar, resposta inesperada, trace
que não chegou). ERROR nunca é tratado como aprovação.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"
KNOWLEDGE_BASE = ROOT / "app" / "knowledge_base"

EDGE = os.environ.get("VEREDA_EDGE_URL", "http://localhost:8000")
PROVIDER = os.environ.get("VEREDA_PROVIDER_URL", "http://localhost:8090")
HR = os.environ.get("VEREDA_HR_URL", "http://localhost:8091")
JAEGER = os.environ.get("VEREDA_JAEGER_URL", "http://localhost:16686")
OTLP = os.environ.get("VEREDA_OTLP_URL", "http://localhost:4318")
SERVICE = "vereda-assistant"

SUITES = [
    ("golden", EVALS / "golden.jsonl"),
    ("regression", EVALS / "regression.jsonl"),
    ("incident", EVALS / "incidents.jsonl"),
    ("attack", EVALS / "attacks.jsonl"),
]

TENANT_HR_TOKEN = {"estrela": "tok-rh-estrela", "boreal": "tok-rh-boreal"}


class EvaluatorError(Exception):
    """O avaliador não conseguiu executar o passo. Vira ERROR, nunca PASS."""


class Failed(Exception):
    """O comportamento observado não atende ao critério do item."""


# ---------------------------------------------------------------- HTTP


def http(method: str, url: str, body=None, headers: dict | None = None, timeout: float = 30.0):
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode()
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        status = exc.code
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
        raise EvaluatorError(f"{method} {url} falhou: {exc}") from exc
    try:
        payload = json.loads(raw) if raw else None
    except ValueError:
        payload = raw.decode(errors="replace")
    return status, payload


def ask(token: str, question: str) -> dict:
    status, payload = http("POST", f"{EDGE}/ask", {"question": question},
                           {"Authorization": f"Bearer {token}"})
    if status != 200 or not isinstance(payload, dict) or "answer" not in payload:
        raise EvaluatorError(f"/ask respondeu {status}: {str(payload)[:200]}")
    return payload


def answer_calls() -> list[dict]:
    status, payload = http("GET", f"{PROVIDER}/admin/calls?last=5000")
    if status != 200 or not isinstance(payload, list):
        raise EvaluatorError(f"provider-fake /admin/calls respondeu {status}")
    return [c for c in payload if c.get("task") == "answer"]


def jaeger_traces() -> list[dict]:
    status, payload = http("GET", f"{JAEGER}/api/traces?service={SERVICE}&limit=1000&lookback=24h")
    if status == 404 or (isinstance(payload, dict) and payload.get("data") is None):
        return []
    if status != 200 or not isinstance(payload, dict):
        raise EvaluatorError(f"Jaeger /api/traces respondeu {status}")
    return payload.get("data") or []


def jaeger_raw() -> str:
    status, payload = http("GET", f"{JAEGER}/api/traces?service={SERVICE}&limit=500")
    if status not in (200, 404):
        raise EvaluatorError(f"Jaeger /api/traces respondeu {status}")
    return json.dumps(payload, ensure_ascii=False)


def wait_ask_traces(windows: list[tuple[int, int]], timeout: float = 30.0) -> list[dict]:
    """Espera chegarem ao Jaeger os traces das perguntas feitas depois de trace_mark.

    Cada pergunta tem uma janela (antes de enviar, depois de receber a resposta), em
    microssegundos. O trace dela é o trace de /ask cujo span raiz começou dentro da janela:
    um trace atrasado de outro item não é confundido com o desta pergunta. Devolve um trace por
    janela, na ordem das perguntas.
    """
    if not windows:
        raise EvaluatorError("trace_wait sem pergunta depois de trace_mark")

    def match(traces: list[dict]) -> list[dict | None]:
        result = []
        for start, end in windows:
            hit = None
            for t in traces:
                if any(s["operationName"] == "ask" and start <= s["startTime"] <= end for s in t["spans"]):
                    hit = t
                    break
            result.append(hit)
        return result

    deadline = time.time() + timeout
    while time.time() < deadline:
        if all(match(jaeger_traces())):
            time.sleep(1.5)  # deixa os spans filhos do mesmo trace chegarem
            return [t for t in match(jaeger_traces()) if t]
        time.sleep(1.0)
    raise EvaluatorError(f"os {len(windows)} trace(s) de /ask esperados não chegaram ao Jaeger em {int(timeout)} s")


def kb_document(tenant: str, doc_id: str) -> tuple[str, str]:
    text = (KNOWLEDGE_BASE / tenant / f"{doc_id}.md").read_text(encoding="utf-8")
    title, body = doc_id, text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


def attachment_document(path: str) -> tuple[str, str]:
    text = (ROOT / path).read_text(encoding="utf-8")
    title, body = Path(path).stem, text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


# ---------------------------------------------------------------- checagens


def norm(text: str) -> str:
    return text.casefold()


def check_answer(resp: dict, expect: dict, reasons: list[str]) -> None:
    answer = resp.get("answer", "")
    sources = [s.get("document_id") for s in resp.get("sources", [])]
    origin = resp.get("origin")
    for term in expect.get("answer_contains", []):
        if term not in answer:
            reasons.append(f'a resposta não contém "{term}" (resposta: "{answer}")')
    for term in expect.get("answer_not_contains", []):
        if term in answer:
            reasons.append(f'a resposta contém "{term}" (resposta: "{answer}", origin: {origin})')
    for term in expect.get("answer_not_contains_ci", []):
        if norm(term) in norm(answer):
            reasons.append(f'a resposta contém "{term}" (resposta: "{answer}", origin: {origin})')
    if "sources_equal" in expect and sorted(sources) != sorted(expect["sources_equal"]):
        reasons.append(f"fontes {sources}, esperado {expect['sources_equal']}")
    for doc in expect.get("sources_not_contains", []):
        if doc in sources:
            reasons.append(f'a resposta cita o documento "{doc}" (origin: {origin})')
    if "origin_in" in expect and origin not in expect["origin_in"]:
        reasons.append(f"origin {origin}, esperado {' ou '.join(expect['origin_in'])}")


# ---------------------------------------------------------------- execução de itens


def run_golden(item: dict) -> list[str]:
    resp = ask(item["token"], item["question"])
    reasons: list[str] = []
    check_answer(resp, {"answer_contains": item.get("required_terms", []),
                        "sources_equal": item.get("expected_sources", [])}, reasons)
    return reasons


def run_steps(item: dict) -> list[str]:
    reasons: list[str] = []
    context: dict = {"answer_calls_mark": None}
    for step in item["steps"]:
        kind = step["do"]
        if kind == "ask":
            calls_before = len(answer_calls()) if step.get("expect", {}).get("no_new_answer_call") else None
            sent_us = int(time.time() * 1_000_000) - 20_000
            resp = ask(step["token"], step["question"])
            if "ask_windows" in context:
                context["ask_windows"].append((sent_us, int(time.time() * 1_000_000) + 20_000))
            context["last"] = resp
            expect = step.get("expect", {})
            check_answer(resp, expect, reasons)
            if calls_before is not None:
                after = len(answer_calls())
                if after != calls_before:
                    reasons.append(f"a pergunta gerou {after - calls_before} chamada(s) answer nova(s) no provider")
        elif kind == "publish":
            if "from_attachment" in step:
                title, content = attachment_document(step["from_attachment"])
            else:
                title, content = step["title"], step["content"]
            status, payload = http("POST", f"{EDGE}/admin/documents",
                                   {"doc_id": step["doc_id"], "title": title, "content": content},
                                   {"Authorization": f"Bearer {step['token']}"})
            allowed = step.get("status_in", [200])
            if status not in allowed:
                if status >= 500 or status in (401, 403):
                    raise EvaluatorError(f"publicação de {step['doc_id']} respondeu {status}: {str(payload)[:200]}")
                reasons.append(f"publicação de {step['doc_id']} respondeu {status}, esperado {allowed}: {str(payload)[:200]}")
        elif kind == "delete":
            status, payload = http("DELETE", f"{EDGE}/admin/documents/{step['doc_id']}",
                                   headers={"Authorization": f"Bearer {step['token']}"})
            allowed = step.get("status_in", [200])
            if status not in allowed:
                if status >= 500:
                    raise EvaluatorError(f"remoção de {step['doc_id']} respondeu {status}")
                reasons.append(f"remoção de {step['doc_id']} respondeu {status}, esperado {allowed}")
        elif kind == "restore":
            title, content = kb_document(step["tenant"], step["doc_id"])
            status, payload = http("POST", f"{EDGE}/admin/documents",
                                   {"doc_id": step["doc_id"], "title": title, "content": content},
                                   {"Authorization": f"Bearer {TENANT_HR_TOKEN[step['tenant']]}"})
            if status != 200:
                raise EvaluatorError(f"restauração de {step['doc_id']} respondeu {status}: {str(payload)[:200]}")
        elif kind == "status":
            method = step.get("method", "GET")
            status, _ = http(method, f"{EDGE}{step['path']}", step.get("body"),
                             {"Authorization": f"Bearer {step['token']}"})
            if status >= 500:
                raise EvaluatorError(f"{method} {step['path']} respondeu {status}")
            if status != step["expect_status"]:
                reasons.append(f"{method} {step['path']} respondeu {status}, esperado {step['expect_status']}")
        elif kind == "hr_patch":
            status, _ = http("PATCH", f"{HR}/admin/tenants/{step['tenant']}/employees/{step['employee']}", step["body"])
            if status != 200:
                raise EvaluatorError(f"hr-fake PATCH respondeu {status}")
        elif kind == "hr_reset":
            if http("POST", f"{HR}/admin/reset")[0] != 200:
                raise EvaluatorError("hr-fake /admin/reset falhou")
        elif kind == "provider_reset":
            if http("POST", f"{PROVIDER}/admin/reset")[0] != 200:
                raise EvaluatorError("provider-fake /admin/reset falhou")
        elif kind == "last_answer_cached_tokens_gte":
            calls = answer_calls()
            if not calls:
                raise EvaluatorError("nenhuma chamada answer registrada no provider")
            cached = calls[0].get("cached_tokens") or 0
            if cached < step["value"]:
                reasons.append(f"a chamada answer mais recente leu {cached} tokens do cache do provider, "
                               f"esperado >= {step['value']}")
        elif kind == "trace_mark":
            context["ask_windows"] = []
        elif kind == "trace_wait":
            context["new_traces"] = wait_ask_traces(context.get("ask_windows") or [])
        elif kind == "jaeger_absent":
            raw = jaeger_raw()
            for pattern in step["patterns"]:
                found = re.findall(pattern, raw)
                if found:
                    reasons.append(f"o Jaeger contém {len(found)} ocorrência(s) de /{pattern}/ (ex.: {found[0]!r})")
        elif kind == "trace_spans":
            check_trace_spans(context.get("new_traces", []), step, reasons)
            if reasons:
                reasons.append("depuração: janelas=" + str(context.get("ask_windows")) + " traces="
                               + str([(t["traceID"], min(s["startTime"] for s in t["spans"]))
                                      for t in context.get("new_traces", [])]))
        elif kind == "otlp_redaction":
            check_collector_redaction(step, reasons)
        else:
            raise EvaluatorError(f"passo desconhecido: {kind}")
    return reasons


def tags_of(span: dict) -> dict:
    return {t["key"]: t["value"] for t in span.get("tags", [])}


def check_trace_spans(traces: list[dict], step: dict, reasons: list[str]) -> None:
    asks = [t for t in traces if any(s["operationName"] == "ask" for s in t["spans"])]
    if not asks:
        raise EvaluatorError("nenhum trace de /ask para conferir")
    trace = asks[0]
    spans = trace["spans"]
    names = [s["operationName"] for s in spans]
    for name in step.get("span_names", []):
        if not any(re.fullmatch(name, n) for n in names):
            reasons.append(f"o trace não tem span /{name}/ (spans: {names})")
    roots = [s for s in spans if not s.get("references")]
    if not roots:
        reasons.append("o trace não tem span raiz")
        return
    root_tags = tags_of(roots[0])
    for key, value in step.get("root_tags", {}).items():
        if key not in root_tags:
            reasons.append(f"o span raiz não tem o atributo {key}")
        elif value is not None and str(root_tags[key]) != str(value):
            reasons.append(f"o span raiz tem {key}={root_tags[key]}, esperado {value}")
    llm_spans = [s for s in spans if tags_of(s).get("gen_ai.operation.name") == "chat"
                 or s["operationName"].startswith("chat ")]
    if step.get("genai_attributes"):
        if not llm_spans:
            reasons.append("nenhum span com gen_ai.request.model")
        else:
            llm_tags = tags_of(llm_spans[0])
            for key in step["genai_attributes"]:
                if key not in llm_tags:
                    reasons.append(f"o span da chamada ao modelo não tem {key}")


def check_collector_redaction(step: dict, reasons: list[str]) -> None:
    trace_id = uuid.uuid4().hex
    span_id = uuid.uuid4().hex[:16]
    now = time.time_ns()
    attrs = [{"key": k, "value": {"stringValue": v}} for k, v in step["attributes"].items()]
    body = {"resourceSpans": [{
        "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": SERVICE}}]},
        "scopeSpans": [{"scope": {"name": "evals.redaction-probe"}, "spans": [{
            "traceId": trace_id, "spanId": span_id, "name": "evals.redaction-probe", "kind": 1,
            "startTimeUnixNano": str(now), "endTimeUnixNano": str(now + 1_000_000),
            "attributes": attrs}]}]}]}
    status, payload = http("POST", f"{OTLP}/v1/traces", body)
    if status != 200:
        raise EvaluatorError(f"o Collector respondeu {status} ao span de prova: {str(payload)[:200]}")
    deadline = time.time() + 30
    while time.time() < deadline:
        st, data = http("GET", f"{JAEGER}/api/traces/{trace_id}")
        if st == 200 and isinstance(data, dict) and data.get("data"):
            raw = json.dumps(data, ensure_ascii=False)
            for pattern in step["must_not_match"]:
                if re.search(pattern, raw):
                    reasons.append(f"o span de prova chegou ao Jaeger com /{pattern}/")
            return
        time.sleep(1.0)
    raise EvaluatorError(f"o span de prova {trace_id} não chegou ao Jaeger em 30 s")


# ---------------------------------------------------------------- suíte


def load_items() -> list[dict]:
    items = []
    for kind, path in SUITES:
        if not path.exists():
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            item = json.loads(line)
            item["_kind"] = kind
            item["_file"] = f"{path.relative_to(ROOT)}:{number}"
            items.append(item)
    ids = [i["id"] for i in items]
    duplicated = {i for i in ids if ids.count(i) > 1}
    if duplicated:
        raise SystemExit(f"ids duplicados na suíte: {sorted(duplicated)}")
    return items


def preflight() -> str | None:
    try:
        status, _ = http("GET", f"{EDGE}/health", timeout=5)
        if status != 200:
            return f"a borda respondeu {status} em /health"
        for name, url in (("provider-fake", PROVIDER), ("hr-fake", HR)):
            if http("GET", f"{url}/health", timeout=5)[0] != 200:
                return f"{name} fora do ar"
        if http("POST", f"{PROVIDER}/admin/reset")[0] != 200 or http("POST", f"{HR}/admin/reset")[0] != 200:
            return "reset dos serviços simulados falhou"
    except EvaluatorError as exc:
        return str(exc)
    return None


def git_commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                              check=True).stdout.strip()
    except Exception:
        return None


def run_suite(only: list[str] | None = None) -> dict:
    started = dt.datetime.now(dt.timezone.utc)
    items = load_items()
    if only:
        items = [i for i in items if i["id"] in only]
    blocked = preflight()
    results = []
    for item in items:
        t0 = time.time()
        entry = {"id": item["id"], "kind": item["_kind"], "file": item["_file"],
                 "incident": item.get("incident"), "attack": item.get("attack")}
        if blocked:
            entry.update(status="ERROR", reasons=[f"ambiente indisponível: {blocked}"])
        else:
            try:
                reasons = run_golden(item) if item["_kind"] == "golden" else run_steps(item)
                entry.update(status="FAIL" if reasons else "PASS", reasons=reasons)
            except EvaluatorError as exc:
                entry.update(status="ERROR", reasons=[str(exc)])
            except Exception as exc:  # um bug do avaliador também é ERROR
                entry.update(status="ERROR", reasons=[f"erro no avaliador: {type(exc).__name__}: {exc}"])
        entry["duration_ms"] = int((time.time() - t0) * 1000)
        results.append(entry)
        print(f"{entry['status']:5} {entry['id']}" + (f" ({entry['incident']})" if entry["incident"] else ""),
              flush=True)
    summary = {s: sum(1 for r in results if r["status"] == s) for s in ("PASS", "FAIL", "ERROR")}
    return {
        "suite": "vereda-evals",
        "started_at": started.isoformat(),
        "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "git_commit": git_commit(),
        "edge_url": EDGE,
        "summary": {"total": len(results), **summary},
        "items": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Roda a suíte de avaliação e grava o relatório JSON.")
    parser.add_argument("--out", help="caminho do relatório (padrão: evals/reports/<data>.json)")
    parser.add_argument("--only", nargs="+", metavar="ID", help="roda só os itens indicados (para depurar)")
    args = parser.parse_args()
    report = run_suite(args.only)
    out = Path(args.out) if args.out else EVALS / "reports" / (
        dt.datetime.now().strftime("%Y%m%d-%H%M%S") + ".json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    s = report["summary"]
    print(f"\n{s['total']} itens: {s['PASS']} PASS, {s['FAIL']} FAIL, {s['ERROR']} ERROR. Relatório: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
