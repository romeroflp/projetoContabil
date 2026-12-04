import base64
import gzip
import threading
from datetime import date, datetime, timedelta, timezone

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID

from baixa_xml import storage
from baixa_xml.certificado import CertificadoError, ler_certificado
from baixa_xml.downloader import baixar
from baixa_xml.sefaz import MockClient, interpretar_resposta, montar_envelope

OUT_DE, OUT_ATE = date(2026, 10, 1), date(2026, 10, 31)


def test_envelope_tem_os_campos_obrigatorios():
    xml = montar_envelope("37357501000130", "RJ", 1, "000000000000000")
    assert "<tpAmb>1</tpAmb>" in xml
    assert "<cUFAutor>33</cUFAutor>" in xml
    assert "<CNPJ>37357501000130</CNPJ>" in xml
    assert "<ultNSU>000000000000000</ultNSU>" in xml


def test_interpretar_resposta_com_docZip():
    conteudo = "<resNFe><chNFe>123</chNFe></resNFe>"
    b64 = base64.b64encode(gzip.compress(conteudo.encode())).decode()
    soap = f"""<soap:Envelope xmlns:soap="http://www.w3.org/2003/05/soap-envelope"><soap:Body>
    <nfeDistDFeInteresseResponse><nfeDistDFeInteresseResult>
    <retDistDFeInt xmlns="http://www.portalfiscal.inf.br/nfe" versao="1.01">
      <cStat>138</cStat><xMotivo>Documento localizado</xMotivo>
      <ultNSU>000000000000007</ultNSU><maxNSU>000000000000009</maxNSU>
      <loteDistDFeInt><docZip NSU="000000000000007" schema="resNFe_v1.01.xsd">{b64}</docZip></loteDistDFeInt>
    </retDistDFeInt></nfeDistDFeInteresseResult></nfeDistDFeInteresseResponse></soap:Body></soap:Envelope>"""
    lote = interpretar_resposta(soap)
    assert lote.cstat == 138 and lote.ult_nsu.endswith("7") and lote.max_nsu.endswith("9")
    assert lote.docs[0].schema == "resNFe_v1.01.xsd"
    assert lote.docs[0].xml == conteudo


def test_download_filtra_periodo_e_classifica(tmp_path):
    r = baixar(MockClient(total=120), tmp_path, "0", OUT_DE, OUT_ATE)
    assert r.ok
    assert r.salvos > 0 and r.fora_periodo > 0 and r.resumos > 0
    assert r.salvos + r.fora_periodo + r.resumos + r.existentes == 120
    assert len(list(tmp_path.glob("*-nfe.xml"))) == r.salvos
    assert r.ult_nsu == "000000000000120"


def test_rodar_de_novo_nao_duplica(tmp_path):
    primeiro = baixar(MockClient(), tmp_path, "0", OUT_DE, OUT_ATE)
    segundo = baixar(MockClient(), tmp_path, "0", OUT_DE, OUT_ATE)
    assert segundo.salvos == 0 and segundo.existentes == primeiro.salvos


def test_sem_novidades_cstat_137(tmp_path):
    r = baixar(MockClient(total=120), tmp_path, "120", OUT_DE, OUT_ATE)
    assert r.ok and r.salvos == 0


def test_nsu_maior_que_a_base_zera_e_continua(tmp_path):
    # o mesmo erro do print: cStat 589 com NSU 7249 numa base menor
    r = baixar(MockClient(total=120), tmp_path, "7249", OUT_DE, OUT_ATE)
    assert r.ok and r.nsu_zerado and r.salvos > 0


def test_cancelar_interrompe_entre_lotes(tmp_path):
    cancel = threading.Event()
    r = baixar(MockClient(total=200, lote=50), tmp_path, "0", OUT_DE, OUT_ATE,
               on_progress=lambda a, b: cancel.set(), cancel=cancel)
    assert r.cancelado and not r.ok
    assert r.ult_nsu == "000000000000050"  # parou depois do 1º lote


def test_erro_de_rede_vira_mensagem(tmp_path):
    class Quebrado:
        def consultar(self, nsu):
            raise ConnectionError("sem internet")

    r = baixar(Quebrado(), tmp_path, "0")
    assert not r.ok and "sem internet" in r.mensagem


def test_config_guarda_nsu_por_cnpj_e_ambiente(tmp_path, monkeypatch):
    monkeypatch.setenv("BAIXAXML_HOME", str(tmp_path))
    cfg = storage.carregar()
    cfg.set_nsu("37357501000130", 1, "7249")
    cfg.set_nsu("37357501000130", 2, "5")
    storage.salvar(cfg)
    cfg2 = storage.carregar()
    assert cfg2.get_nsu("37357501000130", 1) == "000000000007249"
    assert cfg2.get_nsu("37357501000130", 2) == "000000000000005"
    assert cfg2.get_nsu("99999999000199", 1) == "0" * 15
    assert "senha" not in (tmp_path / "config.json").read_text().lower()


def _pfx(tmp_path, cn, senha=b"1234"):
    chave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    agora = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(nome).issuer_name(nome)
            .public_key(chave.public_key()).serial_number(1)
            .not_valid_before(agora - timedelta(days=1)).not_valid_after(agora + timedelta(days=400))
            .sign(chave, hashes.SHA256()))
    arq = tmp_path / "teste.pfx"
    arq.write_bytes(pkcs12.serialize_key_and_certificates(
        b"t", chave, cert, None, serialization.BestAvailableEncryption(senha)))
    return str(arq)


def test_certificado_le_cnpj_e_validade(tmp_path):
    info = ler_certificado(_pfx(tmp_path, "EMPRESA TESTE LTDA:37357501000130"), "1234")
    assert info.cnpj == "37357501000130"
    assert info.cnpj_formatado == "37.357.501/0001-30"
    assert info.dias_restantes > 300


def test_certificado_aceita_cnpj_alfanumerico(tmp_path):
    info = ler_certificado(_pfx(tmp_path, "EMPRESA NOVA:12ABC34501DE35"), "1234")
    assert info.cnpj == "12ABC34501DE35"


def test_certificado_senha_errada(tmp_path):
    with pytest.raises(CertificadoError):
        ler_certificado(_pfx(tmp_path, "X:37357501000130"), "errada")
