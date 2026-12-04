import base64
import json
import os

import pytest

from baixa_xml import windows_store as ws
from baixa_xml.certificado import CertificadoError
from baixa_xml.sefaz import SefazError

TP1 = "A" * 40
TP2 = "B" * 40
LISTA = [
    {"Thumbprint": TP1.lower(), "Nome": "AÇOUGUE TESTE LTDA:37357501000130", "NotAfter": "2027-07-01T14:59:59Z"},
    {"Thumbprint": TP2, "Nome": "AÇOUGUE TESTE LTDA:37357501000130", "NotAfter": "2028-07-01T14:59:59Z"},
    {"Thumbprint": "C" * 40, "Nome": "JOAO DA SILVA", "NotAfter": "2027-01-01T00:00:00Z"},  # não é e-CNPJ
]


def b64(texto: str) -> str:
    return base64.b64encode(texto.encode("utf-8")).decode()


def test_parse_lista_filtra_ecnpj_e_ordena():
    certs = ws.parse_lista(json.dumps(LISTA))
    assert [c.thumbprint for c in certs] == [TP2, TP1]          # mais novo primeiro
    assert certs[0].nome == "AÇOUGUE TESTE LTDA" and certs[0].cnpj == "37357501000130"
    assert certs[0].validade.year == 2028 and certs[0].validade.tzinfo is not None


def test_parse_lista_objeto_unico_e_vazio():
    assert len(ws.parse_lista(json.dumps(LISTA[0]))) == 1   # PowerShell pode devolver objeto, não lista
    assert ws.parse_lista("[]") == []


def test_listar_usa_o_runner():
    chamado = {}

    def runner(script, env, timeout):
        chamado["script"] = script
        return 0, b64(json.dumps(LISTA)), ""

    certs = ws.listar_certificados_windows(runner)
    assert len(certs) == 2 and "Cert:\\CurrentUser\\My" in chamado["script"]


def test_listar_erro_do_powershell():
    with pytest.raises(CertificadoError, match="Não consegui ler"):
        ws.listar_certificados_windows(lambda s, e, t: (1, "", "acesso negado"))


def test_listar_fora_do_windows(monkeypatch):
    monkeypatch.setattr(ws, "IS_WINDOWS", False)
    with pytest.raises(CertificadoError, match="só existe no Windows"):
        ws.listar_certificados_windows()


SOAP_OK = """<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body><r>
<retDistDFeInt xmlns="http://www.portalfiscal.inf.br/nfe"><cStat>137</cStat><xMotivo>Nenhum</xMotivo>
<ultNSU>000000000000010</ultNSU><maxNSU>000000000000010</maxNSU></retDistDFeInt></r></s:Body></s:Envelope>"""


def test_cliente_envia_pelo_powershell_e_le_resposta():
    visto = {}

    def runner(script, env, timeout):
        visto["env"], visto["script"] = env, script
        visto["corpo"] = open(env["BX_BODY"], "rb").read().decode("utf-8")  # o arquivo existe durante a chamada
        return 0, b64(SOAP_OK), ""

    c = ws.DistDFeWindowsClient(TP1.lower(), "37357501000130", "RJ", 2, intervalo=0, runner=runner)
    lote = c.consultar("000000000000010")
    assert lote.cstat == 137
    assert visto["env"]["BX_THUMB"] == TP1
    assert visto["env"]["BX_URL"].startswith("https://hom1.nfe.fazenda.gov.br")
    assert "soap+xml" in visto["env"]["BX_CT"]
    assert "<CNPJ>37357501000130</CNPJ>" in visto["corpo"] and "<tpAmb>2</tpAmb>" in visto["corpo"]
    assert not os.path.exists(visto["env"]["BX_BODY"])  # arquivo temporário apagado


def test_cliente_erro_vira_sefazerror():
    c = ws.DistDFeWindowsClient(TP1, "37357501000130", "RJ", 1, intervalo=0,
                                runner=lambda s, e, t: (1, "", "The request was aborted: Could not create SSL/TLS secure channel."))
    with pytest.raises(SefazError, match="SSL/TLS"):
        c.consultar("0" * 15)


@pytest.mark.parametrize("ruim", ["", "123", "Z" * 40, "A" * 40 + '"; calc "'])
def test_thumbprint_invalido_e_recusado(ruim):
    with pytest.raises(SefazError):
        ws.DistDFeWindowsClient(ruim, "37357501000130", "RJ", 1)
