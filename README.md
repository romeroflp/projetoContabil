# Baixar XML NF-e (protótipo)

App desktop simples (tkinter + ttkbootstrap) que baixa XMLs de NF-e pela **Distribuição DF-e**
do Ambiente Nacional e salva numa pasta.

## Rodar
```
python -m venv .venv
.venv\Scripts\activate          # Windows  (Linux/Mac: source .venv/bin/activate)
pip install -r requirements.txt
python run.py            # ou: python -m baixa_xml
```

## Testar sem certificado (modo demonstração)
1. Abra o app, escolha uma **Pasta dos XMLs** e clique em **Avançado ▸** (painel Atividade, ao lado de "Registro") →
   ligue **Modo demonstração**.
2. Período 01/10/2026 a 31/10/2026 → **Baixar XML**.
   Esperado: 42 XML salvos, 58 fora do período e 20 notas que vieram só como resumo (base simulada de 120 notas).
   Aparece o botão **Manifestar ciência (20)**.
3. Clique em Baixar de novo: "Nenhum documento novo" (o NSU avançou até 120).
4. Clique em **Manifestar ciência (20)** e confirme. Esperado: "Ciência registrada em 20 notas".
5. Clique em **Baixar XML**: agora chegam os 20 XMLs completos (total de 62 na pasta).
6. Clique em **Zerar** e baixe outra vez: 0 salvos, 62 "já existiam" (não duplica).
7. Digite o NSU `000000000007249` e baixe: reproduz o erro 589 do seu print, e o app zera o NSU sozinho.
8. Clique em **Cancelar** no meio do download ou da manifestação: ele para entre os lotes.

## Ciência da operação (evento 210210)
Notas em que a empresa é destinatária chegam da SEFAZ só como **resumo**. Para liberar o XML completo é preciso
registrar a **Ciência da Operação**. O app faz isso assim:
- O download guarda as chaves dos resumos **dentro do período escolhido** (e só delas) como pendentes.
- O botão **Manifestar ciência (N)** pede confirmação (é um ato fiscal em nome da empresa, sem desfazer), assina
  um evento 210210 por nota e envia ao Ambiente Nacional em lotes de até 20.
- Depois de alguns minutos, **Baixar XML** de novo traz o XML completo (ele chega com NSU novo).
- Notas já manifestadas (cStat 573) contam como resolvidas. Rejeições (por exemplo, prazo vencido) aparecem em
  **Detalhes** e a nota continua pendente; **Avançado ▸ Limpar pendentes** esquece a lista sem enviar nada.
- Com certificado do Windows, **quem assina é o PowerShell** (a chave não sai do Windows; serve A3). Com .pfx,
  assina o Python (biblioteca `lxml`). Algoritmos: RSA-SHA1 e C14N 1.0, que o schema da NF-e fixa.

## Interface
Tema escuro com a paleta da SR Contabilidade (azul-marinho `#011941` e azul `#0A5BBD`, em `baixa_xml/tema.py`).
A janela abre em 1120×780, centralizada (e menor, se a tela for pequena). À esquerda ficam certificado, pasta e
consulta; à direita, a atividade: situação, barra de progresso, três contadores (XML salvos, fora do período,
aguardam ciência), as ações (Abrir pasta, Manifestar ciência), o painel **Avançado** (NSU, Limpar pendentes, modo
demonstração) e o registro. O cabeçalho mostra só o nome do escritório e, no canto, o ambiente (Produção, Homologação ou Demonstração).
Avisos, confirmações e a senha do certificado usam janelas no mesmo tema (`dialogos.py`).

## Gerar o executável (.exe)
O PyInstaller empacota o Python, as bibliotecas e o app num arquivo só. **Ele gera o executável do sistema em que
roda**: para ter um `.exe`, rode no Windows. Quem for usar o programa não precisa ter Python instalado.

**Jeito fácil:** dê dois cliques em `gerar_exe.bat` (na pasta onde está o `run.py`). Ele instala o que falta e gera
`dist\BaixaXML.exe`. Leva alguns minutos na primeira vez.

**Jeito manual** (no terminal, dentro da pasta do projeto):
```
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --windowed --name BaixaXML --collect-all ttkbootstrap --copy-metadata ttkbootstrap --hidden-import PIL._tkinter_finder run.py
```
O resultado fica em `dist\BaixaXML.exe`. Copie só esse arquivo para o computador de quem vai usar; as configurações
ficam em `C:\Users\<usuário>\.baixa_xml`, e a lista de certificados vem do próprio Windows.

O que cada opção faz: `--onefile` gera um arquivo único; `--windowed` esconde a janela preta do terminal;
`--name` define o nome; `--collect-all/--copy-metadata ttkbootstrap` levam os temas; `--hidden-import` inclui um
módulo que o PyInstaller não enxerga sozinho (sem ele o programa fecha ao abrir).

Dicas:
- Para ver mensagens de erro ao depurar, gere sem `--windowed` (o terminal aparece junto com o programa).
- Quer outro formato? Troque `--onefile` por `--onedir`: gera uma pasta, abre mais rápido e costuma incomodar menos
  o antivírus (copie a pasta `dist\BaixaXML` inteira).
- Depois de mudar o código, gere o executável de novo.
- Se o antivírus bloquear o `.exe` recém-gerado, é um falso positivo comum em executáveis do PyInstaller; adicione uma
  exceção ou use `--onedir`.
- Para colocar um ícone no `.exe`, acrescente `--icon seu_icone.ico`.

## Testes automáticos
```
pip install -r requirements-dev.txt
python -m pytest -q
```
Os testes da interface precisam de um display gráfico; sem ele, são pulados (no Linux, use `xvfb-run -a python -m pytest -q`).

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
- `baixa_xml/ui.py` interface · `tema.py` paleta e tema · `dialogos.py` janelas de aviso/confirmação/senha · `downloader.py` laço de download e filtro · `sefaz.py` SOAP + cliente simulado
- `certificado.py` leitura do .pfx · `windows_store.py` certificados do Windows (via PowerShell) · `storage.py` configuração (NSU por CNPJ + ambiente)

## Limites conhecidos
- Os clientes reais (`DistDFeClient` e `DistDFeWindowsClient`) **ainda não foram testados contra a SEFAZ**. O caminho do Windows
  foi validado só até onde dá fora do Windows (scripts no PowerShell 7, leitura da lista e envio SOAP contra um servidor local);
  falta testar no Windows PowerShell 5.1 com certificado de verdade (handshake TLS, token A3).
- Só NF-e (modelo 55). NFC-e não vem pela Distribuição DF-e.
- Só a Ciência da Operação (210210) está implementada; Confirmação, Desconhecimento e Operação não Realizada não.
- A manifestação (assinatura e envio) **ainda não foi testada na SEFAZ**: use homologação primeiro.
- O NSU avança mesmo para notas fora do período; para repescar outro período, use **Zerar**.
