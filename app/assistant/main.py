import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException

from . import cache, config, db, guard, hr, knowledge, llm, retrieval, telemetry
from .prompt import build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("assistant")

tracer = telemetry.tracer


@asynccontextmanager
async def lifespan(_: FastAPI):
    telemetry.setup()
    db.init()
    knowledge.seed()
    yield


app = FastAPI(title="Vereda RH - assistente", lifespan=lifespan)


def require_tenant(tenant_id: str | None) -> str:
    if not tenant_id:
        raise HTTPException(status_code=401, detail="tenant não identificado")
    return tenant_id


def require_hr(role: str | None) -> None:
    if role != "hr":
        raise HTTPException(status_code=403, detail="apenas o RH da empresa pode gerenciar documentos")


def parse_model_output(text: str) -> tuple[str, list[str]]:
    try:
        data = json.loads(text)
        return str(data["answer"]), [str(s) for s in data.get("sources", [])]
    except (ValueError, KeyError, TypeError):
        return text, []


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    question = body.question

    with tracer.start_as_current_span("ask") as root:
        root.set_attribute("app.tenant_id", tenant_id)
        telemetry.set_content(root, "app.question", question)

        # Pergunta sobre a situação do próprio colaborador: a resposta depende de dados pessoais
        # do hr-fake e não pode ser reaproveitada nem por outra pessoa nem depois (ADR 0001).
        personal = bool(x_employee_id) and hr.is_personal(question)
        root.set_attribute("app.personal_question", personal)

        if not personal:
            with tracer.start_as_current_span("cache.exact.lookup") as span:
                cached = cache.get_exact(tenant_id, question)
                span.set_attribute("app.cache.hit", cached is not None)
            if cached is not None:
                return finish(root, cached, "exact_cache")

        with tracer.start_as_current_span("embedding") as span:
            span.set_attribute("gen_ai.operation.name", "embeddings")
            span.set_attribute("gen_ai.request.model", config.EMBEDDING_MODEL)
            embedding = llm.embed([question])[0]

        if not personal:
            with tracer.start_as_current_span("cache.semantic.lookup") as span:
                semantic = cache.get_semantic(tenant_id, embedding)
                span.set_attribute("app.cache.hit", semantic is not None)
                if semantic is not None:
                    span.set_attribute("app.cache.similarity", semantic[1])
            if semantic is not None:
                return finish(root, semantic[0], "semantic_cache")

        employee = None
        if personal:
            with tracer.start_as_current_span("hr.get_employee"):
                employee = hr.get_employee(tenant_id, x_employee_id)

        with tracer.start_as_current_span("retrieval.search") as span:
            chunks = retrieval.search(tenant_id, embedding)
            span.set_attribute("app.retrieval.top_k", config.RETRIEVAL_TOP_K)
            span.set_attribute("app.retrieval.documents", sorted({c["doc_id"] for c in chunks}))

        messages = build_messages(tenant_id, question, chunks, employee)
        with tracer.start_as_current_span(f"chat {config.CHAT_MODEL}") as span:
            span.set_attribute("gen_ai.operation.name", "chat")
            span.set_attribute("gen_ai.provider.name", "openai")
            span.set_attribute("gen_ai.request.model", config.CHAT_MODEL)
            telemetry.set_content(span, "gen_ai.input.messages", messages)
            text, usage = llm.chat(messages)
            details = usage.get("prompt_tokens_details") or {}
            span.set_attribute("gen_ai.usage.input_tokens", usage.get("prompt_tokens", 0))
            span.set_attribute("gen_ai.usage.output_tokens", usage.get("completion_tokens", 0))
            span.set_attribute("gen_ai.usage.cache_read.input_tokens", details.get("cached_tokens", 0))
            telemetry.set_content(span, "gen_ai.output.messages", text)

        answer, cited = parse_model_output(text)
        titles = {c["doc_id"]: c["title"] for c in chunks}
        sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
                   if doc_id in titles]
        response = {"answer": answer, "sources": sources}

        # Última barreira contra conteúdo hostil que tenha chegado ao contexto (ADR 0004).
        with tracer.start_as_current_span("guard.output") as span:
            blocked = guard.unsafe_answer(answer)
            span.set_attribute("app.guard.blocked", blocked is not None)
            if blocked:
                span.set_attribute("app.guard.rule", blocked)
                log.warning("resposta bloqueada tenant=%s regra=%s fontes=%s", tenant_id, blocked, cited)
                return finish(root, {"answer": guard.SAFE_ANSWER, "sources": []}, "model")

        if not personal:
            with tracer.start_as_current_span("cache.write"):
                cache.put_exact(tenant_id, question, response)
                cache.put_semantic(tenant_id, question, embedding, response)

        return finish(root, response, "model")


def finish(root, response: dict, origin: str) -> dict:
    root.set_attribute("app.origin", origin)
    telemetry.set_content(root, "app.answer", response.get("answer", ""))
    return {"answer": response["answer"], "sources": response["sources"], "origin": origin}


@app.get("/admin/documents")
def list_documents(x_tenant_id: str | None = Header(default=None), x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    return knowledge.list_documents(tenant_id)


@app.post("/admin/documents")
def publish_document(body: DocumentRequest,
                     x_tenant_id: str | None = Header(default=None),
                     x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    with tracer.start_as_current_span("documents.publish") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.document_id", body.doc_id)
        violations = guard.inspect_document(body.title, body.content)
        if violations:
            span.set_attribute("app.guard.blocked", True)
            span.set_attribute("app.guard.rules", [v.rule for v in violations])
            log.warning("documento recusado tenant=%s doc=%s regras=%s", tenant_id, body.doc_id,
                        [v.rule for v in violations])
            raise HTTPException(status_code=422, detail={
                "motivo": "o documento viola a política de conteúdo da base de conhecimento",
                "violacoes": [v.as_dict() for v in violations],
            })
        knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
        summary = knowledge.reindex(tenant_id)
        span.set_attribute("app.cache.invalidated", cache.invalidate_tenant(tenant_id))
    return {"doc_id": body.doc_id, "reindex": summary}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    with tracer.start_as_current_span("documents.revoke") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.document_id", doc_id)
        if not knowledge.delete_document(tenant_id, doc_id):
            raise HTTPException(status_code=404, detail="documento não encontrado")
        summary = knowledge.reindex(tenant_id)
        span.set_attribute("app.cache.invalidated", cache.invalidate_tenant(tenant_id))
    return {"doc_id": doc_id, "reindex": summary}
