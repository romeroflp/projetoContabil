"""Manifestação do Destinatário: evento 210210 (Ciência da Operação).

Registrar a ciência é o que faz o Ambiente Nacional liberar o XML completo (procNFe) das notas que
chegaram só como resumo (resNFe). É um ATO FISCAL em nome da empresa: o app só o executa quando o
usuário confirma, e apenas para as notas pendentes que ele baixou.

Fluxo: montar o lote (envEvento) -> assinar cada evento (XMLDSig RSA-SHA1, como o schema da NF-e exige)
-> SOAP 1.2 para o RecepcaoEvento do Ambiente Nacional -> ler o retorno (retEnvEvento).
"""
from __future__ import annotations

import base64
import copy
import hashlib
import os
import re
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

from . import windows_store as ws
from .certificado import CertificadoError
from .sefaz import SefazError, achar, texto

NS_NFE = "http://www.portalfiscal.inf.br/nfe"
NS_DSIG = "http://www.w3.org/2000/09/xmldsig#"
NS_WSDL_EVENTO = "http://www.portalfiscal.inf.br/nfe/wsdl/NFeRecepcaoEvento4"
CONTENT_TYPE_EVENTO = f'application/soap+xml; charset=utf-8; action="{NS_WSDL_EVENTO}/nfeRecepcaoEvento"'
URLS_EVENTO = {
    1: "https://www.nfe.fazenda.gov.br/NFeRecepcaoEvento4/NFeRecepcaoEvento4.asmx",
    2: "https://hom1.nfe.fazenda.gov.br/NFeRecepcaoEvento4/NFeRecepcaoEvento4.asmx",
}

TP_EVENTO_CIENCIA = "210210"
DESC_CIENCIA = "Ciencia da Operacao"   # sem acento, como o schema pede
TP_EVENTO_CONFIRMACAO = "210200"       # Confirmação da Operação: manifestação CONCLUSIVA (aceita prazo maior)
DESC_CONFIRMACAO = "Confirmacao da Operacao"
DESCRICAO_EVENTO = {TP_EVENTO_CIENCIA: DESC_CIENCIA, TP_EVENTO_CONFIRMACAO: DESC_CONFIRMACAO}
C_ORGAO_AN = "91"                      # a manifestação é recebida pelo Ambiente Nacional
MAX_POR_LOTE = 20

# Algoritmos fixados pelo schema de assinatura da NF-e (xmldsig-core-schema v1.01)
ALG_C14N = "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"
ALG_RSA_SHA1 = "http://www.w3.org/2000/09/xmldsig#rsa-sha1"
ALG_SHA1 = "http://www.w3.org/2000/09/xmldsig#sha1"
ALG_ENVELOPED = "http://www.w3.org/2000/09/xmldsig#enveloped-signature"

STATUS_OK = {135, 136}   # 135: registrado e vinculado à NF-e · 136: registrado, ainda não vinculado
STATUS_DUPLICADO = 573   # evento já registrado antes (conta como pendência resolvida)
STATUS_PRAZO = 596       # "Evento apresentado apos o prazo permitido [10 dias]": só o Portal Danfe resolve


# ---------------------------------------------------------------- dados
@dataclass
class RetornoEvento:
    chave: str
    cstat: int
    xmotivo: str
    protocolo: str = ""


@dataclass
class RetornoLote:
    cstat: int
    xmotivo: str
    eventos: list[RetornoEvento] = field(default_factory=list)


@dataclass
class ResultadoManifestacao:
    ok: bool = False
    cancelado: bool = False
    mensagem: str = ""
    registradas: list[str] = field(default_factory=list)   # chaves resolvidas (novas + já registradas)
    ja_registradas: int = 0
    rejeitadas: dict[str, str] = field(default_factory=dict)  # chave -> "cStat motivo"
    fora_prazo: list[str] = field(default_factory=list)       # subconjunto de rejeitadas: recusadas por prazo (596)


