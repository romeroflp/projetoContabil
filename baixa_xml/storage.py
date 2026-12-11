"""Configuração salva em JSON. A senha do certificado NUNCA é gravada."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

NSU_ZERO = "0" * 15


def pasta_config() -> Path:
    base = os.environ.get("BAIXAXML_HOME")
    return Path(base) if base else Path.home() / ".baixa_xml"


@dataclass
class Config:
    pfx_path: str = ""
    cert_origem: str = field(default_factory=lambda: "windows" if sys.platform.startswith("win") else "pfx")
    cert_thumbprint: str = ""  # certificado escolhido no repositório do Windows
    pasta_xml: str = ""
    uf: str = "RJ"
    ambiente: int = 1  # 1 = produção, 2 = homologação
    periodo_de: str = ""   # dd/mm/aaaa
    periodo_ate: str = ""  # dd/mm/aaaa
    verify_ssl: bool | str = True  # True, False ou caminho de um bundle de CAs (ICP-Brasil)
    nsus: dict[str, str] = field(default_factory=dict)  # "CNPJ-ambiente" -> último NSU
    pendentes: dict[str, list[str]] = field(default_factory=dict)  # "CNPJ-ambiente" -> chaves que só vieram como resumo
    fora_prazo: dict[str, list[str]] = field(default_factory=dict)  # "CNPJ-ambiente" -> chaves recusadas por prazo (596)
    portaldanfe_api_key: str = ""  # opcional (planos pagos); fica em texto no config.json

    @staticmethod
    def _chave(cnpj: str, ambiente: int) -> str:
        return f"{cnpj}-{ambiente}"

    def get_nsu(self, cnpj: str, ambiente: int) -> str:
        return self.nsus.get(self._chave(cnpj, ambiente), NSU_ZERO)

    def set_nsu(self, cnpj: str, ambiente: int, nsu: str) -> None:
        self.nsus[self._chave(cnpj, ambiente)] = nsu.zfill(15)

    def get_pendentes(self, cnpj: str, ambiente: int) -> list[str]:
        return list(self.pendentes.get(self._chave(cnpj, ambiente), []))

    def add_pendentes(self, cnpj: str, ambiente: int, chaves: list[str]) -> None:
        atuais = self.pendentes.get(self._chave(cnpj, ambiente), [])
        self.pendentes[self._chave(cnpj, ambiente)] = list(dict.fromkeys(atuais + list(chaves)))

    def remove_pendentes(self, cnpj: str, ambiente: int, chaves: list[str]) -> None:
        k = self._chave(cnpj, ambiente)
        tirar = set(chaves)
        restantes = [c for c in self.pendentes.get(k, []) if c not in tirar]
        if restantes:
            self.pendentes[k] = restantes
        else:
            self.pendentes.pop(k, None)

    def get_fora_prazo(self, cnpj: str, ambiente: int) -> list[str]:
        return list(self.fora_prazo.get(self._chave(cnpj, ambiente), []))

    def add_fora_prazo(self, cnpj: str, ambiente: int, chaves: list[str]) -> None:
        k = self._chave(cnpj, ambiente)
        self.fora_prazo[k] = list(dict.fromkeys(self.fora_prazo.get(k, []) + list(chaves)))

    def remove_fora_prazo(self, cnpj: str, ambiente: int, chaves: list[str]) -> None:
        k = self._chave(cnpj, ambiente)
        tirar = set(chaves)
        restantes = [c for c in self.fora_prazo.get(k, []) if c not in tirar]
        if restantes:
            self.fora_prazo[k] = restantes
        else:
            self.fora_prazo.pop(k, None)


def carregar() -> Config:
    arq = pasta_config() / "config.json"
    if arq.exists():
        try:
            dados = json.loads(arq.read_text(encoding="utf-8"))
            validos = {k: v for k, v in dados.items() if k in Config.__dataclass_fields__}
            return Config(**validos)
        except (ValueError, TypeError):
            pass  # arquivo corrompido: volta ao padrão
    return Config()


def salvar(cfg: Config) -> None:
    pasta = pasta_config()
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "config.json").write_text(
        json.dumps(asdict(cfg), indent=2, ensure_ascii=False), encoding="utf-8"
    )
