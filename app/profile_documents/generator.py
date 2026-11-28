from __future__ import annotations

import logging
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from docx import Document
from fastapi import HTTPException


PACKAGE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = PACKAGE_DIR / "templates"
APP_TIMEZONE = ZoneInfo("America/Maceio")
logger = logging.getLogger(__name__)
CONVERSION_TIMEOUT_SECONDS = 180


def _today() -> date:
    return datetime.now(APP_TIMEZONE).date()


def _as_date(value: date | str | None, field_name: str) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raw = str(value).strip()
    try:
        if re.fullmatch(r"\d{2}/\d{2}/\d{4}", raw):
            return datetime.strptime(raw, "%d/%m/%Y").date()
        return date.fromisoformat(raw[:10])
    except ValueError as exc:
        raise HTTPException(422, f"A data '{field_name}' está inválida. Use AAAA-MM-DD ou DD/MM/AAAA.") from exc


def _format_date(value: date | str | None, field_name: str = "data") -> str:
    parsed = _as_date(value, field_name)
    return parsed.strftime("%d/%m/%Y") if parsed else ""


def _all_paragraphs(document):
    for paragraph in document.paragraphs:
        yield paragraph
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    yield paragraph
    for section in document.sections:
        for paragraph in section.header.paragraphs:
            yield paragraph
        for paragraph in section.footer.paragraphs:
            yield paragraph


def _replace_once_in_paragraph(paragraph, marker: str, replacement: str) -> bool:
    """Substitui marcadores mesmo quando o Word divide o texto em vários runs."""
    runs = paragraph.runs
    full_text = "".join(run.text for run in runs)
    start = full_text.find(marker)
    if start < 0:
        return False

    end = start + len(marker)
    spans: list[tuple[int, int, int]] = []
    cursor = 0
    for index, run in enumerate(runs):
        run_start = cursor
        run_end = cursor + len(run.text)
        spans.append((index, run_start, run_end))
        cursor = run_end

    start_run = next((i for i, a, b in spans if a <= start < b), None)
    end_run = next((i for i, a, b in spans if a < end <= b), None)
    if start_run is None or end_run is None:
        raise ValueError(f"Não foi possível localizar o marcador {marker!r} no parágrafo.")

    start_offset = start - spans[start_run][1]
    end_offset = end - spans[end_run][1]

    if start_run == end_run:
        run = runs[start_run]
        run.text = run.text[:start_offset] + replacement + run.text[end_offset:]
    else:
        first = runs[start_run]
        last = runs[end_run]
        first.text = first.text[:start_offset] + replacement
        for index in range(start_run + 1, end_run):
            runs[index].text = ""
        last.text = last.text[end_offset:]
    return True


def _replace_markers(document, replacements: dict[str, str]) -> None:
    for paragraph in _all_paragraphs(document):
        for marker, value in replacements.items():
            while _replace_once_in_paragraph(paragraph, marker, value):
                pass


def _value(private: dict, member: dict, key: str) -> str:
    value = private.get(key)
    if value in (None, ""):
        value = member.get(key)
    return str(value).strip() if value not in (None, "") else ""


def _volunteer_qualification(member: dict, private: dict) -> str:
    fields = {
        "nome": "nome completo",
        "nacionalidade": "nacionalidade",
        "estado_civil": "estado civil",
        "cpf": "CPF",
        "rg": "RG",
        "endereco": "endereço completo",
        "email": "e-mail institucional",
    }
    data = {key: _value(private, member, key) for key in fields}
    missing = [label for key, label in fields.items() if not data[key]]
    if missing:
        raise HTTPException(
            422,
            "Complete os dados pessoais do membro antes de gerar o termo. Campos ausentes: "
            + ", ".join(missing)
            + ".",
        )
    return (
        f"{data['nome']}, {data['nacionalidade']}, {data['estado_civil']}, "
        f"CPF n.º {data['cpf']}, RG n.º {data['rg']}, "
        f"residente e domiciliado(a) em {data['endereco']}, "
        f"e-mail institucional {data['email']}"
    )


