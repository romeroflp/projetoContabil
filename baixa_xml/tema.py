"""Tema escuro do app: paleta tirada do ícone da SR Contabilidade (azul-marinho e azul)."""
from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont

import ttkbootstrap as ttk
from ttkbootstrap.style import ThemeDefinition

# --- paleta (azul-marinho #011941 e azul #0A5BBD vêm do ícone) ---
NAVY = "#011941"          # faixa do cabeçalho
BG = "#050E22"            # fundo da janela
SUPERFICIE = "#0B1B3A"    # cartões
INPUT = "#06112A"         # campos e registro (mais escuros que o cartão)
BORDA = "#1C3566"
TEXTO = "#E8EEF9"
MUDO = "#8FA3C7"
AZUL = "#0A5BBD"
AZUL_CLARO = "#4D9BFF"    # links e destaques sobre fundo escuro
SUCESSO = "#3FCB9B"
AVISO = "#F2B33D"
PERIGO = "#F0686A"

NOME_TEMA = "sr_escuro"
FONTE = "Segoe UI"
LARGURA, ALTURA = 1120, 780
MINIMO = (980, 680)

CORES = {
    "primary": AZUL, "secondary": MUDO, "success": SUCESSO, "info": AZUL_CLARO,
    "warning": AVISO, "danger": PERIGO, "light": TEXTO, "dark": BG,
    "bg": SUPERFICIE, "fg": TEXTO, "selectbg": AZUL, "selectfg": "#FFFFFF",
    "border": BORDA, "inputfg": TEXTO, "inputbg": INPUT, "active": "#16305F",
}


def aplicar(root: tk.Tk) -> None:
    """Registra e ativa o tema; depois pinta a janela e ajusta fontes e barra de progresso."""
    estilo = ttk.Style()
    if NOME_TEMA not in estilo.theme_names():
        estilo.register_theme(ThemeDefinition(NOME_TEMA, CORES, "dark"))
    estilo.theme_use(NOME_TEMA)
    root.configure(background=BG)
    for nome in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        try:
            tkfont.nametofont(nome).configure(family=FONTE, size=10)
        except tk.TclError:
            pass
    estilo.configure("sr.Horizontal.TProgressbar", thickness=6, troughcolor=INPUT, background=AZUL,
                     bordercolor=INPUT, lightcolor=AZUL, darkcolor=AZUL)


def centralizar(root: tk.Tk, largura: int = LARGURA, altura: int = ALTURA) -> None:
    """Abre grande e centralizada, mas sem passar do tamanho da tela."""
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    larg, alt = min(largura, sw - 60), min(altura, sh - 100)
    root.geometry(f"{larg}x{alt}+{max((sw - larg) // 2, 0)}+{max((sh - alt) // 2 - 20, 0)}")
    root.minsize(min(MINIMO[0], larg), min(MINIMO[1], alt))
