"""Download de XML pelo Portal Danfe (https://portaldanfe.com/api-danfe), para as notas em que a SEFAZ recusou
a Ciência da Operação por prazo (cStat 596, "[10 dias]") e que, por isso, nunca chegam completas pela
Distribuição DF-e.

Contrato usado (documentação do Portal Danfe):
  POST https://portaldanfe.com/api/v1/consulta   {"chave": "<44 dígitos>", "format": "xml"}
  200  -> o XML da nota        | erros -> JSON {"error": "...", "message": "..."} e cabeçalho X-Error-Code
  429  -> limite_minuto (60 pedidos/min, com Retry-After) ou cotas diárias (cota_404_ip, cota_cnpj)
  Sem chave de API: grátis, só notas recentes. Com chave (planos pagos): cabeçalho X-Api-Key.
"""
from __future__ import annotations

import base64
import json
import threading
import xml.etree.ElementTree as ET
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .sefaz import achar, texto

URL_PADRAO = "https://portaldanfe.com/api/v1/consulta"

# Como cada código de erro é tratado
LIMITE_MINUTO = {"limite_minuto"}                                 # espera e tenta de novo (cooldown)
FATAIS = {"chave_api_invalida", "plano", "ip_nao_autorizado"}     # configuração errada: não adianta continuar
COTA_IP = {"cota_404_ip"}                                         # cota diária de "não encontradas" do IP
TRANSITORIOS = {"servico_indisponivel", "rede", "resposta_invalida"}


# ---------------------------------------------------------------- dados
@dataclass
class Resposta:
    ok: bool
    xml: bytes | None = None
    codigo: str = ""          # código de erro do Portal Danfe (X-Error-Code) ou "rede"
    http: int = 0
    mensagem: str = ""
    espera: float | None = None  # Retry-After, em segundos


@dataclass
class ResultadoPortal:
    ok: bool = False
    cancelado: bool = False
    mensagem: str = ""
    baixadas: list[str] = field(default_factory=list)
    ja_existiam: list[str] = field(default_factory=list)
    falhas: dict[str, str] = field(default_factory=dict)   # chave -> motivo (não vão melhorar sozinhas agora)
    restantes: list[str] = field(default_factory=list)     # não processadas (parou, cancelou ou erro fatal)
    esperas: int = 0                                       # quantos cooldowns foram feitos


# ---------------------------------------------------------------- interpretação da resposta HTTP
def _extrair_xml(corpo: bytes) -> bytes | None:
    """Aceita o XML puro (format=xml) ou o JSON com xml_base64, para não depender de detalhe do servidor."""
    if corpo.lstrip().startswith(b"<"):
        return corpo
    try:
        dados = json.loads(corpo.decode("utf-8"))
        b64 = dados.get("xml_base64") if isinstance(dados, dict) else None
        return base64.b64decode(b64) if b64 else None
    except (ValueError, UnicodeDecodeError):
        return None


def interpretar(status: int, cabecalhos, corpo: bytes) -> Resposta:
    h = {str(k).lower(): v for k, v in dict(cabecalhos).items()}
    if status == 200:
        xml = _extrair_xml(corpo)
        if xml:
            return Resposta(True, xml, http=200)
        return Resposta(False, codigo="resposta_invalida", http=200, mensagem="Resposta 200 sem XML.")
    codigo, mensagem = h.get("x-error-code", ""), ""
    try:
        dados = json.loads(corpo.decode("utf-8"))
        if isinstance(dados, dict):
            codigo = codigo or str(dados.get("error", ""))
            mensagem = str(dados.get("message", ""))
    except (ValueError, UnicodeDecodeError):
        mensagem = corpo[:200].decode("utf-8", "replace")
    espera = None
    try:
        espera = float(h["retry-after"]) if "retry-after" in h else None
    except ValueError:
        pass  # Retry-After em formato de data: ignora e usa o cooldown padrão
    return Resposta(False, codigo=codigo or f"http_{status}", http=status, mensagem=mensagem, espera=espera)


# ---------------------------------------------------------------- clientes
class PortalDanfeClient:
    """Cliente real. ATENÇÃO: ainda não foi chamado contra o serviço de verdade."""

    def __init__(self, api_key: str = "", url: str = URL_PADRAO, timeout: float = 60.0):
        self.api_key, self.url, self.timeout = api_key.strip(), url, timeout

    def consultar(self, chave: str) -> Resposta:
        import requests

        cab = {"Content-Type": "application/json", "User-Agent": "BaixaXML/1.0"}
        if self.api_key:
            cab["X-Api-Key"] = self.api_key
        try:
            r = requests.post(self.url, json={"chave": chave, "format": "xml"}, headers=cab, timeout=self.timeout)
        except requests.RequestException as e:
            return Resposta(False, codigo="rede", mensagem=str(e))
        return interpretar(r.status_code, r.headers, r.content)


class MockPortalClient:
    """Para o modo demonstração: serve as notas da base simulada e finge o limite por minuto
    (a cada `limite` pedidos responde 429), para ver o cooldown funcionando."""

    def __init__(self, mock, limite: int = 5):
        self.mock, self.limite, self._cont = mock, limite, 0

    def consultar(self, chave: str) -> Resposta:
        if self._cont >= self.limite:
            self._cont = 0
            return Resposta(False, codigo="limite_minuto", http=429, mensagem="Limite de 60 pedidos por minuto.")
        self._cont += 1
        n = int(chave[25:34]) if chave.isdigit() and len(chave) == 44 else 0
        if not (1 <= n <= self.mock.total) or self.mock._chave(n) != chave:
            return Resposta(False, codigo="nao_encontrada", http=404, mensagem="Nota não encontrada.")
        return Resposta(True, self.mock._doc(n, completo=True).xml.encode("utf-8"), http=200)


