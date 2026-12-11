"""Converte uma imagem (PNG, JPG...) em icone.ico, com vários tamanhos, pronto para o executável.

Uso:   python png_para_ico.py minha_logo.png
Gera:  icone.ico (ao lado deste script). O gerar_exe.bat usa esse arquivo sozinho.
"""
import sys
from pathlib import Path

from PIL import Image

TAMANHOS = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def main() -> int:
    if len(sys.argv) != 2:
        print("Uso: python png_para_ico.py minha_logo.png")
        return 1
    origem = Path(sys.argv[1])
    if not origem.exists():
        print(f"Arquivo não encontrado: {origem}")
        return 1
    img = Image.open(origem).convert("RGBA")
    if img.width != img.height:
        print("Aviso: a imagem não é quadrada; ela será centralizada num quadrado transparente.")
    lado = max(img.size)
    quadro = Image.new("RGBA", (lado, lado), (0, 0, 0, 0))
    quadro.paste(img, ((lado - img.width) // 2, (lado - img.height) // 2))
    quadro = quadro.resize((256, 256), Image.LANCZOS)
    destino = Path(__file__).resolve().with_name("icone.ico")
    quadro.save(destino, sizes=TAMANHOS)
    print(f"Pronto: {destino}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
