# Formulários de decisão — instalador

Este pacote instala, no seu computador, o programa `decision-form` e a skill que ensina o seu agente (Claude Code, Codex ou outro) a montar formulários de decisão. A instalação leva uns dois minutos.

## O que você precisa

- Um Mac ou um Windows de 64 bits.
- Conexão com a internet.
- Uma conta no GitHub com o convite da mentoria aceito.

## Como instalar

Baixe os dois arquivos desta pasta, `baixar.py` e o instalador do seu sistema, e deixe os dois juntos na mesma pasta. O instalador confere o `baixar.py` antes de rodar; se você mexer num deles, ele avisa.

### No Mac

No Terminal, dentro da pasta onde estão os arquivos:

```sh
sh instalar.sh
```

O comando mostra um código e abre o GitHub no navegador. Digite o código lá e autorize. Volte ao Terminal e rode:

```sh
sh instalar.sh concluir --nome "Seu Nome"
```

### No Windows

No PowerShell, dentro da pasta onde estão os arquivos:

```powershell
powershell -ExecutionPolicy Bypass -File instalar.ps1
```

Digite o código no GitHub e autorize. Depois:

```powershell
powershell -ExecutionPolicy Bypass -File instalar.ps1 -Modo concluir -Nome "Seu Nome"
```

Para não receber o formulário de exemplo, acrescente `--sem-exemplo` ao comando `concluir` no Mac ou `-SemExemplo` no Windows.

## O que o instalador faz

- Baixa o `uv` numa versão fixa e confere o hash dele antes de usar.
- Instala um Python próprio, só para este pacote. O Python do seu sistema não é usado nem alterado.
- Baixa a última versão do pacote, confere o hash e instala.

Quase tudo fica numa pasta só, `.ezon-decisao`, dentro da sua pasta de usuário. Fora dela, o instalador copia a skill para as pastas de skills dos agentes e acrescenta um bloco curto aos arquivos de instruções globais que já existem. O instalador não mexe no PATH, no perfil do shell nem no registro do Windows.

## Como desinstalar

O `decision-form` não entra no PATH: use o caminho completo que o instalador mostrou no final. Se você não mudou a pasta de instalação, no Mac é:

```sh
~/.ezon-decisao/bin/decision-form desinstalar
```

e no Windows:

```powershell
& "$env:USERPROFILE\.ezon-decisao\bin\decision-form.cmd" desinstalar
```

Esse comando mostra o que seria apagado. Para apagar de verdade, acrescente `--sim` no fim. Só sai o que o instalador criou; o resto fica como estava.

## Outra pasta de instalação

Por padrão tudo vai para `.ezon-decisao`, na sua pasta de usuário. Para usar outra pasta, acrescente `--raiz PASTA` no Mac ou `-Raiz PASTA` no Windows, nos dois comandos.

## Licença

MIT. Veja o arquivo `LICENSE`.