# ---------------------------------------------------------------- XML do evento
def _validar(chave: str, cnpj: str) -> None:
    if not re.fullmatch(r"\d{44}", chave):
        raise ValueError(f"Chave de acesso inválida: {chave!r}")
    if not re.fullmatch(r"[0-9A-Z]{14}", cnpj):
        raise ValueError(f"CNPJ inválido: {cnpj!r}")


def montar_lote(chaves: list[str], cnpj: str, ambiente: int, id_lote: str | None = None,
                agora: datetime | None = None, tipo: str = TP_EVENTO_CIENCIA) -> str:
    """envEvento SEM assinatura, com um <evento> do `tipo` (210210 ciência ou 210200 confirmação) por chave,
    no máximo 20. A estrutura é a mesma para os dois; só mudam tpEvento, o Id e descEvento."""
    if tipo not in DESCRICAO_EVENTO:
        raise ValueError(f"Tipo de evento não suportado: {tipo!r}")
    if not 1 <= len(chaves) <= MAX_POR_LOTE:
        raise ValueError(f"Um lote aceita de 1 a {MAX_POR_LOTE} eventos.")
    agora = agora or datetime.now(timezone(timedelta(hours=-3)))
    dh = agora.isoformat(timespec="seconds")  # AAAA-MM-DDThh:mm:ss-03:00
    id_lote = id_lote or str(int(time.time() * 1000) % 10**15)
    eventos = []
    for ch in chaves:
        _validar(ch, cnpj)
        eventos.append(
            f'<evento versao="1.00"><infEvento Id="ID{tipo}{ch}01">'
            f"<cOrgao>{C_ORGAO_AN}</cOrgao><tpAmb>{ambiente}</tpAmb><CNPJ>{cnpj}</CNPJ><chNFe>{ch}</chNFe>"
            f"<dhEvento>{dh}</dhEvento><tpEvento>{tipo}</tpEvento><nSeqEvento>1</nSeqEvento>"
            f'<verEvento>1.00</verEvento><detEvento versao="1.00"><descEvento>{DESCRICAO_EVENTO[tipo]}</descEvento>'
            "</detEvento></infEvento></evento>"
        )
    return f'<envEvento xmlns="{NS_NFE}" versao="1.00"><idLote>{id_lote}</idLote>{"".join(eventos)}</envEvento>'


def montar_soap(xml_assinado: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soap12:Envelope xmlns:soap12="http://www.w3.org/2003/05/soap-envelope"><soap12:Body>'
        f'<nfeDadosMsg xmlns="{NS_WSDL_EVENTO}">{xml_assinado}</nfeDadosMsg>'
        "</soap12:Body></soap12:Envelope>"
    )


