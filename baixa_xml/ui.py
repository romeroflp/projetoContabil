"""Interface (tkinter + ttkbootstrap) em tema escuro.
Toda a lógica pesada fica em downloader.py, sefaz.py e manifestacao.py; aqui só tela e eventos."""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from datetime import date, datetime, timedelta
from importlib.metadata import PackageNotFoundError, version
from tkinter import filedialog

import ttkbootstrap as ttk

from . import dialogos, storage, tema
from .certificado import CertificadoError, CertInfo, ler_certificado
from .downloader import Resultado, baixar
from .manifestacao import (TP_EVENTO_CIENCIA, TP_EVENTO_CONFIRMACAO, ManifestadorPfx, ManifestadorWindows,
                           MockManifestador, ResultadoManifestacao, manifestar_ciencia)
from .portaldanfe import MockPortalClient, PortalDanfeClient, ResultadoPortal, baixar_pelo_portal
from .sefaz import NSU_ZERO, UF_CODIGO, DistDFeClient, MockClient
from .windows_store import IS_WINDOWS, DistDFeWindowsClient, listar_certificados_windows

FMT = "%d/%m/%Y"
AMBIENTES = {"Produção": 1, "Homologação": 2}
COR_ESTADO = {"normal": tema.TEXTO, "mudo": tema.MUDO, "ok": tema.SUCESSO, "aviso": tema.AVISO, "erro": tema.PERIGO}
F = tema.FONTE


def _ttkb_2() -> bool:
    try:
        return int(version("ttkbootstrap").split(".")[0]) >= 2
    except (PackageNotFoundError, ValueError):
        return False


def campo_data(pai: tk.Misc, data: date) -> ttk.DateEntry:
    """DateEntry compatível com o ttkbootstrap 1.x (dateformat/startdate) e o 2.x (date_format/start_date)."""
    if _ttkb_2():
        return ttk.DateEntry(pai, date_format=FMT, start_date=data, width=12)
    return ttk.DateEntry(pai, dateformat=FMT, startdate=data, width=12)


def abrir_pasta(caminho: str) -> None:
    if sys.platform.startswith("win"):
        os.startfile(caminho)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", caminho])
    else:
        subprocess.Popen(["xdg-open", caminho])


def mes_anterior() -> tuple[date, date]:
    primeiro_deste = date.today().replace(day=1)
    ultimo = primeiro_deste - timedelta(days=1)
    return ultimo.replace(day=1), ultimo


