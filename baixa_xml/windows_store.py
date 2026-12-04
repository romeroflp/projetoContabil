"""Certificados do repositório do Windows (Cert:\\CurrentUser\\My).

A chave privada NÃO é exportada: ela continua no Windows (funciona com certificado marcado como
não exportável e com token/cartão A3, que pede o PIN). Quem faz o TLS com certificado de cliente
é o próprio Windows (SChannel), chamado através do PowerShell que já vem instalado.
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from typing import Callable

from .certificado import CertificadoError, CertInfo
from .sefaz import CONTENT_TYPE, URLS, Lote, SefazError, interpretar_resposta, montar_envelope

IS_WINDOWS = sys.platform.startswith("win")
POWERSHELL = "powershell"  # Windows PowerShell 5.1 (já vem no Windows 10/11)

# Cada script devolve o resultado em Base64 para não depender de codificação de console.
PS_LISTAR = r"""
$ErrorActionPreference = 'Stop'
$lista = @(Get-ChildItem Cert:\CurrentUser\My | Where-Object { $_.HasPrivateKey } | ForEach-Object {
  [pscustomobject]@{
    Thumbprint = $_.Thumbprint
    Nome       = $_.GetNameInfo('SimpleName', $false)
    NotAfter   = $_.NotAfter.ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
  }
})
$json = ConvertTo-Json -InputObject $lista -Compress
[Console]::Out.Write([Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($json)))
"""

PS_ENVIAR = r"""
$ErrorActionPreference = 'Stop'
try {
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  $cert  = Get-Item ('Cert:\CurrentUser\My\' + $env:BX_THUMB)
  $corpo = [System.IO.File]::ReadAllBytes($env:BX_BODY)
  $r = Invoke-WebRequest -Uri $env:BX_URL -Method Post -Certificate $cert `
        -ContentType $env:BX_CT -Body $corpo -UseBasicParsing -TimeoutSec ([int]$env:BX_TIMEOUT)
  [Console]::Out.Write([Convert]::ToBase64String($r.RawContentStream.ToArray()))
} catch {
  [Console]::Error.WriteLine($_.Exception.Message)
  exit 1
}
"""

Runner = Callable[[str, dict, int], "tuple[int, str, str]"]


def rodar_powershell(script: str, env: dict | None = None, timeout: int = 60) -> tuple[int, str, str]:
    cod = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    p = subprocess.run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-EncodedCommand", cod],
        capture_output=True, timeout=timeout, env={**os.environ, **(env or {})},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def parse_lista(texto_json: str) -> list[CertInfo]:
    dados = json.loads(texto_json)
    if isinstance(dados, dict):  # o PowerShell pode devolver objeto único
        dados = [dados]
    certs = []
    for d in dados or []:
        nome_cn = d.get("Nome") or ""
        m = re.search(r":([0-9A-Z]{14})\b", nome_cn.upper())
        if not m:  # só certificados e-CNPJ ("RAZAO SOCIAL:CNPJ")
            continue
        validade = datetime.strptime(d["NotAfter"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        certs.append(CertInfo(nome=nome_cn.split(":")[0].strip(), cnpj=m.group(1),
                              validade=validade, thumbprint=d["Thumbprint"].upper()))
    certs.sort(key=lambda c: (c.nome, -c.validade.timestamp()))
    return certs


def listar_certificados_windows(runner: Runner | None = None) -> list[CertInfo]:
    if runner is None:
        if not IS_WINDOWS:
            raise CertificadoError("A lista de certificados do Windows só existe no Windows.")
        runner = rodar_powershell
    try:
        codigo, saida, erro = runner(PS_LISTAR, {}, 60)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise CertificadoError(f"Não consegui executar o PowerShell: {e}")
    if codigo != 0:
        raise CertificadoError(f"Não consegui ler os certificados do Windows: {erro.strip()[:300]}")
    try:
        return parse_lista(base64.b64decode(saida.strip()).decode("utf-8"))
    except (ValueError, KeyError) as e:
        raise CertificadoError(f"Resposta inesperada ao listar certificados: {e}")


class DistDFeWindowsClient:
    """Mesmo contrato do DistDFeClient, mas usando o certificado do repositório do Windows.
    ATENÇÃO: ainda não testado contra a SEFAZ nem em um Windows de verdade."""

    def __init__(self, thumbprint: str, cnpj: str, uf: str, ambiente: int,
                 timeout: int = 60, intervalo: float = 1.0, runner: Runner | None = None):
        if not re.fullmatch(r"[0-9A-Fa-f]{40}", thumbprint or ""):
            raise SefazError("Identificador (thumbprint) do certificado inválido.")
        self.thumbprint, self.cnpj, self.uf, self.ambiente = thumbprint.upper(), cnpj, uf, ambiente
        self.timeout, self.intervalo = timeout, intervalo
        self.runner = runner or rodar_powershell
        self._ultima = 0.0

    def consultar(self, ult_nsu: str) -> Lote:
        espera = self.intervalo - (time.monotonic() - self._ultima)
        if espera > 0:
            time.sleep(espera)
        corpo = montar_envelope(self.cnpj, self.uf, self.ambiente, ult_nsu).encode("utf-8")
        with tempfile.NamedTemporaryFile("wb", suffix=".xml", delete=False) as f:
            f.write(corpo)
            caminho = f.name
        try:
            env = {"BX_THUMB": self.thumbprint, "BX_BODY": caminho, "BX_URL": URLS[self.ambiente],
                   "BX_CT": CONTENT_TYPE, "BX_TIMEOUT": str(self.timeout)}
            try:
                codigo, saida, erro = self.runner(PS_ENVIAR, env, self.timeout + 30)
            except (OSError, subprocess.TimeoutExpired) as e:
                raise SefazError(f"Falha ao executar o PowerShell: {e}")
        finally:
            os.unlink(caminho)
            self._ultima = time.monotonic()
        if codigo != 0:
            raise SefazError(f"Falha ao falar com a SEFAZ: {(erro or saida).strip()[:400]}")
        try:
            xml = base64.b64decode(saida.strip()).decode("utf-8")
        except ValueError:
            raise SefazError("Resposta ilegível do PowerShell.")
        return interpretar_resposta(xml)
