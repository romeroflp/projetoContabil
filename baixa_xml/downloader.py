"""Laço de download: pede lotes à SEFAZ, filtra por período e grava os XMLs na pasta."""
from __future__ import annotations

import threading
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Callable

from .sefaz import NSU_ZERO, Documento, achar, texto


@dataclass
class Resultado:
    ok: bool = False
    cancelado: bool = False
    mensagem: str = ""
    ult_nsu: str = NSU_ZERO
    nsu_zerado: bool = False
    salvos: int = 0
    existentes: int = 0
    fora_periodo: int = 0   # notas (resumo ou completas) emitidas fora do período escolhido
    resumos: int = 0        # no período, mas só como resumo: precisam da ciência da operação
    outros: int = 0         # eventos etc., ignorados
    chaves_resumo: list[str] = field(default_factory=list)     # chaves dos resumos no período
    chaves_completas: list[str] = field(default_factory=list)  # chaves cujo XML completo chegou


def _data_emissao(root: ET.Element) -> date | None:
    dh = texto(root, "dhEmi") or texto(root, "dEmi")
    try:
        return datetime.fromisoformat(dh).date() if dh else None
    except ValueError:
        return None


def _processar(doc: Documento, pasta: Path, de: date | None, ate: date | None, r: Resultado) -> None:
    resumo = doc.schema.startswith("resNFe")
    if not resumo and not doc.schema.startswith("procNFe"):
        r.outros += 1
        return
    root = ET.fromstring(doc.xml)
    chave = texto(root, "chNFe")
    if not chave:
        inf = achar(root, "infNFe")
        chave = (inf.get("Id", "") if inf is not None else "").removeprefix("NFe")
    if not chave:
        r.outros += 1
        return
    emissao = _data_emissao(root)
    if emissao and ((de and emissao < de) or (ate and emissao > ate)):
        r.fora_periodo += 1
        return
    if resumo:
        r.resumos += 1
        r.chaves_resumo.append(chave)
        return
    r.chaves_completas.append(chave)
    destino = pasta / f"{chave}-nfe.xml"
    if destino.exists():
        r.existentes += 1
        return
    destino.write_text(doc.xml, encoding="utf-8")
    r.salvos += 1


def baixar(
    client,
    pasta: str | Path,
    ult_nsu: str,
    de: date | None = None,
    ate: date | None = None,
    on_log: Callable[[str], None] | None = None,
    on_progress: Callable[[int, int], None] | None = None,
    cancel: threading.Event | None = None,
) -> Resultado:
    log = on_log or (lambda m: None)
    prog = on_progress or (lambda a, b: None)
    cancel = cancel or threading.Event()
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    r = Resultado(ult_nsu=ult_nsu.zfill(15))
    zerou = False
    try:
        while True:
            if cancel.is_set():
                r.cancelado, r.mensagem = True, "Cancelado."
                break
            lote = client.consultar(r.ult_nsu)
            log(f"cStat {lote.cstat} - {lote.xmotivo}")
            if lote.cstat == 589 and not zerou:
                zerou, r.nsu_zerado, r.ult_nsu = True, True, NSU_ZERO
                log("NSU salvo maior que o da base nacional. Recomeçando do zero.")
                continue
            if lote.cstat == 137:
                r.ok, r.mensagem = True, "Nenhum documento novo."
                break
            if lote.cstat != 138:
                r.mensagem = lote.mensagem
                break
            for doc in lote.docs:
                _processar(doc, pasta, de, ate, r)
            anterior, r.ult_nsu = int(r.ult_nsu), lote.ult_nsu
            atual, maximo = int(lote.ult_nsu), int(lote.max_nsu)
            prog(atual, maximo)
            if atual >= maximo:
                r.ok, r.mensagem = True, "Concluído."
                break
            if atual <= anterior:  # proteção contra laço infinito
                r.mensagem = "A SEFAZ não avançou o NSU. Interrompido."
                break
    except Exception as e:  # rede, certificado, SSL...
        r.mensagem = f"Falha na comunicação: {e}"
    return r