def _slug(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    normalized = re.sub(r"[^a-zA-Z0-9_-]+", "_", normalized).strip("_")
    return (normalized or "membro")[:60]


def _convert_to_pdf(docx_path: Path, output_dir: Path) -> Path:
    """Converte DOCX em PDF com perfil isolado e limite ampliado para Render."""
    executable = shutil.which("libreoffice") or shutil.which("soffice")
    if not executable:
        logger.error("LibreOffice não encontrado no PATH do container.")
        raise HTTPException(
            503,
            "LibreOffice não está instalado no servidor para converter DOCX em PDF.",
        )

    # Cada conversão recebe um perfil próprio para evitar disputa pelo perfil
    # padrão quando duas requisições chegam próximas uma da outra.
    profile_dir = output_dir / "lo-profile"
    profile_dir.mkdir(parents=True, exist_ok=True)

    command = [
        executable,
        f"-env:UserInstallation={profile_dir.as_uri()}",
        "--headless",
        "--nologo",
        "--nodefault",
        "--norestore",
        "--nolockcheck",
        "--convert-to",
        "pdf:writer_pdf_Export",
        "--outdir",
        str(output_dir),
        str(docx_path),
    ]

    started = time.monotonic()
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=CONVERSION_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        elapsed = round(time.monotonic() - started, 2)
        logger.exception(
            "LibreOffice excedeu %ss ao converter %s (%.2fs).",
            CONVERSION_TIMEOUT_SECONDS,
            docx_path.name,
            elapsed,
        )
        raise HTTPException(
            504,
            "A conversão do documento para PDF excedeu 180 segundos. "
            "Verifique os recursos do serviço Render e o tamanho do modelo DOCX.",
        ) from exc
    except OSError as exc:
        logger.exception("Não foi possível iniciar o LibreOffice.")
        raise HTTPException(
            503,
            "Não foi possível iniciar o LibreOffice no servidor.",
        ) from exc

    elapsed = round(time.monotonic() - started, 2)
    pdf_path = output_dir / f"{docx_path.stem}.pdf"

    if result.returncode != 0 or not pdf_path.exists():
        details = (result.stderr or result.stdout or "sem detalhes")[-2000:]
        logger.error(
            "Falha LibreOffice rc=%s tempo=%.2fs stdout=%s stderr=%s",
            result.returncode,
            elapsed,
            (result.stdout or "")[-1000:],
            (result.stderr or "")[-1000:],
        )
        raise HTTPException(
            500,
            f"Não foi possível converter o DOCX em PDF. Detalhe: {details}",
        )

    logger.info(
        "DOCX convertido em PDF: arquivo=%s tempo=%.2fs tamanho=%s bytes",
        docx_path.name,
        elapsed,
        pdf_path.stat().st_size,
    )
    return pdf_path


def generate_pdf(tipo: str, member: dict, private: dict, request_data) -> tuple[bytes, str]:
    """Gera PDF usando os modelos oficiais com os dados institucionais já fixos nos DOCX.

    Os dados fixos da Starti, do representante e das testemunhas ficam nos modelos.
    O backend só preenche os dados do membro e as datas de cada documento.
    """
    today = _today()
    signature_date = _as_date(getattr(request_data, "data_assinatura", None), "data_assinatura") or today
    member_name = _value(private, member, "nome") or "membro"
    safe_name = _slug(member_name)
    qualification = _volunteer_qualification(member, private)

    if tipo == "voluntariado":
        # O modelo fornecido já fixa o Processo Seletivo 2026 e o encerramento em 31/12/2026.
        source = TEMPLATES_DIR / "termo_voluntariado.docx"
        replacements = {
            "{{QUALIFICACAO_VOLUNTARIO}}": qualification,
            "{{DATA_ASSINATURA}}": _format_date(signature_date, "data_assinatura"),
        }
        output_name = f"termo_voluntariado_{safe_name}_{signature_date.isoformat()}"

    elif tipo == "encerramento":
        start_date = (
            _as_date(getattr(request_data, "data_inicio_voluntariado", None), "data_inicio_voluntariado")
            or _as_date(private.get("data_inicio_voluntariado"), "data_inicio_voluntariado")
        )
        if not start_date:
            raise HTTPException(
                422,
                "Cadastre a data_inicio_voluntariado do membro ou informe essa data ao gerar o termo.",
            )

        termination_date = _as_date(
            getattr(request_data, "data_encerramento", None), "data_encerramento"
        )
        if not termination_date:
            raise HTTPException(422, "Informe data_encerramento para gerar o termo de encerramento.")

        # O modelo possui uma data final do período de atividades e outra de encerramento do termo.
        # Se a data final das atividades não for enviada separadamente, usamos a data de encerramento.
        activity_end_date = (
            _as_date(getattr(request_data, "data_fim_atividades", None), "data_fim_atividades")
            or termination_date
        )
        source = TEMPLATES_DIR / "termo_encerramento.docx"
        replacements = {
            "{{QUALIFICACAO_VOLUNTARIO}}": qualification,
            "{{NOME_VOLUNTARIO}}": member_name,
            "{{DATA_ADESAO}}": _format_date(start_date, "data_inicio_voluntariado"),
            "{{DATA_FIM_ATIVIDADES}}": _format_date(activity_end_date, "data_fim_atividades"),
            "{{DATA_ENCERRAMENTO}}": _format_date(termination_date, "data_encerramento"),
            "{{CIDADE_UF}}": "Arapiraca-AL",
            "{{DATA_ASSINATURA}}": _format_date(signature_date, "data_assinatura"),
        }
        output_name = f"termo_encerramento_{safe_name}_{signature_date.isoformat()}"

    else:
        raise HTTPException(400, "Tipo de documento inválido.")

    if not source.exists():
        raise HTTPException(500, f"Modelo do documento não encontrado: {source.name}.")

    with tempfile.TemporaryDirectory(prefix="fluej-doc-") as temp:
        temp_dir = Path(temp)
        doc = Document(source)
        _replace_markers(doc, replacements)

        unresolved = []
        for paragraph in _all_paragraphs(doc):
            if re.search(r"\{\{[A-Z0-9_]+\}\}|\[[^\]]+\]|<XXX>|\bXXX\b", paragraph.text):
                unresolved.append(paragraph.text)
        if unresolved:
            raise HTTPException(
                422,
                "O modelo contém campos que não foram preenchidos. Confira o cadastro do membro e os marcadores do DOCX.",
            )

        docx_path = temp_dir / f"{output_name}.docx"
        doc.save(docx_path)
        pdf_path = _convert_to_pdf(docx_path, temp_dir)
        content = pdf_path.read_bytes()
        if not content.startswith(b"%PDF-"):
            raise HTTPException(500, "O arquivo gerado não é um PDF válido.")
        return content, f"{output_name}.pdf"
