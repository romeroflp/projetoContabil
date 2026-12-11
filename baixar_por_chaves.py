"""Baixa XMLs pelo Portal Danfe a partir de chaves de acesso (uma por linha) ou de qualquer texto/log que as contenha.
Serve para testar a integração sozinha, sem abrir a tela.

Uso:
  python baixar_por_chaves.py log.txt "C:\\XML\\Cliente"
  python baixar_por_chaves.py log.txt "C:\\XML\\Cliente" --somente-596
  python baixar_por_chaves.py chaves.txt "C:\\XML\\Cliente" --chave-api SUA_CHAVE

--somente-596   usa só as linhas do log que dizem "596" (recusadas por prazo), ignorando as demais chaves.
Ao atingir o limite por minuto o script espera 60 s e continua sozinho. Ctrl+C interrompe com segurança:
rode de novo e as notas já baixadas são puladas.
"""
import argparse
import re
import sys
import threading
from datetime import datetime
from pathlib import Path

from baixa_xml.portaldanfe import URL_PADRAO, PortalDanfeClient, baixar_pelo_portal

CHAVE = re.compile(r"(?<!\d)\d{44}(?!\d)")


def ler_texto(caminho: Path) -> str:
    dados = caminho.read_bytes()
    for codificacao in ("utf-8-sig", "utf-16", "cp1252"):   # logs copiados no Windows variam
        try:
            return dados.decode(codificacao)
        except UnicodeError:
            continue
    return dados.decode("latin-1")


def extrair_chaves(texto: str, somente_596: bool = False) -> list[str]:
    chaves: list[str] = []
    for linha in texto.splitlines():
        if somente_596 and not re.search(r"\b596\b", CHAVE.sub("", linha)):  # o 596 não pode ser parte da chave
            continue
        chaves += CHAVE.findall(linha)
    return list(dict.fromkeys(chaves))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Baixa XMLs de NF-e pelo Portal Danfe a partir das chaves.")
    ap.add_argument("arquivo", help="arquivo de texto com as chaves (ou o log copiado do app)")
    ap.add_argument("pasta", help="pasta onde os XMLs serão salvos")
    ap.add_argument("--somente-596", action="store_true", help="usa só as linhas com cStat 596")
    ap.add_argument("--chave-api", default="", help="chave de API do Portal Danfe (planos pagos; opcional)")
    ap.add_argument("--espera", type=float, default=60.0, help="segundos de espera no limite por minuto (60)")
    ap.add_argument("--pausa", type=float, default=1.0, help="segundos entre pedidos (1)")
    ap.add_argument("--url", default=URL_PADRAO, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)

    arq = Path(a.arquivo)
    if not arq.exists():
        print(f"Arquivo não encontrado: {arq}")
        return 1
    chaves = extrair_chaves(ler_texto(arq), a.somente_596)
    if not chaves:
        print("Nenhuma chave de 44 dígitos encontrada" + (" nas linhas com 596." if a.somente_596 else "."))
        return 1
    print(f"{len(chaves)} chaves para baixar em {a.pasta}. Ctrl+C interrompe.\n")

    def log(msg: str) -> None:
        print(f"{datetime.now():%H:%M:%S}  {msg}", flush=True)

    cancel = threading.Event()
    try:
        r = baixar_pelo_portal(PortalDanfeClient(a.chave_api, url=a.url), chaves, a.pasta, on_log=log,
                               on_progress=lambda f, t: print(f"   [{f}/{t}]", flush=True) if f % 10 == 0 else None,
                               cancel=cancel, espera=a.espera, pausa=a.pausa)
    except KeyboardInterrupt:
        cancel.set()
        print("\nInterrompido. Rode de novo para continuar: as notas já baixadas são puladas.")
        return 130

    print(f"\nBaixadas: {len(r.baixadas)} | já existiam: {len(r.ja_existiam)} | não obtidas: {len(r.falhas)} "
          f"| restantes: {len(r.restantes)} | esperas por limite: {r.esperas}")
    for chave, motivo in r.falhas.items():
        print(f"  não obtida {chave}: {motivo}")
    if r.mensagem and r.mensagem != "Concluído.":
        print(r.mensagem)
    return 0 if r.ok else 2


if __name__ == "__main__":
    sys.exit(main())
