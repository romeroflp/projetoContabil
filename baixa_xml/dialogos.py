"""Diálogos no mesmo tema escuro do app (os nativos do tkinter ficariam claros e destoantes)."""
from __future__ import annotations

import tkinter as tk
from typing import Any

import ttkbootstrap as ttk

from . import tema


class _Dialogo(tk.Toplevel):
    def __init__(self, pai: tk.Misc, titulo: str, texto: str, botoes: list[tuple[str, Any, str]],
                 padrao: Any, cancelar: Any, cor_titulo: str = tema.TEXTO, campo_senha: bool = False) -> None:
        super().__init__(pai)
        self.resultado: Any = cancelar
        self._padrao, self._cancelar = padrao, cancelar
        self.title(titulo)
        self.configure(background=tema.SUPERFICIE)
        self.resizable(False, False)
        self.transient(pai.winfo_toplevel())

        corpo = tk.Frame(self, bg=tema.SUPERFICIE)
        corpo.pack(fill="both", expand=True, padx=26, pady=(22, 10))
        tk.Label(corpo, text=titulo, bg=tema.SUPERFICIE, fg=cor_titulo, anchor="w",
                 font=(tema.FONTE, 13, "bold")).pack(fill="x")
        tk.Label(corpo, text=texto, bg=tema.SUPERFICIE, fg=tema.MUDO, anchor="w", justify="left",
                 wraplength=420, font=(tema.FONTE, 10)).pack(fill="x", pady=(8, 0))

        self.entrada: ttk.Entry | None = None
        if campo_senha:
            self.entrada = ttk.Entry(corpo, show="•", width=34)
            self.entrada.pack(fill="x", pady=(14, 0))

        barra = tk.Frame(self, bg=tema.SUPERFICIE)
        barra.pack(fill="x", padx=26, pady=(12, 22))
        for rotulo, valor, estilo in reversed(botoes):
            ttk.Button(barra, text=rotulo, bootstyle=estilo, width=12,
                       command=lambda v=valor: self._fechar(v)).pack(side="right", padx=(10, 0))

        self.bind("<Escape>", lambda e: self._fechar(self._cancelar))
        self.bind("<Return>", lambda e: self._fechar(self._padrao))
        self.protocol("WM_DELETE_WINDOW", lambda: self._fechar(self._cancelar))
        self.update_idletasks()
        pai_top = pai.winfo_toplevel()
        x = pai_top.winfo_rootx() + (pai_top.winfo_width() - self.winfo_reqwidth()) // 2
        y = pai_top.winfo_rooty() + (pai_top.winfo_height() - self.winfo_reqheight()) // 3
        self.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        self.grab_set()
        (self.entrada or self).focus_set()

    def _fechar(self, valor: Any) -> None:
        if self.entrada is not None:
            self.resultado = self.entrada.get() if valor == "ok" else None
        else:
            self.resultado = valor
        self.destroy()

    def exibir(self) -> Any:
        self.wait_window()
        return self.resultado


def aviso(pai: tk.Misc, titulo: str, texto: str) -> None:
    _Dialogo(pai, titulo, texto, [("OK", True, "primary")], True, True, tema.AVISO).exibir()


def erro(pai: tk.Misc, titulo: str, texto: str) -> None:
    _Dialogo(pai, titulo, texto, [("OK", True, "primary")], True, True, tema.PERIGO).exibir()


def confirmar(pai: tk.Misc, titulo: str, texto: str, rotulo_ok: str = "Continuar",
              foco_no_cancelar: bool = False) -> bool:
    """Sim/Não. Com foco_no_cancelar, o Enter cancela (usado no ato fiscal da manifestação)."""
    botoes = [("Cancelar", False, "secondary-outline"), (rotulo_ok, True, "primary")]
    padrao = False if foco_no_cancelar else True
    return bool(_Dialogo(pai, titulo, texto, botoes, padrao, False,
                         tema.AVISO if foco_no_cancelar else tema.TEXTO).exibir())


def pedir_senha(pai: tk.Misc, titulo: str, texto: str) -> str | None:
    """Devolve a senha digitada, ou None se o usuário cancelar."""
    botoes = [("Cancelar", None, "secondary-outline"), ("OK", "ok", "primary")]
    return _Dialogo(pai, titulo, texto, botoes, "ok", None, campo_senha=True).exibir()
