import base64
import json
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from baixa_xml import manifestacao as m
from baixa_xml import portaldanfe as pd
from baixa_xml import storage
from baixa_xml.downloader import baixar
from baixa_xml.portaldanfe import MockPortalClient, PortalDanfeClient, Resposta, baixar_pelo_portal, interpretar
from baixa_xml.sefaz import MockClient

CH = [f"3326111122233300018155001{i:09d}1{i:08d}0" for i in (3, 6, 9)]
NAO = "3326111122233300018155001" + f"{99:09d}1{99:08d}0"   # chave que o servidor de teste diz não existir


def xml_da(chave: str) -> bytes:
    return (f'<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00"><NFe><infNFe Id="NFe{chave}">'
            f"</infNFe></NFe><protNFe><infProt><chNFe>{chave}</chNFe></infProt></protNFe></nfeProc>").encode()


def ok(chave):
    return Resposta(True, xml_da(chave), http=200)


def erro(codigo, http, espera=None, msg=""):
    return Resposta(False, codigo=codigo, http=http, mensagem=msg, espera=espera)


class Roteirizado:
    """Cliente falso: devolve respostas na ordem combinada; 'ok' vira o XML da chave pedida."""
    def __init__(self, *roteiro):
        self.roteiro, self.pedidas = list(roteiro), []

    def consultar(self, chave):
        self.pedidas.append(chave)
        r = self.roteiro.pop(0) if self.roteiro else "ok"
        return ok(chave) if r == "ok" else r


def rodar(client, chaves, pasta, **kw):
    esperas = []
    r = baixar_pelo_portal(client, chaves, pasta, pausa=0, esperar=lambda s: esperas.append(s), **kw)
    return r, esperas


# ---------- interpretação da resposta ----------
def test_interpreta_200_xml_puro_e_json_base64():
    assert interpretar(200, {}, b"<nfeProc/>").xml == b"<nfeProc/>"
    corpo = json.dumps({"status": "ok", "xml_base64": base64.b64encode(b"<nfeProc/>").decode()}).encode()
    assert interpretar(200, {}, corpo).xml == b"<nfeProc/>"
    assert interpretar(200, {}, b"lixo").codigo == "resposta_invalida"


def test_interpreta_erros_pelo_cabecalho_e_pelo_json():
    r = interpretar(429, {"X-Error-Code": "limite_minuto", "Retry-After": "42"}, b'{"message":"calma"}')
    assert (r.codigo, r.http, r.espera, r.mensagem) == ("limite_minuto", 429, 42.0, "calma")
    r = interpretar(400, {}, b'{"error":"data_fora_da_janela","message":"mais de 3 meses"}')
    assert r.codigo == "data_fora_da_janela" and r.espera is None
    assert interpretar(503, {}, b"").codigo == "http_503"


# ---------- laço com cooldown ----------
def test_cooldown_de_1_minuto_e_continua_ate_acabar(tmp_path):
    c = Roteirizado("ok", erro("limite_minuto", 429), "ok", erro("limite_minuto", 429), erro("limite_minuto", 429), "ok")
    r, esperas = rodar(c, CH, tmp_path)
    assert r.ok and r.baixadas == CH and r.esperas == 3 and esperas == [60.0, 60.0, 60.0]
    assert [p.name for p in sorted(tmp_path.glob("*.xml"))] == sorted(f"{x}-nfe.xml" for x in CH)
    assert c.pedidas.count(CH[1]) == 2 and c.pedidas.count(CH[2]) == 3  # a chave recusada é repetida, não pulada


def test_respeita_retry_after_maior_que_1_minuto(tmp_path):
    r, esperas = rodar(Roteirizado(erro("limite_minuto", 429, espera=120)), CH[:1], tmp_path)
    assert r.ok and esperas == [120.0]


def test_falhas_definitivas_nao_travam_nem_esperam(tmp_path):
    c = Roteirizado(erro("nao_encontrada", 404, msg="x"), erro("data_fora_da_janela", 400), "ok")
    r, esperas = rodar(c, CH, tmp_path)
    assert r.ok and r.baixadas == [CH[2]] and set(r.falhas) == set(CH[:2]) and esperas == []
    assert r.falhas[CH[1]].startswith("data_fora_da_janela")


def test_cota_do_ip_para_tudo_sem_ficar_em_laco(tmp_path):
    r, esperas = rodar(Roteirizado("ok", erro("cota_404_ip", 429)), CH, tmp_path)
    assert not r.ok and r.baixadas == [CH[0]] and r.restantes == CH[1:] and esperas == []
    assert "amanhã" in r.mensagem


def test_cota_do_cnpj_so_pula_aquela_nota(tmp_path):
    r, esperas = rodar(Roteirizado(erro("cota_cnpj", 429), "ok", "ok"), CH, tmp_path)
    assert r.ok and r.baixadas == CH[1:] and CH[0] in r.falhas and esperas == []


def test_chave_de_api_invalida_e_fatal(tmp_path):
    r, _ = rodar(Roteirizado(erro("chave_api_invalida", 401, msg="x")), CH, tmp_path)
    assert not r.ok and r.restantes == CH and "chave_api_invalida" in r.mensagem


def test_servico_fora_tenta_3_vezes_e_desiste(tmp_path):
    c = Roteirizado(*[erro("servico_indisponivel", 503)] * 3, "ok", "ok")
    r, esperas = rodar(c, CH, tmp_path)
    assert r.ok and CH[0] in r.falhas and r.baixadas == CH[1:] and esperas == [60.0, 60.0]


def test_limite_sem_fim_nao_vira_laco_infinito(tmp_path):
    r, esperas = rodar(Roteirizado(*[erro("limite_minuto", 429)] * 50), CH, tmp_path, max_limites_seguidos=4)
    assert not r.ok and len(esperas) == 4 and r.restantes == CH


