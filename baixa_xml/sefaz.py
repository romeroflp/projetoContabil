"""Distribuição DF-e (Ambiente Nacional): requisição SOAP, leitura da resposta e um cliente
simulado para testar sem certificado."""
from __future__ import annotations

import base64
import gzip
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, timedelta

NSU_ZERO = "0" * 15
NS_WSDL = "http://www.portalfiscal.inf.br/nfe/wsdl/NFeDistribuicaoDFe"
CONTENT_TYPE = f'application/soap+xml; charset=utf-8; action="{NS_WSDL}/nfeDistDFeInteresse"'
URLS = {
    1: "https://www1.nfe.fazenda.gov.br/NFeDistribuicaoDFe/NFeDistribuicaoDFe.asmx",
    2: "https://hom1.nfe.fazenda.gov.br/NFeDistribuicaoDFe/NFeDistribuicaoDFe.asmx",
}
UF_CODIGO = {
    "AC": "12", "AL": "27", "AP": "16", "AM": "13", "BA": "29", "CE": "23", "DF": "53",
    "ES": "32", "GO": "52", "MA": "21", "MT": "51", "MS": "50", "MG": "31", "PA": "15",
    "PB": "25", "PR": "41", "PE": "26", "PI": "22", "RJ": "33", "RN": "24", "RS": "43",
    "RO": "11", "RR": "14", "SC": "42", "SP": "35", "SE": "28", "TO": "17",
}

# Mensagens em português para os códigos mais comuns
MENSAGENS = {
    137: "Nenhum documento novo para este CNPJ.",
    589: "O NSU salvo é maior que o da base nacional (provavelmente é de outro certificado ou ambiente).",
    656: "Consumo indevido: a SEFAZ pede para aguardar cerca de 1 hora antes de consultar de novo.",
    108: "Serviço da SEFAZ paralisado momentaneamente. Tente mais tarde.",
    109: "Serviço da SEFAZ paralisado sem previsão. Tente mais tarde.",
}


class SefazError(Exception):
    pass


@dataclass
class Documento:
    nsu: str
    schema: str   # ex.: "procNFe_v4.00.xsd", "resNFe_v1.01.xsd"
    xml: str


@dataclass
class Lote:
    cstat: int
    xmotivo: str
    ult_nsu: str
    max_nsu: str
    docs: list[Documento] = field(default_factory=list)

    @property
    def mensagem(self) -> str:
        return MENSAGENS.get(self.cstat, f"Rejeição {self.cstat}: {self.xmotivo}")


# ---------- XML helpers (ignoram namespace) ----------
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def achar(root: ET.Element, nome: str) -> ET.Element | None:
    for e in root.iter():
        if _local(e.tag) == nome:
            return e
    return None


def texto(root: ET.Element, nome: str) -> str:
    e = achar(root, nome)
    return (e.text or "").strip() if e is not None else ""


# ---------- requisição / resposta ----------
def montar_envelope(cnpj: str, uf: str, ambiente: int, ult_nsu: str) -> str:
    uf_cod = UF_CODIGO[uf]
    dados = (
        f'<distDFeInt xmlns="http://www.portalfiscal.inf.br/nfe" versao="1.01">'
        f"<tpAmb>{ambiente}</tpAmb><cUFAutor>{uf_cod}</cUFAutor><CNPJ>{cnpj}</CNPJ>"
        f"<distNSU><ultNSU>{ult_nsu}</ultNSU></distNSU></distDFeInt>"
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soap12:Envelope xmlns:soap12="http://www.w3.org/2003/05/soap-envelope" '
        f'xmlns:nfe="{NS_WSDL}"><soap12:Header><nfe:nfeCabecMsg>'
        f"<nfe:cUFAutor>{uf_cod}</nfe:cUFAutor><nfe:versaoDados>1.01</nfe:versaoDados>"
        "</nfe:nfeCabecMsg></soap12:Header><soap12:Body><nfe:nfeDistDFeInteresse>"
        f"<nfe:nfeDadosMsg>{dados}</nfe:nfeDadosMsg></nfe:nfeDistDFeInteresse>"
        "</soap12:Body></soap12:Envelope>"
    )


def interpretar_resposta(xml_text: str) -> Lote:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        raise SefazError(f"Resposta da SEFAZ ilegível: {e}")
    ret = achar(root, "retDistDFeInt")
    if ret is None:
        raise SefazError("Resposta inesperada da SEFAZ (sem retDistDFeInt).")
    docs = []
    for e in ret.iter():
        if _local(e.tag) == "docZip":
            conteudo = gzip.decompress(base64.b64decode(e.text or "")).decode("utf-8")
            docs.append(Documento(e.get("NSU", ""), e.get("schema", ""), conteudo))
    return Lote(
        cstat=int(texto(ret, "cStat") or 0),
        xmotivo=texto(ret, "xMotivo"),
        ult_nsu=texto(ret, "ultNSU") or NSU_ZERO,
        max_nsu=texto(ret, "maxNSU") or NSU_ZERO,
        docs=docs,
    )


# ---------- clientes ----------
class DistDFeClient:
    """Cliente real. ATENÇÃO: ainda não testado contra a SEFAZ (precisa de certificado)."""

    def __init__(self, pfx_path, senha, cnpj, uf, ambiente, verify=True, timeout=60, intervalo=1.0):
        self.pfx_path, self.senha = pfx_path, senha
        self.cnpj, self.uf, self.ambiente = cnpj, uf, ambiente
        self.verify, self.timeout, self.intervalo = verify, timeout, intervalo
        self._ultima = 0.0

    def consultar(self, ult_nsu: str) -> Lote:
        import requests_pkcs12  # import tardio: o modo demo não precisa dele

        espera = self.intervalo - (time.monotonic() - self._ultima)
        if espera > 0:
            time.sleep(espera)
        headers = {"Content-Type": CONTENT_TYPE}
        r = requests_pkcs12.post(
            URLS[self.ambiente],
            data=montar_envelope(self.cnpj, self.uf, self.ambiente, ult_nsu).encode("utf-8"),
            headers=headers,
            pkcs12_filename=self.pfx_path,
            pkcs12_password=self.senha,
            verify=self.verify,
            timeout=self.timeout,
        )
        self._ultima = time.monotonic()
        r.raise_for_status()
        return interpretar_resposta(r.text)


