"""Fumaça da interface: abre a janela (escondida), roda baixar -> manifestar -> baixar no modo demonstração.
Usa uma única janela para o módulo todo (o ttkbootstrap 1.x não aceita recriar a janela no mesmo processo)."""
import re
import time

import pytest

tk = pytest.importorskip("tkinter")


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    import os

    base = tmp_path_factory.mktemp("ui")
    os.environ["BAIXAXML_HOME"] = str(base / "cfg")
    from baixa_xml import dialogos, ui
    from baixa_xml.sefaz import MockClient

    mp = pytest.MonkeyPatch()
    mp.setattr(dialogos, "confirmar", lambda *a, **k: True)  # sem janela de confirmação
    try:
        a = ui.App(is_windows=False)
    except tk.TclError:
        mp.undo()
        pytest.skip("sem display gráfico")
    a.root.update()
    a.geometria_inicial = a.root.geometry()  # tamanho com que a janela abre
    a.root.withdraw()
    a._mock = MockClient(atraso=0)
    a.pasta_teste = base / "xml"
    a.v_pasta.set(str(a.pasta_teste))
    a.v_demo.set(True)
    a._atualizar_nsu()
    for campo, valor in ((a.d_de, "01/10/2026"), (a.d_ate, "31/10/2026")):
        campo.entry.delete(0, "end")
        campo.entry.insert(0, valor)
    yield a
    a._fechar()
    mp.undo()


def esperar(app, limite=15):
    inicio = time.time()
    while time.time() - inicio < limite:
        app.root.update()
        time.sleep(0.02)
        if not app.rodando and time.time() - inicio > 0.3:
            break
    for _ in range(10):
        app.root.update()


def test_janela_abre_grande_e_escura(app):
    from baixa_xml import tema
    largura, altura = map(int, re.match(r"(\d+)x(\d+)", app.geometria_inicial).groups())
    assert largura >= 980 and altura >= 600
    assert str(app.root.cget("background")).lower() == tema.BG.lower()


def test_fluxo_baixar_manifestar_baixar(app):
    app.iniciar()
    esperar(app)
    assert app.v_titulo.get() == "Concluído"
    assert (app.v_salvos.get(), app.v_fora.get(), app.v_pend.get()) == ("42", "58", "20")
    assert app.f_acoes.winfo_manager() == "grid"          # botão Manifestar ciência disponível

    app.manifestar()
    esperar(app)
    assert app.v_titulo.get() == "Ciência registrada" and app.v_pend.get() == "0"

    app.iniciar()
    esperar(app)
    assert app.v_salvos.get() == "20" and app.v_pend.get() == "0"
    assert len(list(app.pasta_teste.glob("*-nfe.xml"))) == 62


def test_avancado_abre_e_fecha(app):
    antes = app.f_avanc.winfo_manager()
    app._toggle_avancado()
    assert app.f_avanc.winfo_manager() == "grid"
    app._toggle_avancado()
    assert app.f_avanc.winfo_manager() == "" and antes == ""


def test_596_segue_sozinho_para_o_portal_danfe(app):
    """Recusa por prazo na manifestação -> lista 'fora do prazo' -> Portal Danfe (com cooldown) -> XML na pasta."""
    from baixa_xml.sefaz import MockClient

    app._mock = MockClient(atraso=0, prazo_10_dias=True)   # 1 em cada 2 resumos é recusado por prazo (596)
    app.cooldown_s = 0.05                                    # demonstração: cooldown curto
    pasta = app.pasta_teste.parent / "xml_portal"
    app.v_pasta.set(str(pasta))

    app.iniciar()
    esperar(app)
    pendentes = app._pendentes()
    esperadas_fora = [c for c in pendentes if int(c[25:34]) % 6 == 0]
    assert pendentes and esperadas_fora and len(esperadas_fora) < len(pendentes)
    salvos_sefaz = len(list(pasta.glob("*-nfe.xml")))

    app.manifestar()
    fim = time.time() + 20
    while time.time() < fim and app.v_titulo.get() != "Concluído":     # espera a cadeia toda: manifestar -> portal
        app.root.update()
        time.sleep(0.02)
    for _ in range(10):
        app.root.update()

    assert app.v_titulo.get() == "Concluído" and not app.rodando
    assert app._pendentes() == [] and app._fora_prazo() == []                 # nada sobrou nas listas
    baixadas_pelo_portal = len(list(pasta.glob("*-nfe.xml"))) - salvos_sefaz
    assert baixadas_pelo_portal == len(esperadas_fora)
    assert "esperas por limite" in app.v_status.get()                         # o cooldown foi exercitado
