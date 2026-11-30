"""Traces da aplicação, exportados por OTLP/HTTP para o OpenTelemetry Collector (ADR 0005).

A política de captura de conteúdo é decidida por uma configuração só, o APP_ENV:

- production: nenhum conteúdo (pergunta, mensagens enviadas ao modelo, resposta) vai para o trace;
- development: as mensagens enviadas ao modelo (system e user), a pergunta e a resposta vão,
  para o suporte investigar.

Mesmo em development, CPF e salário são mascarados aqui antes de virar atributo, e o Collector
redige de novo antes de exportar: a aplicação decide o que capturar, o Collector é a última barreira.
"""

import json
import re

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from . import config

CAPTURE_CONTENT = config.APP_ENV == "development"

_CPF = re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}")
_SALARY = re.compile(r"(?i)(sal[aá]rio[^\n]{0,30}?)R\$\s*[0-9][0-9.]*,[0-9]{2}")


def setup() -> None:
    resource = Resource.create({"service.name": config.OTEL_SERVICE_NAME,
                                "deployment.environment.name": config.APP_ENV})
    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=f"{config.OTEL_EXPORTER_OTLP_ENDPOINT}/v1/traces")
    provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=1000))
    trace.set_tracer_provider(provider)


tracer = trace.get_tracer("assistant")


def mask(text: str) -> str:
    return _SALARY.sub(r"\1[SALÁRIO REDIGIDO]", _CPF.sub("[CPF REDIGIDO]", text))


def set_content(span, key: str, value) -> None:
    """Grava conteúdo no span só quando o ambiente permite, já mascarado."""
    if not CAPTURE_CONTENT:
        return
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    span.set_attribute(key, mask(text))