class App:
    def __init__(self, listar=None, is_windows: bool | None = None) -> None:
        self.cfg = storage.carregar()
        self.listar = listar or listar_certificados_windows
        self.is_windows = IS_WINDOWS if is_windows is None else is_windows
        self.origem = self.cfg.cert_origem  # "windows" ou "pfx"
        self.certs_win: list[CertInfo] = []
        self.cert: CertInfo | None = None
        self.senha = ""
        self.fila: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.rodando = False
        self._mock: MockClient | None = None  # a base simulada precisa persistir entre baixar e manifestar
        self._mostrar_pasta = False
        self._avanc_visivel = False
        self._tipo_manif = TP_EVENTO_CIENCIA  # evento da manifestação em andamento

        self._definir_id_do_app()
        self.root = ttk.Window(title="SR Contabilidade · Download de XML NF-e")  # o tema escuro vem de tema.aplicar
        tema.aplicar(self.root)
        tema.centralizar(self.root)
        self.root.protocol("WM_DELETE_WINDOW", self._fechar)

        self.v_pfx = tk.StringVar(value=self.cfg.pfx_path)
        self.v_pasta = tk.StringVar(value=self.cfg.pasta_xml)
        self.v_uf = tk.StringVar(value=self.cfg.uf)
        self.v_amb = tk.StringVar(value="Produção" if self.cfg.ambiente == 1 else "Homologação")
        self.v_nsu = tk.StringVar(value=NSU_ZERO)
        self.v_demo = tk.BooleanVar(value=False)
        self.v_titulo = tk.StringVar(value="Pronto para baixar")
        self.v_status = tk.StringVar(value="Escolha o certificado, a pasta dos XMLs e o período.")
        self.v_salvos = tk.StringVar(value="–")
        self.v_fora = tk.StringVar(value="–")
        self.v_pend = tk.StringVar(value="0")
        self.v_pd_key = tk.StringVar(value=self.cfg.portaldanfe_api_key)
        self.cooldown_s = 60.0  # espera ao atingir o limite por minuto do Portal Danfe
        self._montar()
        self._atualizar_nsu()
        self._poll_id = self.root.after(100, self._poll)
        self._iniciar_certificados()

    # ---------- janela ----------
    @staticmethod
    def _definir_id_do_app() -> None:
        """No Windows, faz a barra de tarefas mostrar o ícone do app (e não o do Python)."""
        if sys.platform.startswith("win"):
            try:
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SRContabilidade.BaixaXML")
            except Exception:
                pass

    # ---------- layout ----------
    def _montar(self) -> None:
        self._montar_cabecalho()
        corpo = tk.Frame(self.root, bg=tema.BG)
        corpo.pack(fill="both", expand=True, padx=32, pady=(28, 20))
        corpo.columnconfigure(0, minsize=470)
        corpo.columnconfigure(1, weight=1)
        corpo.rowconfigure(0, weight=1)
        esq = tk.Frame(corpo, bg=tema.BG)
        esq.grid(row=0, column=0, sticky="nsew", padx=(0, 28))
        dire = tk.Frame(corpo, bg=tema.BG)
        dire.grid(row=0, column=1, sticky="nsew")
        self._montar_esquerda(esq)
        self._montar_direita(dire)

    def _montar_cabecalho(self) -> None:
        cab = tk.Frame(self.root, bg=tema.NAVY, height=84)
        cab.pack(fill="x")
        cab.pack_propagate(False)
        textos = tk.Frame(cab, bg=tema.NAVY)
        textos.pack(side="left", padx=32)
        tk.Label(textos, text="SR Contabilidade", font=(F, 20, "bold"), bg=tema.NAVY, fg="#FFFFFF").pack(anchor="w")
        tk.Label(textos, text="Download de XML NF-e  ·  Distribuição DF-e do Ambiente Nacional", font=(F, 9),
                 bg=tema.NAVY, fg="#9DB4DD").pack(anchor="w")
        self.chip = tk.Label(cab, font=(F, 8, "bold"), padx=14, pady=5)
        self.chip.pack(side="right", padx=32)
        tk.Frame(self.root, bg=tema.BORDA, height=1).pack(fill="x")

    def _cartao(self, pai: tk.Misc, titulo: str, preencher: bool = False, empacotar: bool = True):
        ext = tk.Frame(pai, bg=tema.SUPERFICIE, highlightbackground=tema.BORDA, highlightcolor=tema.BORDA,
                       highlightthickness=1)
        if empacotar:
            ext.pack(fill="both" if preencher else "x", expand=preencher, pady=(0, 16))
        miolo = tk.Frame(ext, bg=tema.SUPERFICIE)
        miolo.pack(fill="both", expand=True, padx=20, pady=(16, 18))
        tk.Label(miolo, text=titulo.upper(), bg=tema.SUPERFICIE, fg=tema.MUDO, font=(F, 8, "bold"),
                 anchor="w").pack(fill="x", pady=(0, 10))
        conteudo = tk.Frame(miolo, bg=tema.SUPERFICIE)
        conteudo.pack(fill="both", expand=True)
        return ext, conteudo

    @staticmethod
    def _link(pai: tk.Misc, texto: str, comando, bg: str) -> tk.Label:
        """Link de texto (alinhado e sem retângulo de fundo, ao contrário do botão ttk 'link')."""
        l = tk.Label(pai, text=texto, bg=bg, fg=tema.AZUL_CLARO, font=(F, 10), cursor="hand2", anchor="w",
                     takefocus=1)
        l.bind("<Button-1>", lambda e: comando())
        l.bind("<Return>", lambda e: comando())
        l.bind("<space>", lambda e: comando())
        l.bind("<Enter>", lambda e: l.configure(fg="#8DBEFF"))
        l.bind("<Leave>", lambda e: l.configure(fg=tema.AZUL_CLARO))
        return l

    @staticmethod
    def _rotulo(pai: tk.Misc, texto: str) -> tk.Label:
        return tk.Label(pai, text=texto, bg=tema.SUPERFICIE, fg=tema.MUDO, font=(F, 9), anchor="w")

    def _montar_esquerda(self, esq: tk.Frame) -> None:
        # ações ficam no rodapé da coluna
        acoes = tk.Frame(esq, bg=tema.BG)
        acoes.pack(side="bottom", fill="x")
        acoes.columnconfigure(0, weight=1)
        self.b_baixar = ttk.Button(acoes, text="Baixar XML", command=self.iniciar, bootstyle="primary")
        self.b_baixar.grid(row=0, column=0, sticky="ew", ipady=9)
        self.b_cancel = ttk.Button(acoes, text="Cancelar", bootstyle="secondary-outline",
                                   command=self.cancel.set, state="disabled")
        self.b_cancel.grid(row=0, column=1, padx=(10, 0), ipady=9)

        # certificado
        _, c = self._cartao(esq, "Certificado")
        c.columnconfigure(0, weight=1)
        self.cb_cert = ttk.Combobox(c, state="readonly")
        self.cb_cert.grid(row=0, column=0, sticky="ew")
        self.cb_cert.bind("<<ComboboxSelected>>", self._ao_selecionar_cert)
        self.b_atualizar = ttk.Button(c, text="Atualizar", command=self._atualizar_certs,
                                      bootstyle="secondary-outline", width=9)
        self.b_atualizar.grid(row=0, column=1, padx=(10, 0))
        self.l_cert = tk.Label(c, text="Nenhum certificado carregado.", bg=tema.SUPERFICIE, fg=tema.MUDO,
                               anchor="w", justify="left", wraplength=400, font=(F, 9))
        self.l_cert.grid(row=1, column=0, columnspan=2, sticky="w", pady=(10, 0))
        self._link(c, "Usar arquivo .pfx…", self.escolher_certificado, tema.SUPERFICIE).grid(
            row=2, column=0, sticky="w", pady=(8, 0))

        # destino
        _, c = self._cartao(esq, "Pasta dos XMLs")
        c.columnconfigure(0, weight=1)
        ttk.Entry(c, textvariable=self.v_pasta).grid(row=0, column=0, sticky="ew")
        ttk.Button(c, text="Selecionar…", command=self.escolher_pasta, bootstyle="secondary-outline",
                   width=11).grid(row=0, column=1, padx=(10, 0))

        # consulta
        _, c = self._cartao(esq, "Consulta")
        c.columnconfigure((0, 1), weight=1, uniform="campo")
        self._rotulo(c, "UF").grid(row=0, column=0, sticky="w")
        self._rotulo(c, "Ambiente").grid(row=0, column=1, sticky="w", padx=(12, 0))
        ttk.Combobox(c, textvariable=self.v_uf, values=sorted(UF_CODIGO), state="readonly").grid(
            row=1, column=0, sticky="ew", pady=(4, 12))
        cb_amb = ttk.Combobox(c, textvariable=self.v_amb, values=list(AMBIENTES), state="readonly")
        cb_amb.grid(row=1, column=1, sticky="ew", padx=(12, 0), pady=(4, 12))
        cb_amb.bind("<<ComboboxSelected>>", lambda e: self._atualizar_nsu())

        ini, fim = mes_anterior()
        de = datetime.strptime(self.cfg.periodo_de, FMT).date() if self.cfg.periodo_de else ini
        ate = datetime.strptime(self.cfg.periodo_ate, FMT).date() if self.cfg.periodo_ate else fim
        self._rotulo(c, "Período inicial").grid(row=2, column=0, sticky="w")
        self._rotulo(c, "Período final").grid(row=2, column=1, sticky="w", padx=(12, 0))
        self.d_de = campo_data(c, de)
        self.d_de.grid(row=3, column=0, sticky="w", pady=(4, 0))
        self.d_ate = campo_data(c, ate)
        self.d_ate.grid(row=3, column=1, sticky="w", padx=(12, 0), pady=(4, 0))

    def _montar_direita(self, dire: tk.Frame) -> None:
        _, c = self._cartao(dire, "Atividade", preencher=True)
        c.columnconfigure(0, weight=1)
        c.rowconfigure(7, weight=1)

        self.l_titulo = tk.Label(c, textvariable=self.v_titulo, bg=tema.SUPERFICIE, fg=tema.TEXTO,
                                 font=(F, 18, "bold"), anchor="w")
        self.l_titulo.grid(row=0, column=0, sticky="ew")
        self.l_status = tk.Label(c, textvariable=self.v_status, bg=tema.SUPERFICIE, fg=tema.MUDO, anchor="nw",
                                 justify="left", wraplength=560, font=(F, 10))
        self.l_status.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        c.bind("<Configure>", lambda e: self.l_status.configure(wraplength=max(e.width - 10, 240)))

        self.barra = ttk.Progressbar(c, maximum=100, style="sr.Horizontal.TProgressbar")
        self.barra.grid(row=2, column=0, sticky="ew", pady=18)

        estat = tk.Frame(c, bg=tema.SUPERFICIE)
        estat.grid(row=3, column=0, sticky="ew")
        for i, (var, legenda) in enumerate(((self.v_salvos, "XML salvos"), (self.v_fora, "Fora do período"),
                                            (self.v_pend, "Aguardam ciência"))):
            estat.columnconfigure(i, weight=1, uniform="estat")
            t = tk.Frame(estat, bg=tema.INPUT, highlightbackground=tema.BORDA, highlightthickness=1)
            t.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 10, 0))
            tk.Label(t, textvariable=var, bg=tema.INPUT, fg="#FFFFFF", font=(F, 22, "bold"), anchor="w").pack(
                fill="x", padx=14, pady=(12, 0))
            tk.Label(t, text=legenda, bg=tema.INPUT, fg=tema.MUDO, font=(F, 9), anchor="w").pack(
                fill="x", padx=14, pady=(0, 12))

        self.f_acoes = tk.Frame(c, bg=tema.SUPERFICIE)
        self.b_abrir = self._link(self.f_acoes, "Abrir pasta", lambda: abrir_pasta(self.v_pasta.get()),
                                  tema.SUPERFICIE)
        self.b_manif = ttk.Button(self.f_acoes, text="Manifestar ciência", bootstyle="info-outline",
                                  command=self.manifestar)
        self.b_portal = ttk.Button(self.f_acoes, text="Baixar fora do prazo", bootstyle="info-outline",
                                   command=self.baixar_fora_prazo)
        self.b_confirmar = ttk.Button(self.f_acoes, text="Confirmar operação", bootstyle="info-outline",
                                      command=self.confirmar_operacao)

        # avançado (recolhido): NSU, pendentes e modo demonstração
        self.f_avanc = tk.Frame(c, bg=tema.SUPERFICIE)
        tk.Frame(self.f_avanc, bg=tema.BORDA, height=1).grid(row=0, column=0, columnspan=4, sticky="ew",
                                                              pady=(0, 14))
        self._rotulo(self.f_avanc, "Último NSU").grid(row=1, column=0, sticky="w")
        ttk.Entry(self.f_avanc, textvariable=self.v_nsu, width=16).grid(row=1, column=1, padx=10)
        ttk.Button(self.f_avanc, text="Zerar", bootstyle="secondary-outline", width=7,
                   command=lambda: self.v_nsu.set(NSU_ZERO)).grid(row=1, column=2)
        self.f_avanc.columnconfigure(3, weight=1)
        ttk.Checkbutton(self.f_avanc, text="Modo demonstração (dados simulados)", variable=self.v_demo,
                        command=self._atualizar_nsu, bootstyle="round-toggle").grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(14, 0))
        ttk.Button(self.f_avanc, text="Limpar pendentes", bootstyle="secondary-outline",
                   command=self._limpar_pendentes).grid(row=2, column=3, sticky="e", pady=(14, 0))
        self._rotulo(self.f_avanc, "Chave API Portal Danfe (opcional)").grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(14, 0))
        ttk.Entry(self.f_avanc, textvariable=self.v_pd_key, show="•", width=24).grid(
            row=3, column=2, columnspan=2, sticky="ew", padx=(10, 0), pady=(14, 0))

        titulo_log = tk.Frame(c, bg=tema.SUPERFICIE)
        titulo_log.grid(row=6, column=0, sticky="ew", pady=(20, 6))
        tk.Label(titulo_log, text="REGISTRO", bg=tema.SUPERFICIE, fg=tema.MUDO, font=(F, 8, "bold"),
                 anchor="w").pack(side="left")
        self.b_avanc = self._link(titulo_log, "Avançado ▸", self._toggle_avancado, tema.SUPERFICIE)
        self.b_avanc.configure(font=(F, 9))
        self.b_avanc.pack(side="right")
        caixa = tk.Frame(c, bg=tema.INPUT, highlightbackground=tema.BORDA, highlightthickness=1)
        caixa.grid(row=7, column=0, sticky="nsew")
        self.log = tk.Text(caixa, state="disabled", wrap="word", height=5, bg=tema.INPUT, fg="#B9C7E4",
                           relief="flat", borderwidth=0, highlightthickness=0, font=("Consolas", 9), padx=12,
                           pady=10, insertbackground=tema.TEXTO, selectbackground=tema.AZUL)
        sb = ttk.Scrollbar(caixa, command=self.log.yview, bootstyle="secondary-round")

        def rolar(lo, hi):  # a barra só aparece quando há o que rolar
            sb.set(lo, hi)
            sb.grid_remove() if float(lo) <= 0 and float(hi) >= 1 else sb.grid()

        self.log.configure(yscrollcommand=rolar)
        caixa.columnconfigure(0, weight=1)
        caixa.rowconfigure(0, weight=1)
        self.log.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")

    def _toggle_avancado(self) -> None:
        self._avanc_visivel = not self._avanc_visivel
        if self._avanc_visivel:
            self.f_avanc.grid(row=5, column=0, sticky="ew", pady=(18, 0))
        else:
            self.f_avanc.grid_remove()
        self.b_avanc.configure(text="Avançado " + ("▾" if self._avanc_visivel else "▸"))

    # ---------- estado visual ----------
    def _definir_status(self, titulo: str, detalhe: str, estado: str = "normal") -> None:
        self.v_titulo.set(titulo)
        self.v_status.set(detalhe)
        self.l_titulo.configure(fg=COR_ESTADO[estado])

    def _msg_cert(self, texto: str, estado: str = "mudo") -> None:
        self.l_cert.configure(text=texto, fg=COR_ESTADO[estado])

    def _atualizar_chip(self) -> None:
        if self.v_demo.get():
            texto, bg, fg = "DEMONSTRAÇÃO", tema.BORDA, tema.TEXTO
        elif self.v_amb.get() == "Homologação":
            texto, bg, fg = "HOMOLOGAÇÃO", tema.AVISO, "#1A1200"
        else:
            texto, bg, fg = "PRODUÇÃO", tema.AZUL, "#FFFFFF"
        self.chip.configure(text=texto, bg=bg, fg=fg)

    def _escrever_log(self, msg: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", f"{datetime.now():%H:%M:%S}  {msg}\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _chave_nsu(self) -> tuple[str, int]:
        cnpj = "DEMO" if self.v_demo.get() else (self.cert.cnpj if self.cert else "")
        return cnpj, AMBIENTES[self.v_amb.get()]

    def _atualizar_nsu(self) -> None:
        cnpj, amb = self._chave_nsu()
        self.v_nsu.set(self.cfg.get_nsu(cnpj, amb) if cnpj else NSU_ZERO)
        self._atualizar_chip()
        self._atualizar_acoes()

    # ---------- pendentes de ciência da operação ----------
    def _pendentes(self) -> list[str]:
        cnpj, amb = self._chave_nsu()
        return self.cfg.get_pendentes(cnpj, amb) if cnpj else []

    def _fora_prazo(self) -> list[str]:
        cnpj, amb = self._chave_nsu()
        return self.cfg.get_fora_prazo(cnpj, amb) if cnpj else []

    def _atualizar_acoes(self) -> None:
        n, nfp = len(self._pendentes()), len(self._fora_prazo())
        self.v_pend.set(str(n))
        for botao in (self.b_abrir, self.b_manif, self.b_portal, self.b_confirmar):
            botao.grid_remove()
        estado = "disabled" if self.rodando else "normal"
        # duas linhas, para caber na coluna: ciência e pasta em cima; Portal Danfe e confirmação embaixo
        if n:
            self.b_manif.configure(text=f"Manifestar ciência ({n})", state=estado)
            self.b_manif.grid(row=0, column=0, sticky="w", padx=(0, 14), pady=(0, 8))
        if self._mostrar_pasta:
            self.b_abrir.grid(row=0, column=1, sticky="w", pady=(0, 8))
        if nfp:
            self.b_portal.configure(text=f"Baixar fora do prazo ({nfp})", state=estado)
            self.b_portal.grid(row=1, column=0, sticky="w", padx=(0, 14))
            self.b_confirmar.configure(text=f"Confirmar operação ({nfp})", state=estado)
            self.b_confirmar.grid(row=1, column=1, sticky="w")
        if self._mostrar_pasta or n or nfp:
            self.f_acoes.grid(row=4, column=0, sticky="w", pady=(16, 0))
        else:
            self.f_acoes.grid_remove()

    def _limpar_pendentes(self) -> None:
        cnpj, amb = self._chave_nsu()
        n, nfp = len(self._pendentes()), len(self._fora_prazo())
        if not (n or nfp) or not dialogos.confirmar(
                self.root, "Limpar pendentes",
                f"Esquecer {n} notas que aguardam ciência e {nfp} que aguardam o Portal Danfe? "
                "Nada é enviado a ninguém.", rotulo_ok="Limpar"):
            return
        self.cfg.remove_pendentes(cnpj, amb, self._pendentes())
        self.cfg.remove_fora_prazo(cnpj, amb, self._fora_prazo())
        storage.salvar(self.cfg)
        self._atualizar_acoes()

    # ---------- certificado ----------
    def escolher_certificado(self) -> None:
        caminho = filedialog.askopenfilename(title="Certificado digital A1",
                                             filetypes=[("Certificado A1", "*.pfx *.p12"), ("Todos", "*.*")])
        if caminho:
            self._carregar_certificado(caminho)

    def _carregar_certificado(self, caminho: str) -> bool:
        senha = dialogos.pedir_senha(self.root, "Senha do certificado",
                                     f"Digite a senha do arquivo {os.path.basename(caminho)}. Ela não é gravada em disco.")
        if senha is None:
            return False
        try:
            info = ler_certificado(caminho, senha)
        except CertificadoError as e:
            dialogos.erro(self.root, "Certificado", str(e))
            return False
        self.cert, self.senha, self.origem = info, senha, "pfx"
        self.v_pfx.set(caminho)
        self.cb_cert.set(f"Arquivo: {os.path.basename(caminho)}")
        self._mostrar_cert(info)
        self._atualizar_nsu()
        return True

    def _mostrar_cert(self, info: CertInfo) -> None:
        dias = info.dias_restantes
        estado = "erro" if dias < 0 else "aviso" if dias < 30 else "ok"
        sufixo = "VENCIDO" if dias < 0 else f"vence em {dias} dias"
        self._msg_cert(f"{info.nome} · CNPJ {info.cnpj_formatado} · válido até {info.validade:%d/%m/%Y} ({sufixo})",
                       estado)

    def _iniciar_certificados(self) -> None:
        if self.is_windows:
            self._atualizar_certs()
            return
        self.b_atualizar.configure(state="disabled")
        self._msg_cert("Certificados do Windows só aparecem no Windows. Use um arquivo .pfx ou o modo demonstração.")
        if self.origem == "pfx" and self.v_pfx.get():
            self.cb_cert.set(f"Arquivo: {os.path.basename(self.v_pfx.get())}")

    def _atualizar_certs(self) -> None:
        self.b_atualizar.configure(state="disabled")
        self._msg_cert("Lendo certificados do Windows…")

        def trabalho() -> None:
            try:
                self.fila.put(("certs", self.listar(), None))
            except CertificadoError as e:
                self.fila.put(("certs", [], str(e)))

        threading.Thread(target=trabalho, daemon=True).start()

    def _aplicar_lista(self, lista: list[CertInfo], erro: str | None) -> None:
        self.b_atualizar.configure(state="normal")
        if erro:
            self._msg_cert(erro, "erro")
            return
        self.certs_win = lista
        rotulos = [f"{c.nome}:{c.cnpj}" for c in lista]
        self.cb_cert.configure(values=[r + (f"  (até {c.validade:%d/%m/%Y})" if rotulos.count(r) > 1 else "")
                                       for r, c in zip(rotulos, lista)])
        if not lista:
            self._msg_cert("Nenhum certificado e-CNPJ com chave privada encontrado no Windows.", "aviso")
            return
        if self.origem == "pfx" and self.v_pfx.get():
            self.cb_cert.set(f"Arquivo: {os.path.basename(self.v_pfx.get())}")
            if not self.cert:
                self._msg_cert("Arquivo .pfx: a senha será pedida ao baixar.")
            return  # o usuário está usando um .pfx; não troca por baixo
        for i, c in enumerate(lista):
            if c.thumbprint == self.cfg.cert_thumbprint or len(lista) == 1:
                self.cb_cert.current(i)
                self._selecionar_win(c)
                return
        self.cb_cert.set("")
        self._msg_cert("Escolha o certificado na lista.")

    def _ao_selecionar_cert(self, _evt=None) -> None:
        i = self.cb_cert.current()
        if 0 <= i < len(self.certs_win):
            self._selecionar_win(self.certs_win[i])

    def _selecionar_win(self, info: CertInfo) -> None:
        self.cert, self.senha, self.origem = info, "", "windows"
        self.cfg.cert_thumbprint = info.thumbprint
        self._mostrar_cert(info)
        self._atualizar_nsu()

    def _garantir_cert(self, demo: bool) -> bool:
        if demo or self.cert:
            return True
        if self.origem == "pfx" and self.v_pfx.get():
            return self._carregar_certificado(self.v_pfx.get())
        dialogos.aviso(self.root, "Certificado", "Escolha um certificado na lista (ou um arquivo .pfx).")
        return False

    # ---------- formulário ----------
    def escolher_pasta(self) -> None:
        p = filedialog.askdirectory(title="Pasta dos XMLs", initialdir=self.v_pasta.get() or None)
        if p:
            self.v_pasta.set(p)

    def _ler_periodo(self) -> tuple[date, date] | None:
        try:
            de = datetime.strptime(self.d_de.entry.get(), FMT).date()
            ate = datetime.strptime(self.d_ate.entry.get(), FMT).date()
        except ValueError:
            dialogos.aviso(self.root, "Período", "Datas inválidas. Use o formato dd/mm/aaaa.")
            return None
        if de > ate:
            dialogos.aviso(self.root, "Período", "A data inicial é maior que a final.")
            return None
        return de, ate

    def _form_para_cfg(self) -> None:
        self.cfg.pfx_path = self.v_pfx.get()
        self.cfg.cert_origem = self.origem
        self.cfg.pasta_xml = self.v_pasta.get()
        self.cfg.uf = self.v_uf.get()
        self.cfg.ambiente = AMBIENTES[self.v_amb.get()]
        self.cfg.periodo_de = self.d_de.entry.get()
        self.cfg.periodo_ate = self.d_ate.entry.get()
        self.cfg.portaldanfe_api_key = self.v_pd_key.get().strip()
        storage.salvar(self.cfg)

    def _bloquear(self, ocupado: bool) -> None:
        self.rodando = ocupado
        self.b_baixar.configure(state="disabled" if ocupado else "normal")
        self.b_cancel.configure(state="normal" if ocupado else "disabled")

    # ---------- download ----------
    def iniciar(self) -> None:
        if self.rodando:
            return
        if not self.v_pasta.get():
            dialogos.aviso(self.root, "Pasta dos XMLs", "Escolha a pasta onde os XMLs serão salvos.")
            return
        periodo = self._ler_periodo()
        if not periodo:
            return
        demo = self.v_demo.get()
        if not self._garantir_cert(demo):
            return
        nsu = self.v_nsu.get().strip()
        if not nsu.isdigit():
            dialogos.aviso(self.root, "NSU", "O NSU deve conter só números.")
            return
        self._form_para_cfg()
        cnpj, amb = self._chave_nsu()
        if demo:
            self._mock = self._mock or MockClient(atraso=0.5, prazo_10_dias=True)
            client = self._mock
        elif self.origem == "windows":
            client = DistDFeWindowsClient(self.cert.thumbprint, cnpj, self.v_uf.get(), amb)
        else:
            client = DistDFeClient(self.v_pfx.get(), self.senha, cnpj, self.v_uf.get(), amb,
                                   verify=self.cfg.verify_ssl)
        self.cancel.clear()
        self._bloquear(True)
        self._mostrar_pasta = False
        self._atualizar_acoes()
        self.barra.configure(value=0)
        self.v_salvos.set("–")
        self.v_fora.set("–")
        self._definir_status("Baixando…", "Consultando o Ambiente Nacional. Isso pode levar alguns minutos.")
        self._escrever_log(f"Início: {periodo[0]:%d/%m/%Y} a {periodo[1]:%d/%m/%Y}, NSU {nsu.zfill(15)}"
                           + (" (demonstração)" if demo else ""))

        pasta = self.v_pasta.get()  # ler aqui: o tkinter não pode ser acessado de dentro da thread

        def trabalho() -> None:
            r = baixar(client, pasta, nsu, periodo[0], periodo[1],
                       on_log=lambda m: self.fila.put(("log", m)),
                       on_progress=lambda a, b: self.fila.put(("prog", a, b)),
                       cancel=self.cancel)
            self.fila.put(("fim", r))

        threading.Thread(target=trabalho, daemon=True).start()

    # ---------- ciência da operação (evento 210210) ----------
    def manifestar(self) -> None:
        """Ciência da Operação (210210) das notas que aguardam ciência."""
        self._manifestar(TP_EVENTO_CIENCIA, self._pendentes())

    def confirmar_operacao(self) -> None:
        """Confirmação da Operação (210200) das notas que a ciência não alcança mais (prazo de 10 dias)."""
        self._manifestar(TP_EVENTO_CONFIRMACAO, self._fora_prazo())

    def _manifestar(self, tipo: str, chaves: list[str]) -> None:
        if self.rodando or not chaves:
            return
        demo = self.v_demo.get()
        if not self._garantir_cert(demo):
            return
        cnpj, amb = self._chave_nsu()
        confirmacao = tipo == TP_EVENTO_CONFIRMACAO
        dono = "a empresa (demonstração)" if demo else f"o CNPJ {self.cert.cnpj_formatado}"
        if confirmacao:
            titulo = "Confirmar a operação (evento 210200)"
            texto = (f"Isto registra na SEFAZ a CONFIRMAÇÃO DA OPERAÇÃO (evento 210200) de {len(chaves)} notas "
                     f"emitidas contra {dono}, no ambiente {self.v_amb.get()}.\n\n"
                     "Diferente da ciência, é uma manifestação conclusiva: declara ao Fisco que a operação "
                     "ocorreu como descrito na nota. Use só se o cliente confirmou essas operações. "
                     "Não pode ser desfeita (a retificação, quando permitida, tem prazo curto).")
            rotulo = "Confirmar operação"
        else:
            titulo = "Manifestar ciência da operação"
            texto = (f"Isto registra na SEFAZ a Ciência da Operação (evento 210210) de {len(chaves)} notas "
                     f"emitidas contra {dono}, no ambiente {self.v_amb.get()}.\n\n"
                     "É um ato fiscal em nome da empresa e não pode ser desfeito.")
            rotulo = "Manifestar"
        if not dialogos.confirmar(self.root, titulo, texto, rotulo_ok=rotulo, foco_no_cancelar=True):
            return
        self._form_para_cfg()
        if demo:
            self._mock = self._mock or MockClient(atraso=0.5, prazo_10_dias=True)
            man = MockManifestador(self._mock, tipo=tipo)
        elif self.origem == "windows":
            man = ManifestadorWindows(self.cert.thumbprint, cnpj, amb, tipo=tipo)
        else:
            man = ManifestadorPfx(self.v_pfx.get(), self.senha, cnpj, amb, verify=self.cfg.verify_ssl, tipo=tipo)
        self._tipo_manif = tipo
        self.cancel.clear()
        self._bloquear(True)
        self._atualizar_acoes()
        self.barra.configure(value=0)
        self._definir_status("Confirmando a operação…" if confirmacao else "Registrando ciência da operação…",
                             f"Enviando {len(chaves)} eventos assinados ao Ambiente Nacional.")
        self._escrever_log(f"{'Confirmação da operação (210200)' if confirmacao else 'Ciência da operação (210210)'}: "
                           f"{len(chaves)} notas ({self.v_amb.get()}" + (", demonstração)" if demo else ")"))

        def trabalho() -> None:
            r = manifestar_ciencia(man, chaves,
                                   on_log=lambda m: self.fila.put(("log", m)),
                                   on_progress=lambda a, b: self.fila.put(("prog", a, b)),
                                   cancel=self.cancel)
            self.fila.put(("fim_manif", r))

        threading.Thread(target=trabalho, daemon=True).start()

    # ---------- retorno da thread ----------
    def _poll(self) -> None:
        try:
            while True:
                item = self.fila.get_nowait()
                if item[0] == "log":
                    self._escrever_log(item[1])
                elif item[0] == "prog":
                    _, a, b = item
                    self.barra.configure(value=(a / b * 100) if b else 0)
                elif item[0] == "certs":
                    self._aplicar_lista(item[1], item[2])
                elif item[0] == "fim":
                    self._finalizar(item[1])
                elif item[0] == "fim_manif":
                    self._finalizar_manifestacao(item[1])
                elif item[0] == "fim_portal":
                    self._finalizar_portal(item[1])
        except queue.Empty:
            pass
        self._poll_id = self.root.after(100, self._poll)

    def _finalizar(self, r: Resultado) -> None:
        self._bloquear(False)
        cnpj, amb = self._chave_nsu()
        if cnpj:
            if r.ok or r.cancelado or r.salvos or r.nsu_zerado:
                self.cfg.set_nsu(cnpj, amb, r.ult_nsu)
            self.cfg.add_pendentes(cnpj, amb, r.chaves_resumo)
            self.cfg.remove_pendentes(cnpj, amb, r.chaves_completas)  # o XML completo já chegou
            storage.salvar(self.cfg)
            self._atualizar_nsu()
        partes = [f"{r.salvos} XML salvos"]
        if r.existentes:
            partes.append(f"{r.existentes} já existiam")
        if r.fora_periodo:
            partes.append(f"{r.fora_periodo} fora do período")
        linhas = [" · ".join(partes)]
        pend = len(self._pendentes())
        if pend:
            linhas.append(f"{pend} notas vieram só como resumo. Clique em “Manifestar ciência” "
                          "para a SEFAZ liberar o XML completo.")
        if r.nsu_zerado:
            linhas.append("O NSU salvo era inválido e foi reiniciado do zero.")
        self.v_salvos.set(str(r.salvos))
        self.v_fora.set(str(r.fora_periodo))
        if r.ok:
            self._definir_status(r.mensagem.rstrip("."), "\n".join(linhas), "ok")
            self.barra.configure(value=100)
        elif r.cancelado:
            self._definir_status("Cancelado", "\n".join(linhas), "aviso")
        else:
            self._definir_status("Não foi possível concluir", f"{r.mensagem}\n" + "\n".join(linhas), "erro")
        self._mostrar_pasta = bool(r.salvos or r.existentes)
        self._atualizar_acoes()
        self._escrever_log(f"Fim: {r.mensagem} | {' · '.join(linhas).replace(chr(10), ' ')}")

    def _finalizar_manifestacao(self, r: ResultadoManifestacao) -> None:
        self._bloquear(False)
        cnpj, amb = self._chave_nsu()
        confirmacao = self._tipo_manif == TP_EVENTO_CONFIRMACAO
        if cnpj and confirmacao:
            if r.registradas:
                self.cfg.remove_fora_prazo(cnpj, amb, r.registradas)   # a SEFAZ vai entregar o XML completo
                storage.salvar(self.cfg)
        elif cnpj and (r.registradas or r.fora_prazo):
            self.cfg.remove_pendentes(cnpj, amb, r.registradas + r.fora_prazo)
            self.cfg.add_fora_prazo(cnpj, amb, r.fora_prazo)  # SEFAZ não aceita mais ciência: Portal Danfe
            storage.salvar(self.cfg)
        fora = [] if confirmacao else r.fora_prazo
        outras = len(r.rejeitadas) - len(fora)
        novas = len(r.registradas) - r.ja_registradas
        rotulo_ok = "Operação confirmada" if confirmacao else "Ciência registrada"
        partes = [f"{rotulo_ok} em {novas} notas"]
        if r.ja_registradas:
            partes.append(f"{r.ja_registradas} já estavam registradas")
        if fora:
            partes.append(f"{len(fora)} fora do prazo de 10 dias (seguem para o Portal Danfe)")
        if outras:
            partes.append(f"{outras} rejeitadas (veja o registro)")
        linhas = [" · ".join(partes)]
        if r.registradas:
            linhas.append("Os XMLs completos podem levar alguns minutos para ficar disponíveis. "
                          "Depois, clique em Baixar XML.")
        detalhe = "\n".join(linhas)
        if r.ok and not outras:
            self._definir_status(rotulo_ok if r.registradas else "Fora do prazo de 10 dias", detalhe, "ok")
            self.barra.configure(value=100)
        elif r.cancelado:
            self._definir_status("Cancelado", detalhe, "aviso")
        elif r.ok or r.registradas or fora:
            self._definir_status("Concluído com rejeições", detalhe, "aviso")
        else:
            self._definir_status("Não foi possível concluir", f"{r.mensagem}\n{detalhe}", "erro")
        self._atualizar_acoes()
        self._escrever_log(f"Fim da manifestação: {r.mensagem} | {' · '.join(linhas).replace(chr(10), ' ')}")
        if fora and not r.cancelado:
            self.root.after(400, self.baixar_fora_prazo)  # encadeia: baixa pelo Portal Danfe

    # ---------- notas fora do prazo: Portal Danfe ----------
    def baixar_fora_prazo(self) -> None:
        if self.rodando:
            return
        cnpj, amb = self._chave_nsu()
        chaves = self._fora_prazo()
        if not chaves:
            return
        if not self.v_pasta.get():
            dialogos.aviso(self.root, "Pasta dos XMLs", "Escolha a pasta onde os XMLs serão salvos.")
            return
        demo = self.v_demo.get()
        self._form_para_cfg()
        if demo:
            self._mock = self._mock or MockClient(atraso=0.5, prazo_10_dias=True)
            client, espera, pausa = MockPortalClient(self._mock), min(self.cooldown_s, 2.0), 0.0
        else:
            client, espera, pausa = PortalDanfeClient(self.cfg.portaldanfe_api_key), self.cooldown_s, 1.0
        self.cancel.clear()
        self._bloquear(True)
        self._atualizar_acoes()
        self.barra.configure(value=0)
        self._definir_status(
            "Baixando fora do prazo…",
            f"Consultando o Portal Danfe ({len(chaves)} notas). Ao atingir o limite por minuto, "
            f"o app espera {espera:.0f} s e continua sozinho.")
        self._escrever_log(f"Portal Danfe: {len(chaves)} notas" + (" (demonstração)" if demo else ""))
        pasta = self.v_pasta.get()  # ler aqui: o tkinter não pode ser acessado de dentro da thread

        def trabalho() -> None:
            r = baixar_pelo_portal(client, chaves, pasta,
                                   on_log=lambda m: self.fila.put(("log", m)),
                                   on_progress=lambda a, b: self.fila.put(("prog", a, b)),
                                   cancel=self.cancel, espera=espera, pausa=pausa)
            self.fila.put(("fim_portal", r))

        threading.Thread(target=trabalho, daemon=True).start()

    def _finalizar_portal(self, r: ResultadoPortal) -> None:
        self._bloquear(False)
        cnpj, amb = self._chave_nsu()
        if cnpj and (r.baixadas or r.ja_existiam):
            self.cfg.remove_fora_prazo(cnpj, amb, r.baixadas + r.ja_existiam)
            storage.salvar(self.cfg)
        partes = [f"{len(r.baixadas)} baixadas pelo Portal Danfe"]
        if r.ja_existiam:
            partes.append(f"{len(r.ja_existiam)} já existiam")
        if r.falhas:
            partes.append(f"{len(r.falhas)} não obtidas (veja o registro)")
        if r.restantes:
            partes.append(f"{len(r.restantes)} ainda pendentes")
        if r.esperas:
            partes.append(f"{r.esperas} esperas por limite")
        linhas = [" · ".join(partes)]
        if r.falhas:
            codigos: dict[str, int] = {}
            for motivo in r.falhas.values():
                cod = motivo.split(":")[0]
                codigos[cod] = codigos.get(cod, 0) + 1
            linhas.append("Motivos: " + ", ".join(f"{n}× {c}" for c, n in sorted(codigos.items())))
        if r.mensagem and r.mensagem != "Concluído." and not r.cancelado:
            linhas.append(r.mensagem)
        detalhe = "\n".join(linhas)
        if r.ok and not r.falhas:
            self._definir_status("Concluído", detalhe, "ok")
            self.barra.configure(value=100)
        elif r.cancelado:
            self._definir_status("Cancelado", detalhe, "aviso")
        elif r.ok:
            self._definir_status("Concluído com pendências", detalhe, "aviso")
            self.barra.configure(value=100)
        else:
            self._definir_status("Interrompido", detalhe, "erro")
        self._mostrar_pasta = self._mostrar_pasta or bool(r.baixadas)
        self._atualizar_acoes()
        self._escrever_log(f"Fim do Portal Danfe: {' · '.join(linhas).replace(chr(10), ' ')}")

    def _fechar(self) -> None:
        try:
            self._form_para_cfg()
        except Exception:
            pass
        self.cancel.set()
        self.root.after_cancel(self._poll_id)
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    App().run()
