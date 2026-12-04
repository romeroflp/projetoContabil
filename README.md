# Baixar XML NF-e (protótipo)

App desktop simples (tkinter + ttkbootstrap) que baixa XMLs de NF-e pela **Distribuição DF-e**
do Ambiente Nacional e salva numa pasta.

## Rodar
```
python -m venv .venv
.venv\Scripts\activate          # Windows  (Linux/Mac: source .venv/bin/activate)
pip install -r requirements.txt
python -m baixa_xml
```

## Testar sem certificado (modo demonstração)
1. Abra o app, escolha uma **Pasta dos XMLs** e clique em **Avançado ▸** → ligue **Modo demonstração**.
2. Período 01/10/2026 a 31/10/2026 → **Baixar XML**.
   Esperado: 42 XML salvos, 38 fora do período, 40 resumos (base simulada de 120 notas).
3. Clique em Baixar de novo: "Nenhum documento novo" (o NSU avançou até 120).
4. Clique em **Zerar** e baixe outra vez: 0 salvos, 42 "já existiam" (não duplica).
5. Digite o NSU `000000000007249` e baixe: reproduz o erro 589 do seu print, e o app zera o NSU sozinho.
6. Clique em **Cancelar** no meio do download: ele para entre os lotes.

## Testes automáticos
```
pip install -r requirements-dev.txt
python -m pytest -q
```

## Testar de verdade (com a SEFAZ)
Comece pelo ambiente **Homologação**.

**Certificado do Windows (padrão no Windows).** Ao abrir, o app lista os e-CNPJ do repositório
`Certificados - Usuário Atual > Pessoal` (os mesmos que aparecem no navegador). Escolha um na lista e clique em
**Baixar XML**. A chave privada não é exportada: funciona com certificado não exportável e com token/cartão A3
(o Windows pede o PIN). Se o certificado não aparece, clique em **Atualizar** (ou confira com `certmgr.msc`).
Só aparecem certificados com chave privada e com CNPJ no nome ("RAZAO SOCIAL:CNPJ").

**Arquivo .pfx (alternativa).** Clique em **Usar arquivo .pfx…**, escolha o arquivo e digite a senha (não é gravada).
Se der `certificate verify failed`, a cadeia ICP-Brasil do servidor não está no Python: informe um arquivo de CAs em
`verify_ssl` no `config.json` (`~/.baixa_xml/config.json`). No caminho do Windows isso não ocorre, porque ele usa a
cadeia instalada no próprio sistema.

Respeite o intervalo: a SEFAZ bloqueia por ~1 h se você consultar de novo sem documentos novos (cStat 656).

## Estrutura
- `baixa_xml/ui.py` interface · `downloader.py` laço de download e filtro · `sefaz.py` SOAP + cliente simulado
- `certificado.py` leitura do .pfx · `windows_store.py` certificados do Windows (via PowerShell) · `storage.py` configuração (NSU por CNPJ + ambiente)

## Limites conhecidos
- Os clientes reais (`DistDFeClient` e `DistDFeWindowsClient`) **ainda não foram testados contra a SEFAZ**. O caminho do Windows
  foi validado só até onde dá fora do Windows (scripts no PowerShell 7, leitura da lista e envio SOAP contra um servidor local);
  falta testar no Windows PowerShell 5.1 com certificado de verdade (handshake TLS, token A3).
- Só NF-e (modelo 55). NFC-e não vem pela Distribuição DF-e.
- Notas que chegam só como resumo (resNFe) exigem Manifestação do Destinatário para liberar o XML completo.
- O NSU avança mesmo para notas fora do período; para repescar outro período, use **Zerar**.