def test_cancelar_durante_o_cooldown(tmp_path):
    cancel = threading.Event()
    r = baixar_pelo_portal(Roteirizado(erro("limite_minuto", 429)), CH, tmp_path, pausa=0, cancel=cancel,
                           esperar=lambda s: cancel.set())
    assert r.cancelado and not r.ok and r.restantes == CH


def test_xml_de_outra_nota_e_recusado_e_ja_existentes_sao_pulados(tmp_path):
    (tmp_path / f"{CH[0]}-nfe.xml").write_text("<x/>")

    class Trocado:
        def consultar(self, chave):
            return ok(CH[0])  # devolve sempre o XML de outra chave

    r, _ = rodar(Trocado(), CH, tmp_path)
    assert r.ja_existiam == [CH[0]] and r.baixadas == [] and set(r.falhas) == set(CH[1:])
    assert "outra nota" in r.falhas[CH[1]]
    assert not list(tmp_path.glob("*.tmp"))


# ---------- cliente HTTP de verdade, contra um servidor local que imita o contrato ----------
@pytest.fixture
def servidor():
    estado = {"pedidos": [], "limitar_primeira": True}

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            corpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            estado["pedidos"].append((corpo, self.headers.get("X-Api-Key"), self.headers.get("Content-Type")))
            chave = corpo["chave"]
            if estado["limitar_primeira"]:
                estado["limitar_primeira"] = False
                dados, status, extra = b'{"error":"limite_minuto","message":"60/min"}', 429, {"X-Error-Code": "limite_minuto", "Retry-After": "0"}
            elif chave == NAO:
                dados, status, extra = b'{"error":"nao_encontrada","message":"nao"}', 404, {"X-Error-Code": "nao_encontrada"}
            else:
                dados, status, extra = xml_da(chave), 200, {}
            self.send_response(status)
            self.send_header("Content-Type", "application/xml" if status == 200 else "application/json")
            for k, v in extra.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(dados)))
            self.end_headers()
            self.wfile.write(dados)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/api/v1/consulta", estado
    srv.shutdown()


def test_cliente_http_real_com_429_e_depois_200(servidor, tmp_path):
    url, estado = servidor
    cliente = PortalDanfeClient(api_key="MINHA_CHAVE", url=url, timeout=5)
    r = baixar_pelo_portal(cliente, CH[:2], tmp_path, espera=0.05, pausa=0)   # espera real, mas curta
    assert r.ok and r.esperas == 1 and r.baixadas == CH[:2]
    corpo, chave_api, tipo = estado["pedidos"][0]
    assert corpo == {"chave": CH[0], "format": "xml"} and chave_api == "MINHA_CHAVE" and tipo == "application/json"
    assert (tmp_path / f"{CH[0]}-nfe.xml").read_bytes() == xml_da(CH[0])   # bytes originais, sem alterar


def test_cliente_http_sem_chave_nao_envia_cabecalho_e_trata_404(servidor, tmp_path):
    url, estado = servidor
    estado["limitar_primeira"] = False
    r = baixar_pelo_portal(PortalDanfeClient(url=url, timeout=5), [CH[0], NAO], tmp_path, pausa=0)
    assert estado["pedidos"][0][1] is None
    assert r.baixadas == [CH[0]] and list(r.falhas) == [NAO] and r.falhas[NAO].startswith("nao_encontrada")


def test_cliente_sem_rede_vira_resposta_de_erro():
    r = PortalDanfeClient(url="http://127.0.0.1:9/x", timeout=1).consultar(CH[0])
    assert not r.ok and r.codigo == "rede"


# ---------- fluxo completo na demonstração: baixar -> manifestar (596) -> Portal Danfe ----------
def test_fluxo_596_vai_para_o_portal(tmp_path):
    mock = MockClient(prazo_10_dias=True)
    r1 = baixar(mock, tmp_path, "0", date(2026, 10, 1), date(2026, 10, 31))
    man = m.manifestar_ciencia(m.MockManifestador(mock), r1.chaves_resumo, pausa=0)
    assert man.fora_prazo and set(man.fora_prazo) <= set(man.rejeitadas)
    assert len(man.registradas) + len(man.fora_prazo) == len(r1.chaves_resumo)

    por = baixar_pelo_portal(MockPortalClient(mock, limite=3), man.fora_prazo, tmp_path, pausa=0,
                             esperar=lambda s: None)
    assert por.ok and sorted(por.baixadas) == sorted(man.fora_prazo) and por.esperas >= 2
    r2 = baixar(mock, tmp_path, r1.ult_nsu, date(2026, 10, 1), date(2026, 10, 31))   # o resto chega pela SEFAZ
    assert len(list(tmp_path.glob("*-nfe.xml"))) == r1.salvos + len(man.registradas) + len(man.fora_prazo)
    assert r2.ok


def test_fora_prazo_persiste_sem_duplicar(tmp_path, monkeypatch):
    monkeypatch.setenv("BAIXAXML_HOME", str(tmp_path))
    cfg = storage.carregar()
    cfg.add_fora_prazo("37357501000130", 1, CH[:2])
    cfg.add_fora_prazo("37357501000130", 1, CH[:1])
    cfg.portaldanfe_api_key = "abc"
    storage.salvar(cfg)
    cfg = storage.carregar()
    assert cfg.get_fora_prazo("37357501000130", 1) == CH[:2] and cfg.portaldanfe_api_key == "abc"
    cfg.remove_fora_prazo("37357501000130", 1, CH[:2])
    assert cfg.get_fora_prazo("37357501000130", 1) == [] and "37357501000130-1" not in cfg.fora_prazo