class MockClient:
    """Simula a SEFAZ: `total` documentos, em lotes de 50, 1 a cada 3 é só resumo (resNFe).
    As datas de emissão se espalham por ~60 dias para dar para testar o filtro de período.
    Depois de `registrar_ciencia`, o resumo vira procNFe (XML completo) em um NSU novo, como na SEFAZ."""

    def __init__(self, total=120, lote=50, inicio=date(2026, 9, 15), atraso=0.0, prazo_10_dias=False):
        self.total, self.lote, self.inicio, self.atraso = total, lote, inicio, atraso
        self.prazo_10_dias = prazo_10_dias  # True: 1 em cada 2 resumos é recusado por prazo (cStat 596)
        self.manifestadas: list[str] = []  # chaves com ciência/confirmação registrada (viram NSUs novos)
        self._eventos: set[tuple[str, str]] = set()  # (chave, tipo) já registrados

    @property
    def total_atual(self) -> int:
        return self.total + len(self.manifestadas)

    def _chave(self, n: int) -> str:
        emissao = self.inicio + timedelta(days=n % 60)
        return f"33{emissao:%y%m}11222333000181" + f"55001{n:09d}1{n:08d}0"

    def _doc(self, n: int, completo: bool = False) -> Documento:
        emissao = self.inicio + timedelta(days=n % 60)
        cnpj_emit = "11222333000181"
        chave = self._chave(n)
        dh = f"{emissao.isoformat()}T10:00:00-03:00"
        ns = 'xmlns="http://www.portalfiscal.inf.br/nfe"'
        if n % 3 == 0 and not completo:
            xml = (f'<resNFe {ns} versao="1.01"><chNFe>{chave}</chNFe><CNPJ>{cnpj_emit}</CNPJ>'
                   f"<xNome>Fornecedor Demo {n}</xNome><dhEmi>{dh}</dhEmi><vNF>10.00</vNF></resNFe>")
            return Documento(f"{n:015d}", "resNFe_v1.01.xsd", xml)
        xml = (f'<nfeProc {ns} versao="4.00"><NFe><infNFe Id="NFe{chave}" versao="4.00">'
               f"<ide><nNF>{n}</nNF><dhEmi>{dh}</dhEmi></ide>"
               f"<emit><CNPJ>{cnpj_emit}</CNPJ><xNome>Fornecedor Demo {n}</xNome></emit>"
               f"<total><ICMSTot><vNF>{n * 10 + 0.5:.2f}</vNF></ICMSTot></total></infNFe></NFe>"
               f'<protNFe versao="4.00"><infProt><chNFe>{chave}</chNFe><cStat>100</cStat></infProt>'
               "</protNFe></nfeProc>")
        return Documento(f"{n:015d}", "procNFe_v4.00.xsd", xml)

    def registrar_evento(self, chave: str, tipo: str = "210210") -> tuple[int, str]:
        """Devolve (cStat, xMotivo) como o RecepcaoEvento faria. A ciência (210210) tem prazo de 10 dias
        (recusa 596 quando `prazo_10_dias`); a confirmação (210200) aceita prazo maior e é sempre aceita."""
        n = int(chave[25:34]) if re.fullmatch(r"\d{44}", chave) else 0
        if not (1 <= n <= self.total) or n % 3 != 0 or self._chave(n) != chave:
            return 217, "Rejeicao: NF-e nao consta na base de dados da SEFAZ"
        if (chave, tipo) in self._eventos:
            return 573, "Rejeicao: Duplicidade de evento"
        if tipo == "210210" and self.prazo_10_dias and n % 6 == 0:
            return 596, "Rejeicao: Evento apresentado apos o prazo permitido para o evento: [10 dias]"
        self._eventos.add((chave, tipo))
        if chave not in self.manifestadas:       # qualquer manifestação libera o XML completo, com NSU novo
            self.manifestadas.append(chave)
        return 135, "Evento registrado e vinculado a NF-e"

    def registrar_ciencia(self, chave: str) -> tuple[int, str]:
        return self.registrar_evento(chave, "210210")

    def consultar(self, ult_nsu: str) -> Lote:
        if self.atraso:
            time.sleep(self.atraso)
        ult = int(ult_nsu)
        total = self.total_atual
        maxn = f"{total:015d}"
        if ult > total:
            return Lote(589, "Rejeicao: Numero do NSU informado superior ao maior NSU da base", ult_nsu, maxn)
        if ult == total:
            return Lote(137, "Nenhum documento localizado", ult_nsu, maxn)
        fim = min(ult + self.lote, total)
        docs = []
        for nsu in range(ult + 1, fim + 1):
            if nsu <= self.total:
                docs.append(self._doc(nsu))
            else:  # nota que recebeu ciência: agora vem o XML completo, com NSU novo
                n = int(self.manifestadas[nsu - self.total - 1][25:34])
                doc = self._doc(n, completo=True)
                doc.nsu = f"{nsu:015d}"
                docs.append(doc)
        return Lote(138, "Documento localizado", f"{fim:015d}", maxn, docs)