# ---------------------------------------------------------------- orquestração
def _salvar(pasta: Path, chave: str, xml: bytes) -> str | None:
    """Valida e grava o XML. Devolve None se deu certo, ou o motivo da recusa."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return "o Portal Danfe devolveu um XML ilegível"
    achada = texto(root, "chNFe")
    if not achada:
        inf = achar(root, "infNFe")
        achada = (inf.get("Id", "") if inf is not None else "").removeprefix("NFe")
    if achada and achada != chave:
        return f"o XML recebido é de outra nota ({achada})"
    destino = pasta / f"{chave}-nfe.xml"
    tmp = destino.with_suffix(".tmp")
    tmp.write_bytes(xml)       # grava os bytes originais; só aparece com o nome final quando completo
    tmp.replace(destino)
    return None


def baixar_pelo_portal(
    client,
    chaves: list[str],
    pasta: str | Path,
    on_log: Callable[[str], None] | None = None,
    on_progress: Callable[[int, int], None] | None = None,
    cancel: threading.Event | None = None,
    espera: float = 60.0,
    pausa: float = 1.0,
    max_tentativas: int = 3,
    max_limites_seguidos: int = 10,
    esperar: Callable[[float], object] | None = None,
) -> ResultadoPortal:
    """Baixa o XML de cada chave. No limite por minuto (429), faz cooldown de `espera` segundos e continua
    de onde parou, até não sobrar nenhuma chave que ainda possa dar certo. Nunca lança exceção.

    O que NÃO se resolve esperando é encerrado de propósito, para não ficar em laço infinito:
    cotas diárias, nota fora da janela de datas, chave inexistente e erro de chave de API."""
    log = on_log or (lambda m: None)
    prog = on_progress or (lambda a, b: None)
    cancel = cancel or threading.Event()
    esperar = esperar or (lambda s: cancel.wait(s))
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    r = ResultadoPortal()

    unicas = list(dict.fromkeys(chaves))
    fila: deque[str] = deque()
    for ch in unicas:
        if (pasta / f"{ch}-nfe.xml").exists():
            r.ja_existiam.append(ch)
        else:
            fila.append(ch)
    total, feitas = len(unicas), len(r.ja_existiam)
    tentativas: dict[str, int] = {}
    limites_seguidos = 0
    pular_pausa = True  # sem pausa antes do 1º pedido nem logo depois de um cooldown

    def andar(chave: str) -> None:
        nonlocal feitas
        fila.popleft()
        feitas += 1
        prog(feitas, total)

    while fila:
        if cancel.is_set():
            r.cancelado, r.mensagem = True, "Cancelado."
            break
        if not pular_pausa and pausa:
            esperar(pausa)
            if cancel.is_set():
                continue
        pular_pausa = False
        ch = fila[0]
        try:
            resp = client.consultar(ch)
        except Exception as e:  # defesa extra: cliente com defeito não derruba o laço
            resp = Resposta(False, codigo="rede", mensagem=str(e))

        if resp.ok:
            limites_seguidos = 0
            erro = _salvar(pasta, ch, resp.xml or b"")
            if erro:
                r.falhas[ch] = erro
                log(f"Portal Danfe: {ch} recusada: {erro}")
            else:
                r.baixadas.append(ch)
                log(f"Portal Danfe: {ch} baixada")
            andar(ch)
            continue

        cod = resp.codigo
        if cod in LIMITE_MINUTO or (resp.http == 429 and cod not in COTA_IP and cod != "cota_cnpj"):
            limites_seguidos += 1
            if limites_seguidos > max_limites_seguidos:
                r.mensagem = "O Portal Danfe continua recusando por limite. Tente mais tarde."
                break
            r.esperas += 1
            seg = max(espera, resp.espera or 0.0)
            log(f"Limite por minuto atingido. Aguardando {seg:.0f} s para continuar "
                f"({len(fila)} notas restantes).")
            esperar(seg)
            pular_pausa = True
            continue
        limites_seguidos = 0

        if cod in FATAIS:
            r.mensagem = f"Erro na chave de API do Portal Danfe ({cod}): {resp.mensagem}"
            log(r.mensagem)
            break
        if cod in COTA_IP:
            r.mensagem = ("Cota diária de notas não encontradas do seu IP esgotada no Portal Danfe. "
                          "Tente de novo amanhã.")
            log(r.mensagem)
            break
        if cod in TRANSITORIOS or resp.http >= 500:
            tentativas[ch] = tentativas.get(ch, 0) + 1
            if tentativas[ch] >= max_tentativas:
                r.falhas[ch] = f"{cod}: {resp.mensagem}".strip(": ")
                log(f"Portal Danfe: {ch} desistida após {tentativas[ch]} tentativas ({cod})")
                andar(ch)
            else:
                r.esperas += 1
                log(f"Portal Danfe indisponível ({cod}). Aguardando {espera:.0f} s para tentar de novo.")
                esperar(espera)
                pular_pausa = True
            continue

        # nao_encontrada, data_fora_da_janela, dv_invalido, cota_cnpj etc.: esperar não resolve
        r.falhas[ch] = f"{cod}: {resp.mensagem}".strip(": ")
        log(f"Portal Danfe: {ch} não obtida ({cod}) {resp.mensagem}".rstrip())
        andar(ch)

    r.restantes = list(fila)
    if not r.mensagem and not r.cancelado:
        r.mensagem = "Concluído."
    r.ok = not r.restantes and not r.cancelado and r.mensagem == "Concluído."
    return r
