# claude-to-muse

**Ponte de tarefas entre o Claude Code (no seu PC) e um agente remoto ("Muse") rodando numa VM, com fila durável, artefatos verificados e um painel local.**

*A task bridge between Claude Code on your PC and a remote agent on a VM: durable queue, verified file transfer, two-way delegation and a local read-only dashboard. Python 3 stdlib only, no dependencies.*

---

## Para que serve

- **Claude → Muse:** dentro do Claude Code você chama `delegate_to_muse` (via MCP). O Muse recebe a tarefa, executa na VM dele e devolve resultado e arquivos. Exemplos: pesquisar, revisar documentos e diffs, fazer QA.
- **Muse → Claude:** o Muse cria um pedido (`target=claude`), e o Claude Code responde com `muse_inbox` e `answer_muse_task`. Existe também um runner opcional que executa o pedido sozinho, mas ele vem desligado.
- **Painel em `http://127.0.0.1:8766`:** mostra fila, detalhes, conversa entre os agentes, linha do tempo, métricas e estado da conexão. Só leitura.

Você continua no controle. Tarefas com efeito externo (pagamento, envio, post) nascem **bloqueadas** e não executam sem aprovação humana.

```
Claude Code ──MCP stdio──► mcp_server.py ──HTTP──► bridge (PC :8765) ◄──HTTP (saída)── poller do Muse (VM)
                                                       │
                              painel 127.0.0.1:8766 ◄──┘ (token só-leitura, nunca vai ao navegador)
```

## Requisitos
- PC com Python 3.10+ e Claude Code.
- VM do agente com Python 3 e conexão de saída até o PC. O jeito mais simples é o [Tailscale](https://tailscale.com) nos dois lados. A VM nunca precisa aceitar conexões de entrada.

## Instalação em 4 passos

### 1. PC: preparar tudo
```powershell
git clone https://github.com/0xJxn/claude-to-muse.git
cd claude-to-muse
python setup.py pc
```
O comando gera, sem mostrar nenhum token na tela:
- `.env` com um token aleatório por papel;
- `.mcp.json` para o Claude Code;
- `dist/muse-package.zip`, o código do lado Muse;
- `dist/secret/muse.env`, o token do Muse.

Se o Tailscale estiver logado, o IP do PC entra automaticamente na configuração.

### 2. PC: subir a bridge e o painel
```powershell
.\start.ps1          # Windows
./start.sh           # Linux/macOS
```
Para abrir o painel, use o link de login de uso único que aparece na janela do dashboard. Depois reabra o Claude Code nesta pasta e aprove o servidor MCP `claude-muse`.

### 3. Firewall (só se o Muse estiver em outra máquina)
O `setup.py` mostra o comando pronto, liberando a porta 8765 **somente** para o IP do Muse na tailnet. Nunca exponha a porta 8765 na Internet.

### 4. VM do Muse
Envie `dist/muse-package.zip` e `dist/secret/muse.env` por um canal privado (o `.env` contém o token, não cole em chat). Depois:
```bash
mkdir -p ~/workspace/claude-to-muse && cd ~/workspace/claude-to-muse
unzip ~/muse-package.zip
bash muse/install.sh ~/muse.env      # testa /health, faz o primeiro poll e instala o poller (systemd)
```
Entregue ao agente o arquivo `muse/muse_worker.md`. Ele descreve o contrato: `wake` → executar → `queue/outbox/<id>.json`.

## Uso no dia a dia (dentro do Claude Code)
| Tool MCP | O que faz |
|---|---|
| `delegate_to_muse` | cria tarefa para o Muse e devolve o `task_id` na hora |
| `get_muse_result` / `get_muse_task_status` | consulta resultado ou progresso |
| `list_muse_tasks` | lista tarefas |
| `download_muse_artifact` | baixa arquivo para `staging/<task_id>/`, com SHA-256 verificado e sem sobrescrever nada |
| `muse_inbox` / `answer_muse_task` | lê e responde pedidos do Muse |
| `message_muse` | mensagem pública dentro de uma tarefa |
| `bridge_health` | diagnóstico de conexão |

Também existe uma CLI: `python claude/client.py delegate "título" "objetivo"`, `... result <id>`, `... list`.

No Muse:
```bash
python3 muse/poll_remote.py wake <id>
python3 muse/poll_remote.py message <id> "texto"
python3 muse/poll_remote.py fetch <id>
python3 muse/poll_remote.py delegate <projeto> "título" "objetivo"
```
`fetch` baixa os arquivos de entrada da tarefa e `delegate` cria um pedido para o Claude.

## Segurança (resumo)
- **Tokens por papel:** `claude`, `muse`, `runner`, `operator`, `observer`. A identidade vem do token, nunca do conteúdo enviado.
- **Execução:** claim atômico com lease e heartbeat. Resultado idempotente. Não há reexecução silenciosa de tarefas que não sejam seguras para repetir.
- **Arquivos:** tipos permitidos .txt .md .json .csv .diff .patch .log, até 20 MiB. Nomes são sanitizados e o arquivo é guardado sob um ID gerado pelo servidor.
- **Rede:** bind padrão em `127.0.0.1`. Bind em `0.0.0.0` é recusado.
- **Painel:** só acessível em loopback, com CSP, checagem de Host e Origin, sem métodos de escrita e todo conteúdo exibido como texto.
- **Segredos:** removidos de eventos e resultados. Logs vão só para stderr, e o stdout do MCP fica limpo.

## Testes
```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

## Documentação
- [docs/API.md](docs/API.md): rotas HTTP e tools MCP.
- [docs/RUNBOOK.md](docs/RUNBOOK.md): operação, diagnóstico, backup e rollback.
- [docs/QA_REPORT.md](docs/QA_REPORT.md): matriz de testes Q01–Q28 com evidências.
- [docs/IMPLEMENTATION_LOG.md](docs/IMPLEMENTATION_LOG.md): decisões tomadas.
- [CLAUDE_MUSE_CONTEXT_MASTER.md](CLAUDE_MUSE_CONTEXT_MASTER.md): especificação original.

## Licença
MIT
