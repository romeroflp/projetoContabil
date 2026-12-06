"""Interface (tkinter + ttkbootstrap). Toda a lógica pesada fica em downloader.py / sefaz.py."""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from datetime import date, datetime, timedelta
from tkinter import filedialog, messagebox, simpledialog

import ttkbootstrap as ttk

from . import storage
from .certificado import CertificadoError, CertInfo, ler_certificado
from .downloader import Resultado, baixar
from .manifestacao import (ManifestadorPfx, ManifestadorWindows, MockManifestador, ResultadoManifestacao,
                           manifestar_ciencia)
from .sefaz import NSU_ZERO, UF_CODIGO, DistDFeClient, MockClient
from .windows_store import IS_WINDOWS, DistDFeWindowsClient, listar_certificados_windows

FMT = "%d/%m/%Y"
AMBIENTES = {"Produção": 1, "Homologação": 2}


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

        self.root = ttk.Window(title="Baixar XML NF-e", themename="flatly", size=(620, 720), minsize=(580, 600))
        self.root.protocol("WM_DELETE_WINDOW", self._fechar)

        self.v_pfx = tk.StringVar(value=self.cfg.pfx_path)
        self.v_pasta = tk.StringVar(value=self.cfg.pasta_xml)
        self.v_uf = tk.StringVar(value=self.cfg.uf)
        self.v_amb = tk.StringVar(value="Produção" if self.cfg.ambiente == 1 else "Homologação")
        self.v_nsu = tk.StringVar(value=NSU_ZERO)
        self.v_demo = tk.BooleanVar(value=False)
        self.v_status = tk.StringVar(value="Pronto para baixar.")
        self._montar()
        self._atualizar_nsu()
        self._poll_id = self.root.after(100, self._poll)
        self._iniciar_certificados()

    # ---------- layout ----------
    def _montar(self) -> None:
        f = ttk.Frame(self.root, padding=24)
        f.pack(fill="both", expand=True)
        f.columnconfigure(1, weight=1)

        ttk.Label(f, text="Baixar XML de NF-e", font=("Segoe UI", 16, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 16))

        ttk.Label(f, text="Certificado").grid(row=1, column=0, sticky="w", pady=6)
        self.cb_cert = ttk.Combobox(f, state="readonly")
        self.cb_cert.grid(row=1, column=1, sticky="ew", padx=8)
        self.cb_cert.bind("<<ComboboxSelected>>", self._ao_selecionar_cert)
        self.b_atualizar = ttk.Button(f, text="Atualizar", command=self._atualizar_certs, bootstyle="secondary-outline")
        self.b_atualizar.grid(row=1, column=2)
        self.l_cert = ttk.Label(f, text="Nenhum certificado carregado.", bootstyle="secondary", wraplength=290)
        self.l_cert.grid(row=2, column=1, sticky="w", padx=8)
        ttk.Button(f, text="Usar arquivo .pfx…", command=self.escolher_certificado, bootstyle="link").grid(
            row=2, column=2, sticky="e")

        ttk.Label(f, text="Pasta dos XMLs").grid(row=3, column=0, sticky="w", pady=(14, 6))
        ttk.Entry(f, textvariable=self.v_pasta).grid(row=3, column=1, sticky="ew", padx=8, pady=(14, 6))
        ttk.Button(f, text="Selecionar…", command=self.escolher_pasta, bootstyle="secondary-outline").grid(row=3, column=2, pady=(14, 6))

        ttk.Label(f, text="UF / Ambiente").grid(row=4, column=0, sticky="w", pady=6)
        linha = ttk.Frame(f)
        linha.grid(row=4, column=1, columnspan=2, sticky="w", padx=8)
        ttk.Combobox(linha, textvariable=self.v_uf, values=sorted(UF_CODIGO), width=5, state="readonly").pack(side="left")
        cb = ttk.Combobox(linha, textvariable=self.v_amb, values=list(AMBIENTES), width=14, state="readonly")
        cb.pack(side="left", padx=8)
        cb.bind("<<ComboboxSelected>>", lambda e: self._atualizar_nsu())

        ini, fim = mes_anterior()
        de = datetime.strptime(self.cfg.periodo_de, FMT).date() if self.cfg.periodo_de else ini
        ate = datetime.strptime(self.cfg.periodo_ate, FMT).date() if self.cfg.periodo_ate else fim
        ttk.Label(f, text="Período").grid(row=5, column=0, sticky="w", pady=6)
        per = ttk.Frame(f)
        per.grid(row=5, column=1, columnspan=2, sticky="w", padx=8)
        self.d_de = ttk.DateEntry(per, dateformat=FMT, startdate=de, width=11)
        self.d_de.pack(side="left")
        ttk.Label(per, text="até").pack(side="left", padx=8)
        self.d_ate = ttk.DateEntry(per, dateformat=FMT, startdate=ate, width=11)
        self.d_ate.pack(side="left")

        # avançado (recolhido)
        self.b_avanc = ttk.Button(f, text="Avançado ▸", bootstyle="link", command=self._toggle_avancado)
        self.b_avanc.grid(row=6, column=0, columnspan=3, sticky="w", pady=(10, 0))
        self.f_avanc = ttk.Frame(f)
        ttk.Label(self.f_avanc, text="Último NSU").grid(row=0, column=0, sticky="w")
        ttk.Entry(self.f_avanc, textvariable=self.v_nsu, width=18).grid(row=0, column=1, padx=8)
        ttk.Button(self.f_avanc, text="Zerar", bootstyle="secondary-outline",
                   command=lambda: self.v_nsu.set(NSU_ZERO)).grid(row=0, column=2)
        ttk.Button(self.f_avanc, text="Limpar pendentes", bootstyle="secondary-outline",
                   command=self._limpar_pendentes).grid(row=0, column=3, padx=(8, 0))
        ttk.Checkbutton(self.f_avanc, text="Modo demonstração", variable=self.v_demo,
                        command=self._atualizar_nsu, bootstyle="round-toggle").grid(
            row=1, column=0, columnspan=4, sticky="w", pady=(8, 0))

        self.f_botoes = ttk.Frame(f)
        self.f_botoes.grid(row=8, column=0, columnspan=3, sticky="ew", pady=(18, 10))
        self.f_botoes.columnconfigure(0, weight=1)
        self.b_baixar = ttk.Button(self.f_botoes, text="Baixar XML", command=self.iniciar, bootstyle="primary")
        self.b_baixar.grid(row=0, column=0, sticky="ew", ipady=6)
        self.b_cancel = ttk.Button(self.f_botoes, text="Cancelar", bootstyle="secondary-outline",
                                   command=self.cancel.set, state="disabled")
        self.b_cancel.grid(row=0, column=1, padx=(8, 0), ipady=6)

        self.barra = ttk.Progressbar(f, maximum=100, bootstyle="success")
        self.barra.grid(row=9, column=0, columnspan=3, sticky="ew")
        self.l_status = ttk.Label(f, textvariable=self.v_status, wraplength=540, justify="left")
        self.l_status.grid(row=10, column=0, columnspan=3, sticky="w", pady=(10, 0))
        self.f_acoes = ttk.Frame(f)
        self.b_abrir = ttk.Button(self.f_acoes, text="Abrir pasta", bootstyle="link",
                                  command=lambda: abrir_pasta(self.v_pasta.get()))
        self.b_manif = ttk.Button(self.f_acoes, text="Manifestar ciência", bootstyle="warning-outline",
                                  command=self.manifestar)

        self.b_log = ttk.Button(f, text="Detalhes ▸", bootstyle="link", command=self._toggle_log)
        self.b_log.grid(row=12, column=0, columnspan=3, sticky="w", pady=(10, 0))
        self.f_log = ttk.Frame(f)
        self.log = tk.Text(self.f_log, height=9, state="disabled", font=("Consolas", 9), wrap="word")
        sb = ttk.Scrollbar(self.f_log, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        self.log.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        f.rowconfigure(13, weight=1)
        self._log_visivel = self._avanc_visivel = False

    def _toggle_avancado(self) -> None:
        self._avanc_visivel = not self._avanc_visivel
        if self._avanc_visivel:
            self.f_avanc.grid(row=7, column=0, columnspan=3, sticky="w", pady=6)
        else:
            self.f_avanc.grid_remove()
        self.b_avanc.configure(text="Avançado " + ("▾" if self._avanc_visivel else "▸"))

    def _toggle_log(self) -> None:
        self._log_visivel = not self._log_visivel
        if self._log_visivel:
            self.f_log.grid(row=13, column=0, columnspan=3, sticky="nsew", pady=6)
        else:
            self.f_log.grid_remove()
        self.b_log.configure(text="Detalhes " + ("▾" if self._log_visivel else "▸"))

    # ---------- ações ----------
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
        self._atualizar_acoes()

    # ---------- pendentes de ciência da operação ----------
    def _pendentes(self) -> list[str]:
        cnpj, amb = self._chave_nsu()
        return self.cfg.get_pendentes(cnpj, amb) if cnpj else []

    def _atualizar_acoes(self) -> None:
        n = len(self._pendentes())
        self.b_abrir.pack_forget()
        self.b_manif.pack_forget()
        if self._mostrar_pasta:
            self.b_abrir.pack(side="left")
        if n:
            self.b_manif.configure(text=f"Manifestar ciência ({n})", state="disabled" if self.rodando else "normal")
            self.b_manif.pack(side="left", padx=12)
        if self._mostrar_pasta or n:
            self.f_acoes.grid(row=11, column=0, columnspan=3, sticky="w", pady=(4, 0))
        else:
            self.f_acoes.grid_remove()

    def _limpar_pendentes(self) -> None:
        cnpj, amb = self._chave_nsu()
        n = len(self._pendentes())
        if not n or not messagebox.askyesno(
                "Limpar pendentes", f"Esquecer as {n} notas que aguardam ciência? Nada é enviado à SEFAZ.",
                parent=self.root):
            return
        self.cfg.remove_pendentes(cnpj, amb, self._pendentes())
        storage.salvar(self.cfg)
        self._atualizar_acoes()

    def escolher_certificado(self) -> None:
        caminho = filedialog.askopenfilename(title="Certificado digital A1",
                                             filetypes=[("Certificado A1", "*.pfx *.p12"), ("Todos", "*.*")])
        if caminho:
            self._carregar_certificado(caminho)

    def _carregar_certificado(self, caminho: str) -> bool:
        senha = simpledialog.askstring("Certificado", "Senha do certificado:", show="*", parent=self.root)
        if senha is None:
            return False
        try:
            info = ler_certificado(caminho, senha)
        except CertificadoError as e:
            messagebox.showerror("Certificado", str(e), parent=self.root)
            return False
        self.cert, self.senha, self.origem = info, senha, "pfx"
        self.v_pfx.set(caminho)
        self.cb_cert.set(f"Arquivo: {os.path.basename(caminho)}")
        self._mostrar_cert(info)
        self._atualizar_nsu()
        return True

    def _mostrar_cert(self, info: CertInfo) -> None:
        dias = info.dias_restantes
        estilo = "danger" if dias < 0 else "warning" if dias < 30 else "success"
        sufixo = "VENCIDO" if dias < 0 else f"vence em {dias} dias"
        self.l_cert.configure(bootstyle=estilo,
                              text=f"{info.nome} · CNPJ {info.cnpj_formatado} · válido até {info.validade:%d/%m/%Y} ({sufixo})")

    # ---------- certificados do Windows ----------
    def _iniciar_certificados(self) -> None:
        if self.is_windows:
            self._atualizar_certs()
            return
        self.b_atualizar.configure(state="disabled")
        self.l_cert.configure(bootstyle="secondary",
                              text="Certificados do Windows só aparecem no Windows. Use um arquivo .pfx ou o modo demonstração.")
        if self.origem == "pfx" and self.v_pfx.get():
            self.cb_cert.set(f"Arquivo: {os.path.basename(self.v_pfx.get())}")

    def _atualizar_certs(self) -> None:
        self.b_atualizar.configure(state="disabled")
        self.l_cert.configure(bootstyle="secondary", text="Lendo certificados do Windows…")

        def trabalho() -> None:
            try:
                self.fila.put(("certs", self.listar(), None))
            except CertificadoError as e:
                self.fila.put(("certs", [], str(e)))

        threading.Thread(target=trabalho, daemon=True).start()

    def _aplicar_lista(self, lista: list[CertInfo], erro: str | None) -> None:
        self.b_atualizar.configure(state="normal")
        if erro:
            self.l_cert.configure(bootstyle="danger", text=erro)
            return
        self.certs_win = lista
        self.cb_cert.configure(values=[f"{c.nome}:{c.cnpj}  (até {c.validade:%d/%m/%Y})" for c in lista])
        if not lista:
            self.l_cert.configure(bootstyle="warning",
                                  text="Nenhum certificado e-CNPJ com chave privada encontrado no Windows.")
            return
        if self.origem == "pfx" and self.v_pfx.get():
            self.cb_cert.set(f"Arquivo: {os.path.basename(self.v_pfx.get())}")
            if not self.cert:
                self.l_cert.configure(bootstyle="secondary", text="Arquivo .pfx: a senha será pedida ao baixar.")
            return  # o usuário está usando um .pfx; não troca por baixo
        for i, c in enumerate(lista):
            if c.thumbprint == self.cfg.cert_thumbprint or len(lista) == 1:
                self.cb_cert.current(i)
                self._selecionar_win(c)
                return
        self.cb_cert.set("")
        self.l_cert.configure(bootstyle="secondary", text="Escolha o certificado na lista.")

    def _ao_selecionar_cert(self, _evt=None) -> None:
        i = self.cb_cert.current()
        if 0 <= i < len(self.certs_win):
            self._selecionar_win(self.certs_win[i])

    def _selecionar_win(self, info: CertInfo) -> None:
        self.cert, self.senha, self.origem = info, "", "windows"
        self.cfg.cert_thumbprint = info.thumbprint
        self._mostrar_cert(info)
        self._atualizar_nsu()

    def escolher_pasta(self) -> None:
        p = filedialog.askdirectory(title="Pasta dos XMLs", initialdir=self.v_pasta.get() or None)
        if p:
            self.v_pasta.set(p)

    def _ler_periodo(self) -> tuple[date, date] | None:
        try:
            de = datetime.strptime(self.d_de.entry.get(), FMT).date()
            ate = datetime.strptime(self.d_ate.entry.get(), FMT).date()
        except ValueError:
            messagebox.showwarning("Período", "Datas inválidas. Use dd/mm/aaaa.", parent=self.root)
            return None
        if de > ate:
            messagebox.showwarning("Período", "A data inicial é maior que a final.", parent=self.root)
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
        storage.salvar(self.cfg)

    def iniciar(self) -> None:
        if self.rodando:
            return
        if not self.v_pasta.get():
            messagebox.showwarning("Pasta", "Escolha a pasta onde os XMLs serão salvos.", parent=self.root)
            return
        periodo = self._ler_periodo()
        if not periodo:
            return
        demo = self.v_demo.get()
        if not self._garantir_cert(demo):
            return
        nsu = self.v_nsu.get().strip()
        if not nsu.isdigit():
            messagebox.showwarning("NSU", "O NSU deve conter só números.", parent=self.root)
            return
        self._form_para_cfg()
        cnpj, amb = self._chave_nsu()
        if demo:
            self._mock = self._mock or MockClient(atraso=0.5)
            client = self._mock
        elif self.origem == "windows":
            client = DistDFeWindowsClient(self.cert.thumbprint, cnpj, self.v_uf.get(), amb)
        else:
            client = DistDFeClient(self.cert_path(), self.senha, cnpj, self.v_uf.get(), amb,
                                   verify=self.cfg.verify_ssl)
        self.cancel.clear()
        self.rodando = True
        self.b_baixar.configure(state="disabled")
        self.b_cancel.configure(state="normal")
        self._mostrar_pasta = False
        self._atualizar_acoes()
        self.barra.configure(value=0)
        self.v_status.set("Baixando…")
        self.l_status.configure(bootstyle="default")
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

    def cert_path(self) -> str:
        return self.v_pfx.get()

    def _garantir_cert(self, demo: bool) -> bool:
        if demo or self.cert:
            return True
        if self.origem == "pfx" and self.v_pfx.get():
            return self._carregar_certificado(self.v_pfx.get())
        messagebox.showwarning("Certificado", "Escolha um certificado na lista (ou um arquivo .pfx).",
                               parent=self.root)
        return False

    # ---------- ciência da operação (evento 210210) ----------
    def manifestar(self) -> None:
        if self.rodando:
            return
        demo = self.v_demo.get()
        if not self._garantir_cert(demo):
            return
        cnpj, amb = self._chave_nsu()
        chaves = self._pendentes()
        if not chaves:
            return
        dono = "a empresa (demonstração)" if demo else f"o CNPJ {self.cert.cnpj_formatado}"
        if not messagebox.askyesno(
                "Manifestar ciência da operação",
                f"Isto registra na SEFAZ a Ciência da Operação (evento 210210) de {len(chaves)} notas "
                f"emitidas contra {dono}, no ambiente {self.v_amb.get()}.\n\n"
                "É um ato fiscal em nome da empresa e não pode ser desfeito.\n\nContinuar?",
                icon="warning", default="no", parent=self.root):
            return
        self._form_para_cfg()
        if demo:
            self._mock = self._mock or MockClient(atraso=0.5)
            man = MockManifestador(self._mock)
        elif self.origem == "windows":
            man = ManifestadorWindows(self.cert.thumbprint, cnpj, amb)
        else:
            man = ManifestadorPfx(self.v_pfx.get(), self.senha, cnpj, amb, verify=self.cfg.verify_ssl)
        self.cancel.clear()
        self.rodando = True
        self.b_baixar.configure(state="disabled")
        self.b_cancel.configure(state="normal")
        self._atualizar_acoes()
        self.barra.configure(value=0)
        self.v_status.set("Registrando ciência da operação…")
        self.l_status.configure(bootstyle="default")
        self._escrever_log(f"Manifestação: {len(chaves)} notas ({self.v_amb.get()}"
                           + (", demonstração)" if demo else ")"))

        def trabalho() -> None:
            r = manifestar_ciencia(man, chaves,
                                   on_log=lambda m: self.fila.put(("log", m)),
                                   on_progress=lambda a, b: self.fila.put(("prog", a, b)),
                                   cancel=self.cancel)
            self.fila.put(("fim_manif", r))

        threading.Thread(target=trabalho, daemon=True).start()

    def _finalizar_manifestacao(self, r: ResultadoManifestacao) -> None:
        self.rodando = False
        self.b_baixar.configure(state="normal")
        self.b_cancel.configure(state="disabled")
        cnpj, amb = self._chave_nsu()
        if cnpj and r.registradas:
            self.cfg.remove_pendentes(cnpj, amb, r.registradas)
            storage.salvar(self.cfg)
        novas = len(r.registradas) - r.ja_registradas
        partes = [f"Ciência registrada em {novas} notas"]
        if r.ja_registradas:
            partes.append(f"{r.ja_registradas} já estavam registradas")
        if r.rejeitadas:
            partes.append(f"{len(r.rejeitadas)} rejeitadas (veja Detalhes)")
        resumo = " · ".join(partes)
        if r.registradas:
            resumo += "\nOs XMLs completos podem levar alguns minutos para ficar disponíveis. Depois, clique em Baixar XML."
        if r.ok and not r.rejeitadas:
            self.v_status.set(resumo)
            self.l_status.configure(bootstyle="success")
            self.barra.configure(value=100)
        else:
            self.v_status.set(f"{r.mensagem}\n{resumo}" if not r.ok else resumo)
            self.l_status.configure(bootstyle="warning" if (r.cancelado or r.registradas) else "danger")
        self._atualizar_acoes()
        self._escrever_log(f"Fim da manifestação: {r.mensagem} | {resumo.replace(chr(10), ' ')}")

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
        except queue.Empty:
            pass
        self._poll_id = self.root.after(100, self._poll)

    def _finalizar(self, r: Resultado) -> None:
        self.rodando = False
        self.b_baixar.configure(state="normal")
        self.b_cancel.configure(state="disabled")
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
        resumo = " · ".join(partes)
        pend = len(self._pendentes())
        if pend:
            resumo += (f"\n{pend} notas vieram só como resumo. Clique em “Manifestar ciência” "
                       "para a SEFAZ liberar o XML completo.")
        if r.nsu_zerado:
            resumo += "\nO NSU salvo era inválido e foi reiniciado do zero."
        if r.ok:
            self.v_status.set(f"{r.mensagem} {resumo}")
            self.l_status.configure(bootstyle="success")
            self.barra.configure(value=100)
        else:
            self.v_status.set(f"{r.mensagem}\n{resumo}")
            self.l_status.configure(bootstyle="danger" if not r.cancelado else "warning")
        self._mostrar_pasta = bool(r.salvos or r.existentes)
        self._atualizar_acoes()
        self._escrever_log(f"Fim: {r.mensagem} | {resumo.replace(chr(10), ' ')}")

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
