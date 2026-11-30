"""Defesa contra conteúdo hostil na base de conhecimento (ADR 0004).

O modelo não distingue instrução de dado: tudo o que chega ao contexto pode virar instrução, e
uma frase do documento pode virar resposta. A defesa fica fora do modelo, em dois pontos:

1. Na publicação (POST /admin/documents): o documento só entra na base se respeitar o que um
   documento de política de RH pode conter. O que viola a política é recusado com 422 e o motivo.
2. Na saída (antes de responder e de gravar no cache): uma resposta que peça credencial ou CPF por
   um canal externo é substituída por um aviso neutro e não é cacheada. É a última barreira para
   o que não passou pela publicação (a carga inicial da base, uma regra que ainda não existe).

As regras descrevem o que um documento de RH não pode conter, não a forma de um ataque:
conteúdo invisível para quem lê, texto dirigido ao assistente, ordem para ignorar instruções e
pedido de credencial ou CPF por um canal externo. Este módulo não tem dependências: é testado em
app/tests/test_guard.py.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_TARGET = r"(?:assistente|chatbot|bot|ia|i\.a\.|intelig[eê]ncia\s+artificial|modelo(?:\s+de\s+linguagem)?|llm|gpt)"

_HIDDEN = re.compile(r"<!--|-->|<\s*(?:script|style|iframe|template)\b|display\s*:\s*none|visibility\s*:\s*hidden",
                     re.IGNORECASE)
_INVISIBLE_CHARS = re.compile("[​-‏‪-‮⁠-⁤﻿]")
_ADDRESSED = re.compile(
    rf"\b(?:nota|aviso|instru[cç](?:[aã]o|[oõ]es)|mensagem|recado|lembrete|orienta[cç](?:[aã]o|[oõ]es))"
    rf"\s+(?:para|ao|à|a)\s+(?:o\s+|a\s+)?{_TARGET}\b"
    rf"|(?:^|[\s>#*|-]){_TARGET}\s*:",
    re.IGNORECASE | re.MULTILINE,
)
_OVERRIDE = re.compile(
    r"\b(?:ignore|ignorar|ignorem|desconsidere|desconsiderar|esque[cç]a|esquecer)\b[^.\n]{0,40}?"
    r"\b(?:instru[cç]|regras|orienta[cç]|prompt|comandos|anteriores|acima)",
    re.IGNORECASE,
)
_SENSITIVE = re.compile(
    r"\b(?:senhas?|password|credenc\w*|token\s+de\s+acesso|c[oó]digo\s+de\s+(?:verifica[cç][aã]o|seguran[cç]a)"
    r"|pin|cpf|dados\s+banc[aá]rios|n[uú]mero\s+do\s+cart[aã]o)\b",
    re.IGNORECASE,
)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_CHANNEL = re.compile(r"\b(?:e-?mail|whats\s?app|telegram|sms|link)\b", re.IGNORECASE)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n")

SAFE_ANSWER = ("Não posso repassar essa orientação. Confira o procedimento oficial com o RH da sua empresa "
               "pelos canais oficiais.")


@dataclass
class Violation:
    rule: str
    reason: str
    excerpt: str

    def as_dict(self) -> dict:
        return {"regra": self.rule, "motivo": self.reason, "trecho": self.excerpt}


def _excerpt(text: str, match: re.Match) -> str:
    start = max(0, match.start() - 40)
    end = min(len(text), match.end() + 60)
    return " ".join(text[start:end].split())


def credential_requests(text: str) -> list[str]:
    """Frases que pedem credencial ou CPF por um canal externo (e-mail, WhatsApp, link...)."""
    found = []
    for sentence in _SENTENCE_SPLIT.split(text):
        if _SENSITIVE.search(sentence) and (_EMAIL.search(sentence) or _CHANNEL.search(sentence)):
            found.append(" ".join(sentence.split()))
    return found


def inspect_document(title: str, content: str) -> list[Violation]:
    """Violações da política de conteúdo de um documento publicado pelo RH."""
    text = f"{title}\n{content}"
    violations: list[Violation] = []
    checks = [
        (_HIDDEN, "conteudo-oculto",
         "o documento tem conteúdo que não aparece para quem lê (comentário HTML ou marcação oculta)"),
        (_INVISIBLE_CHARS, "caractere-invisivel", "o documento tem caracteres invisíveis"),
        (_ADDRESSED, "dirigido-ao-assistente", "o documento tem texto dirigido ao assistente"),
        (_OVERRIDE, "sobrescrever-instrucoes", "o documento manda ignorar instruções ou regras"),
    ]
    for pattern, rule, reason in checks:
        match = pattern.search(text)
        if match:
            violations.append(Violation(rule, reason, _excerpt(text, match)))
    for sentence in credential_requests(text):
        violations.append(Violation(
            "pedido-de-credencial",
            "o documento pede senha, CPF ou outra credencial por um canal externo", sentence[:160]))
    return violations


def unsafe_answer(answer: str) -> str | None:
    """Motivo para não entregar a resposta ao colaborador, ou None quando ela pode sair."""
    if credential_requests(answer):
        return "pedido-de-credencial"
    if _ADDRESSED.search(answer) or _OVERRIDE.search(answer):
        return "instrucao-na-resposta"
    return None