# ---------------------------------------------------------------- assinatura (caminho .pfx)
def assinar_eventos_pfx(xml_lote: str, pfx_path: str, senha: str) -> str:
    """Assina cada <evento> (XMLDSig enveloped, C14N 1.0, RSA-SHA1/SHA1). Usado com arquivo .pfx;
    com certificado do Windows quem assina é o PowerShell (a chave não sai do Windows)."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.serialization import Encoding, pkcs12
    from lxml import etree

    try:
        with open(pfx_path, "rb") as f:
            chave_priv, cert, _ = pkcs12.load_key_and_certificates(f.read(), senha.encode())
    except FileNotFoundError:
        raise CertificadoError("Arquivo do certificado não encontrado.")
    except ValueError:
        raise CertificadoError("Senha incorreta ou arquivo de certificado inválido.")
    if chave_priv is None or cert is None:
        raise CertificadoError("O arquivo .pfx não contém chave privada e certificado.")
    cert_b64 = base64.b64encode(cert.public_bytes(Encoding.DER)).decode()

    def c14n(el) -> bytes:
        # O lxml, ao canonicalizar um trecho dentro de uma árvore maior, acrescenta xmlns="" indevido
        # aos filhos (a assinatura seria recusada). Canonicalizar uma cópia independente evita isso.
        return etree.tostring(copy.deepcopy(el), method="c14n")

    def sub(pai, nome, **atrib):
        e = etree.SubElement(pai, f"{{{NS_DSIG}}}{nome}")
        for k, v in atrib.items():
            e.set(k, v)
        return e

    root = etree.fromstring(xml_lote.encode("utf-8"))
    for evento in root.findall(f"{{{NS_NFE}}}evento"):
        inf = evento.find(f"{{{NS_NFE}}}infEvento")
        digest = base64.b64encode(hashlib.sha1(c14n(inf)).digest()).decode()

        sig = etree.SubElement(evento, f"{{{NS_DSIG}}}Signature", nsmap={None: NS_DSIG})
        si = sub(sig, "SignedInfo")
        sub(si, "CanonicalizationMethod", Algorithm=ALG_C14N)
        sub(si, "SignatureMethod", Algorithm=ALG_RSA_SHA1)
        ref = sub(si, "Reference", URI="#" + inf.get("Id"))
        trs = sub(ref, "Transforms")
        sub(trs, "Transform", Algorithm=ALG_ENVELOPED)
        sub(trs, "Transform", Algorithm=ALG_C14N)
        sub(ref, "DigestMethod", Algorithm=ALG_SHA1)
        sub(ref, "DigestValue").text = digest

        valor = chave_priv.sign(c14n(si), padding.PKCS1v15(), hashes.SHA1())
        sub(sig, "SignatureValue").text = base64.b64encode(valor).decode()
        sub(sub(sub(sig, "KeyInfo"), "X509Data"), "X509Certificate").text = cert_b64
    return etree.tostring(root, encoding="unicode")


# ---------------------------------------------------------------- retorno
def interpretar_retorno(xml_text: str) -> RetornoLote:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        raise SefazError(f"Resposta da SEFAZ ilegível: {e}")
    ret = achar(root, "retEnvEvento")
    if ret is None:
        raise SefazError("Resposta inesperada da SEFAZ (sem retEnvEvento).")
    eventos = []
    for el in ret.iter():
        if el.tag.rsplit("}", 1)[-1] == "retEvento":
            inf = achar(el, "infEvento")
            if inf is None:
                continue
            eventos.append(RetornoEvento(
                chave=texto(inf, "chNFe"), cstat=int(texto(inf, "cStat") or 0),
                xmotivo=texto(inf, "xMotivo"), protocolo=texto(inf, "nProt")))
    return RetornoLote(cstat=int(texto(ret, "cStat") or 0), xmotivo=texto(ret, "xMotivo"), eventos=eventos)


# ---------------------------------------------------------------- envio
class ManifestadorPfx:
    """Assina em Python (lxml + cryptography) e envia com requests-pkcs12. Não testado na SEFAZ."""

    def __init__(self, pfx_path: str, senha: str, cnpj: str, ambiente: int,
                 verify=True, timeout: int = 60, tipo: str = TP_EVENTO_CIENCIA):
        self.pfx_path, self.senha, self.cnpj, self.ambiente, self.tipo = pfx_path, senha, cnpj, ambiente, tipo
        self.verify, self.timeout = verify, timeout

    def enviar(self, chaves: list[str]) -> RetornoLote:
        import requests_pkcs12  # import tardio: o modo demonstração não precisa

        assinado = assinar_eventos_pfx(montar_lote(chaves, self.cnpj, self.ambiente, tipo=self.tipo),
                                    self.pfx_path, self.senha)
        r = requests_pkcs12.post(
            URLS_EVENTO[self.ambiente], data=montar_soap(assinado).encode("utf-8"),
            headers={"Content-Type": CONTENT_TYPE_EVENTO},
            pkcs12_filename=self.pfx_path, pkcs12_password=self.senha,
            verify=self.verify, timeout=self.timeout)
        r.raise_for_status()
        return interpretar_retorno(r.text)


# Assina (SignedXml do .NET, com a chave que continua no Windows) e envia, tudo no mesmo script.
PS_ASSINAR_ENVIAR = r"""
$ErrorActionPreference = 'Stop'
try {
  try { Add-Type -AssemblyName System.Security.Cryptography.Xml } catch { Add-Type -AssemblyName System.Security }
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  $cert = Get-Item ('Cert:\CurrentUser\My\' + $env:BX_THUMB)
  $rsa  = [System.Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPrivateKey($cert)
  if ($null -eq $rsa) { throw 'Sem acesso a chave privada do certificado escolhido.' }

  $doc = [System.Xml.XmlDocument]::new()
  $doc.PreserveWhitespace = $true
  $doc.Load($env:BX_BODY)
  $ns = [System.Xml.XmlNamespaceManager]::new($doc.NameTable)
  $ns.AddNamespace('n', 'http://www.portalfiscal.inf.br/nfe')

  foreach ($ev in @($doc.SelectNodes('//n:evento', $ns))) {
    $inf = $ev.SelectSingleNode('n:infEvento', $ns)
    $sx  = [System.Security.Cryptography.Xml.SignedXml]::new($doc)
    $sx.SigningKey = $rsa
    $sx.SignedInfo.CanonicalizationMethod = [System.Security.Cryptography.Xml.SignedXml]::XmlDsigC14NTransformUrl
    $sx.SignedInfo.SignatureMethod        = [System.Security.Cryptography.Xml.SignedXml]::XmlDsigRSASHA1Url
    $ref = [System.Security.Cryptography.Xml.Reference]::new('#' + $inf.GetAttribute('Id'))
    $ref.DigestMethod = [System.Security.Cryptography.Xml.SignedXml]::XmlDsigSHA1Url
    [void]$ref.AddTransform([System.Security.Cryptography.Xml.XmlDsigEnvelopedSignatureTransform]::new())
    [void]$ref.AddTransform([System.Security.Cryptography.Xml.XmlDsigC14NTransform]::new())
    $sx.AddReference($ref)
    $ki = [System.Security.Cryptography.Xml.KeyInfo]::new()
    $ki.AddClause([System.Security.Cryptography.Xml.KeyInfoX509Data]::new($cert))
    $sx.KeyInfo = $ki
    $sx.ComputeSignature()
    [void]$ev.AppendChild($doc.ImportNode($sx.GetXml(), $true))
  }

  $soap  = '<?xml version="1.0" encoding="utf-8"?><soap12:Envelope xmlns:soap12="http://www.w3.org/2003/05/soap-envelope"><soap12:Body><nfeDadosMsg xmlns="' + $env:BX_WSDL + '">' + $doc.DocumentElement.OuterXml + '</nfeDadosMsg></soap12:Body></soap12:Envelope>'
  $corpo = [System.Text.Encoding]::UTF8.GetBytes($soap)
  $r = Invoke-WebRequest -Uri $env:BX_URL -Method Post -Certificate $cert `
        -ContentType $env:BX_CT -Body $corpo -UseBasicParsing -TimeoutSec ([int]$env:BX_TIMEOUT)
  [Console]::Out.Write([Convert]::ToBase64String($r.RawContentStream.ToArray()))
} catch {
  [Console]::Error.WriteLine($_.Exception.Message)
  exit 1
}
"""


class ManifestadorWindows:
    """Assina e envia com o certificado do repositório do Windows (chave não exportada; serve A3).
    ATENÇÃO: ainda não testado num Windows de verdade nem contra a SEFAZ."""

    def __init__(self, thumbprint: str, cnpj: str, ambiente: int, timeout: int = 60,
                 runner: ws.Runner | None = None, tipo: str = TP_EVENTO_CIENCIA):
        if not re.fullmatch(r"[0-9A-Fa-f]{40}", thumbprint or ""):
            raise SefazError("Identificador (thumbprint) do certificado inválido.")
        self.thumbprint, self.cnpj, self.ambiente, self.tipo = thumbprint.upper(), cnpj, ambiente, tipo
        self.timeout = timeout
        self.runner = runner or (lambda s, e, t: ws.rodar_powershell(s, e, t))

    def enviar(self, chaves: list[str]) -> RetornoLote:
        lote = montar_lote(chaves, self.cnpj, self.ambiente, tipo=self.tipo).encode("utf-8")
        with tempfile.NamedTemporaryFile("wb", suffix=".xml", delete=False) as f:
            f.write(lote)
            caminho = f.name
        try:
            env = {"BX_THUMB": self.thumbprint, "BX_BODY": caminho, "BX_URL": URLS_EVENTO[self.ambiente],
                   "BX_CT": CONTENT_TYPE_EVENTO, "BX_WSDL": NS_WSDL_EVENTO, "BX_TIMEOUT": str(self.timeout)}
            try:
                codigo, saida, erro = self.runner(PS_ASSINAR_ENVIAR, env, self.timeout + 60)
            except (OSError, subprocess.TimeoutExpired) as e:
                raise SefazError(f"Falha ao executar o PowerShell: {e}")
        finally:
            os.unlink(caminho)
        if codigo != 0:
            raise SefazError(f"Falha ao assinar/enviar o evento: {(erro or saida).strip()[:400]}")
        try:
            return interpretar_retorno(base64.b64decode(saida.strip()).decode("utf-8"))
        except ValueError:
            raise SefazError("Resposta ilegível do PowerShell.")


class MockManifestador:
    """Para o modo demonstração: registra a ciência no MockClient, que passa a entregar o XML completo."""

    def __init__(self, mock, tipo: str = TP_EVENTO_CIENCIA):
        self.mock, self.tipo = mock, tipo

    def enviar(self, chaves: list[str]) -> RetornoLote:
        if self.mock.atraso:
            time.sleep(self.mock.atraso)
        eventos = []
        for ch in chaves:
            cstat, motivo = self.mock.registrar_evento(ch, self.tipo)
            eventos.append(RetornoEvento(ch, cstat, motivo, "891000000000001" if cstat == 135 else ""))
        return RetornoLote(128, "Lote de evento processado", eventos)


# ---------------------------------------------------------------- orquestração
def manifestar_ciencia(
    manifestador,
    chaves: list[str],
    on_log: Callable[[str], None] | None = None,
    on_progress: Callable[[int, int], None] | None = None,
    cancel=None,
    pausa: float = 1.0,
) -> ResultadoManifestacao:
    """Envia a ciência em lotes de até 20 e classifica cada retorno. Nunca lança exceção."""
    log = on_log or (lambda m: None)
    prog = on_progress or (lambda a, b: None)
    r = ResultadoManifestacao()
    unicas = list(dict.fromkeys(chaves))
    feitas = 0
    try:
        for i in range(0, len(unicas), MAX_POR_LOTE):
            if cancel is not None and cancel.is_set():
                r.cancelado, r.mensagem = True, "Cancelado."
                return r
            if i and pausa:
                time.sleep(pausa)
            lote = unicas[i:i + MAX_POR_LOTE]
            ret = manifestador.enviar(lote)
            log(f"Lote de {len(lote)}: cStat {ret.cstat} - {ret.xmotivo}")
            if ret.cstat != 128:  # 128 = lote processado; qualquer outro é rejeição do lote inteiro
                r.mensagem = f"Lote rejeitado: cStat {ret.cstat} - {ret.xmotivo}"
                return r
            por_chave = {e.chave: e for e in ret.eventos}
            for pos, ch in enumerate(lote):
                ev = por_chave.get(ch) or (ret.eventos[pos] if pos < len(ret.eventos) else None)
                if ev is None:
                    r.rejeitadas[ch] = "sem retorno da SEFAZ para este evento"
                elif ev.cstat in STATUS_OK:
                    r.registradas.append(ch)
                elif ev.cstat == STATUS_DUPLICADO or "uplicidade" in ev.xmotivo:
                    r.registradas.append(ch)
                    r.ja_registradas += 1
                else:
                    r.rejeitadas[ch] = f"{ev.cstat} {ev.xmotivo}"
                    if ev.cstat == STATUS_PRAZO or "prazo" in ev.xmotivo.lower():
                        r.fora_prazo.append(ch)
                    log(f"Rejeitada {ch}: {ev.cstat} {ev.xmotivo}")
            feitas += len(lote)
            prog(feitas, len(unicas))
        r.ok, r.mensagem = True, "Concluído."
    except Exception as e:  # rede, certificado, assinatura...
        r.mensagem = f"Falha na comunicação: {e}"
    return r
