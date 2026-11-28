from datetime import date
from typing import Literal

from pydantic import BaseModel


DocumentType = Literal["voluntariado", "encerramento"]


class GenerateDocumentRequest(BaseModel):
    data_assinatura: date | None = None
    # Mantido apenas para compatibilidade com versões antigas do app.
    # O termo de adesão atual já fixa o encerramento em 31/12/2026 no modelo.
    data_termino_prevista: date | None = None
    # Data de início registrada no cadastro do membro; opcional quando já existir no banco.
    data_inicio_voluntariado: date | None = None
    # Data em que o membro efetivamente deixou de realizar as atividades.
    # Quando omitida, o gerador usa data_encerramento.
    data_fim_atividades: date | None = None
    # Data usada na Cláusula 2ª do termo de encerramento.
    data_encerramento: date | None = None


class GeneratedDocumentResponse(BaseModel):
    id: str
    member_id: str
    tipo: DocumentType
    status: str
    file_name: str
    created_at: str | None = None
    message: str


class EmailDraftResponse(BaseModel):
    to: str
    subject: str
    body: str
    file_name: str
    document_id: str
    prepared_at: str
