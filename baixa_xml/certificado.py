"""Leitura do certificado A1 (.pfx) para mostrar empresa, CNPJ e validade."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID


class CertificadoError(Exception):
    pass


@dataclass
class CertInfo:
    nome: str
    cnpj: str          # 14 caracteres (o CNPJ agora pode ser alfanumérico)
    validade: datetime  # com fuso UTC
    thumbprint: str = ""  # só para certificados do repositório do Windows

    @property
    def dias_restantes(self) -> int:
        return (self.validade - datetime.now(timezone.utc)).days

    @property
    def cnpj_formatado(self) -> str:
        c = self.cnpj
        if len(c) == 14:
            return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"
        return c


def ler_certificado(pfx_path: str, senha: str) -> CertInfo:
    try:
        with open(pfx_path, "rb") as f:
            _, cert, _ = pkcs12.load_key_and_certificates(f.read(), senha.encode())
    except FileNotFoundError:
        raise CertificadoError("Arquivo do certificado não encontrado.")
    except ValueError:
        raise CertificadoError("Senha incorreta ou arquivo de certificado inválido.")
    if cert is None:
        raise CertificadoError("O arquivo não contém um certificado.")

    cn = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value
    # Certificados e-CNPJ costumam vir como "RAZAO SOCIAL:12345678000199"
    m = re.search(r":([0-9A-Z]{14})\b", cn.upper())
    if not m:
        raise CertificadoError("Não encontrei o CNPJ no nome do certificado (é um e-CNPJ?).")

    fim = getattr(cert, "not_valid_after_utc", None)
    if fim is None:  # cryptography < 42
        fim = cert.not_valid_after.replace(tzinfo=timezone.utc)
    return CertInfo(nome=cn.split(":")[0].strip(), cnpj=m.group(1), validade=fim)
