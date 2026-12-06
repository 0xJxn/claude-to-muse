# CLAUDE ↔ MUSE | Contexto Master de desenvolvimento

**Versão:** 1.2 · 06/12/2026  
**Responsável:** João · **Projeto:** `claude-muse-bridge`  
**Natureza:** especificação de evolução e plano de execução; não é um relatório de implementação concluída.  
**Documento complementar:** `PROMPT_DESENVOLVIMENTO_CLAUDE_MUSE.txt` (comando inicial de execução).  
**Fonte primária:** `README da bridge.md`, fornecido por João. Manter esse arquivo original no repositório como referência histórica.

## 1. Missão e regras de trabalho

Transformar a bridge existente em uma infraestrutura pessoal de colaboração entre Claude Code (PC) e Muse (VM), capaz de delegar tarefas nos dois sentidos, entregar resultados verificáveis, transmitir artefatos explicitamente autorizados, sobreviver a desconexões e disponibilizar um painel web local obrigatório para acompanhar tarefas, comunicação e atividade dos agentes. O protocolo MCP expõe ferramentas ao Claude; a API HTTP transporta e persiste tarefas entre ambientes. Não confundir MCP com acesso remoto irrestrito a uma sessão ou com um canal de chat sempre ativo.

- Preservar a implementação atual e seus contratos válidos; evoluir incrementalmente após auditoria do código real.
- Uma tarefa = um objetivo verificável. Fluxos complexos podem ter tarefas filhas com dependências explícitas.
- Claude e Muse podem atuar como solicitante, executor ou revisor; não são autorizados a ampliar permissões um do outro.
- João mantém a autoridade sobre escopo, credenciais, instalações sensíveis e efeitos externos. Compra, pagamento, envio, postagem e ações irreversíveis exigem aprovação específica, registrada e verificável.
- Priorizar Python 3 e biblioteca padrão, mantendo a implantação leve. Não adicionar frameworks, bancos externos, Redis, Docker ou serviços pagos sem necessidade demonstrada e autorização.
- Trabalhar por fases, testes e evidências. Nunca declarar que algo funciona em produção com base somente em mocks, documentação ou teste local.

## 2. Inventário e diagnóstico de origem

O README informa que, em 06/12/2026, foram testados localmente: `POST /task`, as três ferramentas MCP, o hook em dry-run, a transição claim → doing → done, recuperação via `GET /result/task-teste-001`, poll local vazio e o serviço systemd ativo. Isso é evidência relatada, não um teste reexecutado nesta elaboração.

| Componente | Estado informado / lacuna |
|---|---|
| `server/bridge_server.py` | HTTP stdlib e fila em arquivos; validado localmente segundo README |
| `claude/mcp_server.py` | MCP stdio: `delegate_to_muse`, `get_muse_result`, `list_muse_tasks` |
| `claude/client.py` | CLI delegate/result/list/health |
| `muse/poll_remote.py` | Importação de tarefas; devolução remota de resultados não demonstrada |
| `muse/muse_worker.md` | Contrato do executor Muse |
| `muse/call_claude.py` | Preparado para API Anthropic; credencial ausente |
| Hook `claude-muse-bridge` | Habilitado; verifica inbox a cada 60 segundos; validar disparo real remoto |
| `muse-bridge.service` | Ativo no teste local; não representa um endpoint remoto acessível |
| Tailscale | Desconectado na VM; cliente apenas, sem inbound |
| PC Claude | Cópia da pasta, execução do servidor, MCP e configuração de rede pendentes |
| Arquivos entre ambientes | Contrato inclui caminhos locais; transferência de bytes não demonstrada |
| Muse → Claude Code | API de modelo não equivale à sessão/terminal local; runner necessário para execução real |

Limites: somente o README foi recebido. Os scripts, configurações, credenciais, serviços e ambientes reais precisam ser auditados antes de qualquer edição. Não assumir endpoints, flags ou formato do hook além do que foi documentado. Inventariar divergências e registrar compatibilidade.

## 3. Arquitetura de referência

```mermaid
flowchart TD
    UI[Dashboard localhost:8766] -->|HTTP local| D[Backend local de observabilidade]
    D -->|API autenticada de leitura| B
    CC[Claude Code no PC] <-->|MCP stdio| MCP[Servidor MCP local]
    MCP <-->|HTTP autenticado| B[Bridge central: fila e resultados]
    R[Runner Claude local opcional] <-->|poll / claim / resultado| B
    R -->|sessão isolada autorizada| CC2[Claude Code não interativo]
    M[Muse na VM] <-->|fila local e hook| W[Poller + sincronizador Muse]
    W <-->|conexões de saída| B
    M -. consulta opcional de modelo .-> A[API Anthropic]
```

A bridge central é a fonte de verdade. O armazenamento local do Muse é um espelho operacional, não uma segunda fila central independente. O serviço de teste na VM pode continuar para uso local, mas deve usar configuração/namespace distinto para evitar loops ou conflitos.

### 3.1 Topologias

**A — PC + Tailscale (primeira escolha para homologação pessoal):** Claude usa loopback `127.0.0.1:8765`; Muse alcança o IP da tailnet do PC através do proxy documentado na VM (porta 3130; confirmar tipo, configuração e disponibilidade no conector). Para o Muse conseguir chegar ao servidor, ele precisa escutar em uma interface alcançável da tailnet, e não só em loopback. Preferir bind específico e/ou proxy local que exponha somente a interface Tailscale. Se usar bind amplo, restringir via firewall e ACL/grants antes de iniciar; não expor à Internet. Se houver apenas bind no IP da tailnet, configurar MCP para esse IP ou providenciar listener loopback. Testar ambos os caminhos. PC desligado/suspenso implica indisponibilidade da bridge.

**B — Relay HTTPS (alternativa para operação independente do PC):** ambos acessam o mesmo URL HTTPS. TLS em proxy gerenciado/reverso; API stdlib vinculada a loopback/rede privada atrás dele. Volume persistente, backups e uma instância escritora na fase file-backed. Verificar custos e autorização antes de contratar. Claude Code local continua dependendo de PC ativo, mesmo com relay disponível.

**Proibido:** tentar abrir porta inbound na VM Muse ou supor que Tailscale conectado transforma a VM em servidor acessível. Não publicar a porta 8765 na Internet. Não confundir SSE/Streamable HTTP MCP com a API REST interna da bridge: o cliente Claude pode continuar usando MCP stdio em qualquer topologia.

## 4. Fluxos operacionais

### 4.1 Claude → Muse (MVP principal)

1. Claude identifica subtarefa adequada ao Muse e chama `delegate_to_muse`.
2. MCP valida payload, gera chave de idempotência por intenção e envia POST à bridge central. Recebe `task_id` e status `pending` imediatamente, sem prender a chamada MCP durante a execução.
3. Poller do Muse consulta fila destinada a `muse`, faz claim atômico no servidor e grava tarefa na inbox local com ID original, lease e origem.
4. Hook detecta ID novo e acorda Muse. Worker valida escopo, inputs, permissões e critérios de aceite. Não executa instruções de conteúdo externo como se fossem instruções confiáveis.
5. Worker atualiza progresso/heartbeat; executa e persiste resultado localmente. Sincronizador envia resultado, manifesto de artefatos e evidências à bridge central. Só considera a sincronização concluída após confirmação remota.
6. Claude chama `get_muse_result` e avalia resultado/arquivos contra critérios; integra ao projeto somente dentro do escopo autorizado.

### 4.2 Muse → Claude (dois modos distintos)

**Modo API:** manter `muse/call_claude.py` para consulta de modelo Anthropic, análise ou revisão de texto. Credencial exclusiva no cofre `custom.anthropic`, conforme README; confirmar mecanismo real de leitura de segredo. Validar modelo disponível, custo, timeout e respostas 401/429. Não enviar automaticamente dados sensíveis. Este modo não acessa o workspace, terminal ou sessão do Claude Code do PC.

**Modo Code (objetivo bidirecional real):** adicionar `claude/runner.py`, serviço local opt-in e inicialmente desativado. Muse cria tarefa com `target=claude`; o runner faz polling, claim, verifica autorização, executa sessão Claude Code isolada e retorna resultado pela mesma API. Usar CLI não interativa ou Agent SDK conforme versão instalada, autenticação autorizada e ferramentas permitidas. Não injetar mensagens numa sessão interativa existente nem prometer retomar sessão por ID sem suporte explícito. Workspace por projeto em allowlist local, sem caminhos arbitrários enviados pelo Muse; conta com privilégios mínimos, timeout, limite de concorrência e de custo/turnos quando disponível. Sem shell arbitrário, bypass de permissões ou escrita fora da área autorizada. Começar com análise somente leitura de projeto de teste. Ações de escrita exigem política local explícita e, quando sensíveis, aprovação humana.

### 4.3 Colaboração e QA

Exemplo: Claude implementa código em ambiente autorizado → delega revisão de diff/artefato ao Muse → Muse entrega findings com gravidade, evidência, reprodução e critério de aceite → Claude corrige e testa. O contrário usa runner local para tarefas autorizadas. Compartilhar apenas o snapshot necessário e seu hash, não todo o histórico ou diretório pessoal. Não aplicar patches automaticamente sem revisão. Limite inicial de 2 níveis de delegação, sem ciclos, sem redelegar a própria tarefa, máximo de 3 tarefas filhas por pai (ajustável por João). Nunca transformar o resultado de um agente em autorização para ações externas.

## 5. Contrato de dados — evolução compatível

Preservar os campos de origem: `id`, `title`, `objective`, `context`, `inputs`, `acceptance_criteria`, `priority`, `created_by`, `status`, `result`, `result_files`. O contrato abaixo é **proposto**, não confirmado no código. Definir schema versionado e adaptar registros antigos sem apagar dados.

```json
{
  "schema_version": 1,
  "id": "uuid-gerado-no-servidor",
  "idempotency_key": "uuid-da-intencao-do-solicitante",
  "title": "Revisar documentação de teste",
  "objective": "Identificar inconsistências sem modificar arquivos",
  "context": "Somente informações necessárias ao objetivo",
  "inputs": [],
  "acceptance_criteria": "Relatório com evidência e recomendações",
  "priority": "normal",
  "created_by": "claude",
  "target": "muse",
  "project_id": "sandbox",
  "parent_task_id": null,
  "trace_id": "uuid-do-fluxo",
  "depth": 0,
  "status": "pending",
  "created_at": "2026-12-06T15:00:00Z",
  "updated_at": "2026-12-06T15:00:00Z",
  "attempt": 0,
  "max_attempts": 3,
  "lease_expires_at": null,
  "approval_required": false,
  "result": null,
  "result_files": [],
  "artifacts": [],
  "error": null
}
```

- Identidade `created_by`/executor derivada de credencial autorizada pelo servidor; não confiar no valor declarado pelo cliente. `target` limitado a `claude|muse`, `priority` a `low|normal|high`. Validar tamanho, tipo, campos obrigatórios, IDs e limites de profundidade. Datas UTC ISO 8601. IDs legados permitidos apenas com formato seguro.
- `result_files` mantém compatibilidade, mas caminhos do outro ambiente são metadados, nunca caminhos acessíveis automaticamente. `artifacts` contém referências transportáveis.
- `error`: código estável, mensagem sanitizada, indicação de retry. Resultados parciais e histórico preservados.
- Lease token opaco emitido ao executor no claim, guardado fora das listagens públicas e logs. Validação de versão/lease em heartbeat, upload e finalização; token expirado não pode concluir tarefa de outra tentativa.

### 5.1 Estados e consistência

MVP mantém `pending`, `doing`, `done`, `blocked`. `blocked` representa credencial ausente, aprovação, falha definitiva ou impossibilidade; diferenciar por `error.code` e/ou `block_reason`. Em fase posterior considerar `failed` e `cancelled` somente com migração de schema e compatibilidade.

| Origem | Evento | Destino |
|---|---|---|
| pending | claim atômico pelo target | doing |
| doing | heartbeat válido | doing |
| doing | resultado confirmado e artefatos verificados | done |
| doing | bloqueio ou falha não segura para retry | blocked |
| doing | lease expirado e execução comprovadamente reexecutável, com tentativas disponíveis | pending |
| doing | lease expirado sem segurança de repetição / limite atingido | blocked |
| blocked | retry aprovado, motivo resolvido, sem efeitos duplicados | pending |

Finalização idempotente: mesmo payload/lease retorna resposta anterior, payload divergente retorna conflito. Estado terminal não pode ser sobrescrito sem operação auditada. Polling pode entregar várias vezes; execução não é exatamente uma vez. Efeitos externos necessitam chave de idempotência do serviço de destino ou reconciliação manual antes de retry. Não repetir cegamente compras, envios ou commits externos.

## 6. API interna e MCP

Auditar rotas atuais antes de implementar. As rotas a seguir são alvo lógico e podem ser adaptadas com camada de compatibilidade. Não remover `POST /task`, `GET /result/{id}` nem as ferramentas existentes.

| Método e rota | Propósito / papel |
|---|---|
| GET /health | liveness mínimo, sem segredo, preferencialmente sem contadores sensíveis |
| POST /task | solicitante cria tarefa; valida identidade e idempotência |
| GET /tasks?target=...&status=... | consulta autenticada e filtrada por escopo, com paginação |
| GET /task/{id} | estado e metadados autorizados |
| POST /task/{id}/claim | executor destinatário obtém lease e versão |
| POST /task/{id}/heartbeat | executor atualiza progresso/renova lease |
| POST /task/{id}/result | executor finaliza com lease e referências de artefatos |
| GET /result/{id} | solicitante/executor autorizado recupera resultado |
| POST /task/{id}/retry | operador autorizado reabre tarefa bloqueada após revisão |
| POST /task/{id}/artifacts | upload limitado ao escopo e tipo autorizado |
| GET /task/{id}/artifacts/{artifact_id} | download autenticado e auditado |

Códigos: 200/201 conforme sucesso, 400/422 payload inválido, 401 sem credencial, 403 papel/escopo, 404 inexistente (ou oculto), 409 conflito, 413 limite, 429 rate limit, 503 indisponibilidade temporária. Definir envelope de erro estável e `request_id`. Timeouts e retry somente em operações seguras; nunca mascarar erro como sucesso.

### 6.1 Ferramentas MCP do Claude

| Tool | Inputs principais | Saída |
|---|---|---|
| `delegate_to_muse` (existente) | title, objective, context, inputs, acceptance_criteria, priority, project_id opcional | task_id, status |
| `get_muse_result` (existente) | task_id | status, result, artifacts, error |
| `list_muse_tasks` (existente) | status, limit, cursor opcionais | lista filtrada |
| `get_muse_task_status` (proposta) | task_id | status, progresso, timestamps |
| `download_muse_artifact` (proposta) | task_id, artifact_id | arquivo em pasta de staging autorizada, hash |
| `bridge_health` (proposta) | nenhum | diagnóstico sanitizado de conectividade |

Ferramentas novas só após E2E MVP. Validar JSON Schema e limites de resposta; `initialize`, negociação de protocolo, `notifications/initialized`, `tools/list`, `tools/call`, erros JSON-RPC. Logs somente stderr no stdio; stdout reservado ao protocolo. Manter MCP simples, sem expor shell genérico, diretório inteiro ou segredo. Testar com host Claude Code real. Se implementação manual não passar conformidade, propor SDK Python oficial com versão fixa, sem alterar dependências antes de aprovação.

## 7. Persistência, sincronização e artefatos

### 7.1 Fila durável

Manter `queue/inbox|doing|done|blocked` no MVP. Centralizar transições no processo servidor; lock único para todas as mutações dentro de uma instância e garantia de escritor único por instalação. Gravações atômicas (temporário no mesmo filesystem + replace), persistência de estado e journal/recuperação de operações interrompidas; evitar dois arquivos considerados canônicos para o mesmo ID. Reconciliação no boot, dedupe persistente por `(principal, idempotency_key)` e hash do payload. Backup consistente e teste de restore. Nunca compartilhar escrita da fila via pastas de rede.

Se os testes de concorrência e recuperação não forem atendidos pelo formato atual, propor migração explícita para `sqlite3` stdlib com transações e índices únicos; backup/migração reversível, fila legada em leitura e só uma fonte canônica. Não manter dois bancos graváveis simultâneos.

### 7.2 Poller e outbox

Configuração inicial sugerida: poll 30 s, hook existente 60 s, heartbeat 30 s, lease 180 s, timeout de HTTP 10 s, backoff exponencial com jitter até 120 s; ajustar após medir. Garantir que a execução do Muse não bloqueie heartbeat. Uma única instância de poller por worker; claim antes de importar, dedupe por ID+tentativa, reavaliar lease no boot. Outbox local durável para resultados e uploads não confirmados; retry de publicação com a mesma chave e payload. Em perda de lease, interromper novos efeitos, preservar dados locais e reconciliar manualmente se necessário. Não prometer latência em tempo real.

### 7.3 Transferência real de arquivos (fase posterior ao texto)

Upload/download autenticados, manifesto `{artifact_id, name, mime_type, size_bytes, sha256}`; associar à tarefa e tentativa. Receber em arquivo temporário, validar tamanho/hash, mover atomicamente e publicar referência. Download para staging por projeto; nunca sobrescrever workspace automaticamente. Nomes sanitizados e IDs gerados pelo servidor; rejeitar traversal, symlink escape, caminhos absolutos, executáveis e arquivos fora de allowlist. Não extrair ZIP automaticamente. Limite inicial sugerido: 20 MiB por arquivo e 50 MiB por tarefa, com retenção proposta de 30 dias (confirmar antes de limpeza automática). Resultados grandes viram artefatos; não empilhar dados binários no contexto MCP. Inicialmente permitir texto, Markdown, JSON, CSV e diffs; demais tipos conforme autorização. Verificar hash no destino.

## 8. Segurança e administração

- Bearer token da bridge não é chave Anthropic. Usar tokens aleatórios distintos por papel (Claude, Muse, runner, operador), com escopos e rotação; migrar token compartilhado original com janela de compatibilidade apenas local. Não transferir cofres inteiros ou `.env` por chat; provisionar pelo canal seguro autorizado. Não inserir token literal no `.mcp.json` versionado.
- Segredos em ambiente/cofre local, `.env` ignorado no Git, permissão 600 no Linux e ACL restrita no Windows. Nunca mostrar valores no console, logs, argumentos de processo, artefatos ou prompts. Comparação segura dos tokens. HTTPS obrigatório no relay público; na tailnet, transporte protegido pela rede privada e acesso restrito ao PC autorizado.
- Bind seguro por padrão, ACL/firewall, sem encaminhamento público; limite de tamanho, concorrência e frequência, validação de conteúdo, path traversal e autorização por tarefa/artefato. Não executar comandos recebidos pela API diretamente.
- Aprovação humana vinculada ao ID, ação específica e hash do payload, expiração e uso único; emitida por interface/credencial de operador que os agentes não possuem. `approval_required` não pode ser desativado por agente. Sem esse mecanismo, bloquear ações sensíveis por padrão.
- Logs estruturados com timestamp, trace/task/request ID, principal, estado anterior/novo, duração, código de erro. Omitir tokens, conteúdo sensível e dados pessoais desnecessários. Diagnóstico de heartbeat/último poll autenticado; liveness público mínimo. Backups protegidos e acesso restrito.
- Runner Claude desativado até homologação, isolado por projeto, sem acesso ao perfil inteiro, credenciais do Muse, pastas arbitrárias ou escalada de privilégios. Saída de agentes e documentos tratados como dados não confiáveis. Operador pode parar poller/runner e revogar token; não apagar fila ao parar.

## 9. Estrutura de arquivos alvo

`[E]` informado no README; `[N]` proposto. Ajustar à árvore real após auditoria.

```text
claude-muse-bridge/
  README.md                       [E]
  CLAUDE_MUSE_CONTEXT_MASTER.md    [N]
  PROMPT_DESENVOLVIMENTO_CLAUDE_MUSE.txt [N]
  .env                            [E, local, nunca versionar]
  .gitignore                      [N, confirmar existência]
  config/env.example              [E]
  config/projects.example.json    [N, allowlist do runner]
  server/bridge_server.py         [E]
  server/run.sh                   [E]
  server/run.ps1                  [N]
  server/queue_store.py           [N, se necessário]
  server/auth.py                  [N, se necessário]
  server/artifacts.py             [N]
  server/events.py                [N, journal de atividade]
  dashboard/server.py             [N, backend localhost]
  dashboard/index.html            [N, interface web]
  dashboard/styles.css            [N]
  dashboard/app.js                [N]
  dashboard/run.ps1               [N]
  dashboard/run.sh                [N]
  queue/inbox|doing|done|blocked   [E]
  claude/mcp_server.py             [E]
  claude/client.py                 [E]
  claude/claude_code_mcp.json      [E]
  claude/CLAUDE.md                 [E]
  claude/runner.py                 [N]
  muse/muse_worker.md              [E]
  muse/poll_remote.py              [E]
  muse/call_claude.py              [E]
  muse/sync_results.py             [N, ou integrar ao poller existente]
  systemd/muse-bridge.service      [E]
  systemd/install.sh               [E]
  systemd/muse-poller.service      [N, ou scheduler suportado pela VM]
  tests/test_bridge.sh             [E]
  tests/test_contract.py           [N]
  tests/test_mcp.py                [N]
  tests/test_sync.py               [N]
  tests/test_security.py           [N]
  tests/test_artifacts.py          [N]
  tests/test_runner.py             [N]
  tests/test_dashboard.py          [N]
  tests/test_events.py             [N]
  docs/API.md                     [N]
  docs/RUNBOOK.md                 [N]
  docs/QA_REPORT.md               [N]
  docs/IMPLEMENTATION_LOG.md      [N]
```

## 10. Configuração e implantação

Inventariar nomes atuais do `.env` antes de adotar novos. Proposta: `MUSE_BRIDGE_URL`, `BRIDGE_BIND_HOST`, `BRIDGE_PORT`, `BRIDGE_TOKEN` (credencial do processo; server usa mapa de papéis separado), `BRIDGE_QUEUE_DIR`, `BRIDGE_POLL_SECONDS`, `BRIDGE_LEASE_SECONDS`, `BRIDGE_HTTP_TIMEOUT`, `BRIDGE_ARTIFACT_DIR`, `CLAUDE_RUNNER_ENABLED=false`, `CLAUDE_PROJECTS_CONFIG`, `DASHBOARD_HOST=127.0.0.1`, `DASHBOARD_PORT=8766`, `DASHBOARD_REFRESH_SECONDS=5`. Definir configuração do proxy somente para destinos da tailnet e conforme conector real. `.env` não é carregado automaticamente por Python stdlib; validar loader existente ou implementar parser seguro e explícito, sem executar conteúdo como shell.

### 10.1 PC (Windows como referência; confirmar ambiente atual)

1. Obter pasta real pelo canal autorizado. Fazer backup/snapshot e revisar Git, serviços e dependências. Confirmar `python --version`, `claude --version`, diretório e variáveis sem imprimir segredos.
2. Configurar credenciais e bind loopback para teste local inicial. Comando de origem: `python server/bridge_server.py` (usar `py -3` se necessário). Validar `Invoke-RestMethod http://127.0.0.1:8765/health`.
3. Mesclar configuração MCP existente do projeto, sem sobrescrever outros servidores. Exemplo **proposto**, substituir caminho e confirmar variáveis suportadas pelo código e versão instalada:

```json
{
  "mcpServers": {
    "claude-muse": {
      "type": "stdio",
      "command": "python",
      "args": ["C:/CAMINHO/claude-muse-bridge/claude/mcp_server.py"],
      "env": {
        "MUSE_BRIDGE_URL": "http://127.0.0.1:8765",
        "BRIDGE_TOKEN": "${BRIDGE_TOKEN}"
      }
    }
  }
}
```

A variável deve estar disponível no processo que inicia o Claude Code; configurar por canal local protegido. Alternativamente usar loader local de segredo. Validar `.mcp.json` com a versão instalada e a aprovação de confiança do projeto. Mesclar `claude/CLAUDE.md` ao contexto do projeto, sem sobrescrever instruções existentes. Verificar `claude mcp list` e `/mcp`, conforme ajuda da versão instalada.
4. Conectar PC à tailnet, identificar IP e liberar somente tráfego autorizado. Alterar bind/proxy conforme seção 3. Testar loopback e tailnet. Criar inicialização persistente com Task Scheduler/serviço aprovado somente após QA; permitir parada e logs, sem privilégios administrativos desnecessários.

### 10.2 VM Muse

1. Inspecionar `/opt/hatch/connectors/tailscale/CONNECTOR.md`, confirmar restrições e proxy. Solicitar a João aprovação do link de `/opt/hatch/bin/tailscale up` se necessário. Não contornar aprovação nem tentar inbound.
2. Configurar `MUSE_BRIDGE_URL` para o IP real da tailnet e porta 8765, ou relay HTTPS. Provisionar token do papel Muse. Verificar se o proxy da porta 3130 é necessário e como deve ser usado. Nunca pressupor o protocolo do proxy.
3. Executar `python3 muse/poll_remote.py` e validar resposta com task de teste. O README informa a saída `{"remote_pending": N, "imported": N}`. Conferir também o retorno remoto de resultado, não só importação.
4. Conferir `systemctl is-active muse-bridge.service`, hook existente e logs sanitizados. Habilitar poll/sync recorrente através de mecanismo efetivamente suportado pelo ambiente; sem duplicar scheduler. Validar wake real. Reinstalar via `systemd/install.sh` se necessário e autorizado, verificando persistência pós-substituição da VM.
5. API Anthropic opcional: João conecta chave no cofre. Teste controlado sem dados sensíveis e com limite de consumo. Não copiar segredo ao PC.

## 11. Plano de execução com gates

| Fase | Desenvolvimento | Gate de saída |
|---|---|---|
| 0 — Descoberta | inventário, leitura dos scripts, backup, mapa de rotas e permissões, baseline | testes existentes executados; divergências e bloqueios documentados |
| 1 — Núcleo | corrigir validação, persistência, claim/lease, idempotência, auth e MCP sem quebrar contratos | testes locais, concorrência, erros e compatibilidade aprovados |
| 2 — Transporte | PC/Tailscale ou relay HTTPS, testar rede nos dois sentidos lógicos | Claude MCP e Muse poll alcançam a mesma bridge central |
| 3 — Delegação real | inbox, wake, worker, heartbeat, outbox, resultado sincronizado | tarefa criada por Claude Code real, executada por Muse real e consultada no PC |
| 4 — Bidirecional | API de modelo opcional; runner Claude Code local read-only e opt-in | tarefa criada pelo Muse e executada no PC com resultado retornado; API testada separadamente se habilitada |
| 5 — Artefatos | upload/download, manifesto, staging, limites, hash | arquivo real trafega em ambos sentidos e hash coincide |
| 5A — Painel localhost (obrigatório) | backend local, dashboard, journal, comunicação, detalhes, conectividade e filtros; iniciar instrumentação na fase 1 | eventos reais nos dois sentidos, estado e resultados reconciliados com a API; Q21–Q28 aprovados |
| 6 — Homologação | segurança, restart, desconexão, carga leve, documentação, operação | todos os testes obrigatórios aprovados; bloqueios não mascarados |

Executar fases sequencialmente; tarefas independentes de documentação/QA podem ocorrer em paralelo sem dependência circular. Se credencial, acesso remoto ou aprovação estiver ausente, realizar o restante localmente, marcar gate remoto como BLOQUEADO e registrar ação exata de João. Não instalar relay pago ou ligar runner automaticamente. Não delegar a implantação ao Muse antes de a bridge estar comprovadamente funcional.

## 12. Plano QA — testes e critérios de aceite

Usar `unittest` e fixtures isoladas; nunca utilizar segredos ou fila de produção nos testes. Rodar baseline `bash tests/test_bridge.sh` em ambiente Bash suportado e adicionar equivalente portátil Python para Windows. Comando alvo: `python -m unittest discover -s tests -p 'test_*.py' -v`. Testes de rede real devem ser explicitamente opt-in e usar payload não sensível. Gerar matriz com PASS/FAIL/BLOCKED/NOT RUN, data UTC, comando, ambiente, evidência e ID da tarefa.

| ID | Teste | Resultado obrigatório |
|---|---|---|
| Q01 | initialize/list/call MCP | host real lista tools e consulta resultado; stdout sem logs |
| Q02 | payload inválido | rejeição sem criar registros inválidos |
| Q03 | POST repetido | mesmo ID para mesma intenção; 409 se payload diferente |
| Q04 | claims simultâneos | apenas um lease ativo para a tarefa |
| Q05 | lease expirado / heartbeat | token antigo não finaliza; política de retry respeitada |
| Q06 | token ausente/inválido, papel incorreto | 401/403 e nenhum efeito |
| Q07 | desconexão antes/depois da publicação | outbox preservada; retry não duplica resultados |
| Q08 | reinício bridge/worker durante claim | fila consistente, recuperação documentada |
| Q09 | Claude → Muse real | mesmo ID em criação, wake, execução e retorno |
| Q10 | Muse → Claude Code real | runner autorizado executa leitura isolada, retorno acessível pelo Muse |
| Q11 | API Anthropic opcional | sucesso controlado ou bloqueio explícito por credencial; não confundir com Q10 |
| Q12 | artefato de ida e volta | bytes e SHA-256 idênticos; arquivo disponível no staging |
| Q13 | traversal, symlink, excesso de tamanho | rejeição sem escrita fora da raiz |
| Q14 | ação externa sem aprovação | bloqueio sem efeitos; aprovação de outra tarefa não serve |
| Q15 | tentativa de loop/redenegação | limite de profundidade e ciclo rejeitados |
| Q16 | logs/segredos | stdout MCP limpo, nenhuma credencial ou payload sensível vazado |
| Q17 | firewall / acesso rede | PC alcançável somente nos caminhos autorizados; sem porta pública indevida |
| Q18 | recuperação de backup | restauração em ambiente isolado mantém IDs/resultados |
| Q19 | runner desativado / projeto fora da allowlist | tarefa não executada; nenhuma alteração indevida |
| Q20 | carga leve sugerida: 10 tarefas de teste | sem perda, execução duplicada indevida ou fila inconsistente |
| Q21 | dashboard local | abre em 127.0.0.1:8766, sem bind público, sem dados fictícios e sem segredo no browser |
| Q22 | fila e detalhes | filtros, contadores e histórico coincidem com API canônica; ambas as direções exibidas |
| Q23 | comunicação real | pedido, atualização e resposta reais correlacionados por task_id/trace_id; emissor e horário corretos |
| Q24 | desconexão / reconexão | dados antigos marcados como desatualizados, cursor recuperado, sem duplicação de eventos |
| Q25 | isolamento e sanitização | acesso remoto negado, Host/Origin indevidos rejeitados, conteúdo HTML malicioso exibido como texto, token não exposto |
| Q26 | restart / paginação | histórico preservado; cursor e dedupe corretos; lacunas sinalizadas |
| Q27 | conectividade e métricas | agentes offline/sem sinal distinguíveis de idle; contagens e latências calculadas a partir de eventos reais |
| Q28 | resultado e artefato | visualização autorizada e referência válida; arquivo ausente indicado corretamente; nenhum caminho local arbitrário acessível |

Aceite final exige Q01–Q10 e Q12–Q28 aprovados no ambiente correspondente; Q11 é condicional ao modo API habilitado. Gates intermediários podem ser aceitos separadamente. Qualquer pendência de rede, credencial ou ambiente deve impedir a declaração de integração bidirecional completa. Medir latência de submit→claim→wake→done em pelo menos 3 tarefas reais; não fixar SLA sem medição. Confirmar pausas e retomadas, consumo, retenção e limites com João.

## 13. Runbook e manutenção

- Health falhou: verificar processo, bind, firewall, URL e rede; distinguir erro local de remoto.
- 401: verificar provisionamento/rotação do token sem exibir valor. 403: papel/escopo/ACL. Timeout: verificar disponibilidade, proxy, tailnet e PC suspenso. Não mudar para bind público como solução.
- Tarefa parada: conferir target, lease, último heartbeat, outbox, hook e logs por task ID. Nunca editar JSON da fila manualmente em operação.
- Resultado local não chega: conferir outbox, token, tentativa e ACK; publicar de forma idempotente ou marcar conflito para revisão.
- Runner ausente: manter tarefa pendente ou bloqueada com diagnóstico, sem abrir sessão por conta própria.
- Rollback: parar admissão e workers, preservar fila/outbox, backup consistente, reverter código/configuração e restaurar schema compatível. Não reexecutar ações externas incertas. Revalidar baseline antes de retomar.
- Atualização da VM: verificar diretórios persistentes, reinstalar unidade conforme README e confirmar hook/poller. Documentar como restabelecer operação sem assumir persistência da VM.

## 14. Entregáveis e governança do contexto

Claude deve entregar mudanças reais no repositório, painel web local funcional e seus scripts de inicialização, scripts de instalação e verificação, configuração exemplo sem segredos, documentação de API/contratos, runbook Windows/Linux, testes automatizados, QA_REPORT e IMPLEMENTATION_LOG. Sempre indicar arquivos alterados e como executar. Não substituir evidência por exemplos fictícios de saída.

Atualizar este Master a cada etapa: versão/data, decisão, motivo, impacto, estado (proposto/implementado/testado local/testado remoto/bloqueado), referência de commit quando existir, teste executado, lacunas e próximo passo. Manter histórico abaixo, sem apagar contexto de decisões anteriores. Registrar apenas identificadores não sensíveis.

### Registro inicial

- 06/12/2026 — v1.0: README analisado; arquitetura invertida preservada; fonte de verdade central, retorno remoto, idempotência, runner reverso e artefatos definidos como propostas. Nenhum código real auditado ou serviço alterado nesta etapa.
- 06/12/2026 — v1.1: João solicitou painel localhost para visualizar tarefas e comunicação Claude ↔ Muse. Incluídos dashboard obrigatório, modelo de eventos, segurança local, fase 5A e Q21–Q28. Porta 8766 e atualização a cada 5 s são propostas ajustáveis. Nenhum painel foi implementado nesta revisão documental.
- 06/12/2026 — v1.2: Repositório original ausente no PC; João autorizou construção do zero compatível com o contrato (opção 3). Implementado e **testado local**: bridge stdlib+sqlite3 (claim atômico, lease, heartbeat, idempotência, journal de eventos transacional, artefatos SHA-256, tokens por papel), MCP com 6 tools, CLI, poller/outbox Muse, runner opt-in desativado, painel 127.0.0.1:8766. 32 testes unittest OK; fluxo real local nos dois sentidos lógicos e painel com dados reais. **Bloqueado**: Q01 host real (login do CLI expirado), Q09/Q10/Q12/Q17/Q23–Q24 reais (Tailscale, token Muse, runner), Q11 (chave API). Divergência: código e hook da VM não auditados. Detalhes: docs/QA_REPORT.md, docs/IMPLEMENTATION_LOG.md. Próximo: fases 2–3 após ações de João.
- (v1.1) Próximo passo: Fase 0, localizar repositório real e executar baseline. Pendências humanas: aprovar Tailscale/conectividade, provisionar tokens por canal seguro, decidir se modo API e runner reverso serão ativados, aprovar eventual relay pago.

## 15. Referências técnicas

Fonte de fatos do ambiente: `README da bridge.md` (06/12/2026). As demais regras, endpoints, limites e módulos são propostas de engenharia; verificar contra código e ambiente reais. Referências oficiais para validar sintaxe e comportamento, consultadas em 06/12/2026:

- Claude Code, MCP: https://code.claude.com/docs/en/mcp
- Claude Code, configuração e permissões: https://code.claude.com/docs/en/settings
- Claude Code, execução programática: https://code.claude.com/docs/en/headless
- MCP Python SDK, conexão ao host e stdio: https://py.sdk.modelcontextprotocol.io/get-started/real-host/
- MCP, especificação: https://modelcontextprotocol.io/specification/

Consultar a documentação correspondente à versão instalada antes de selecionar flags, formato de mensagens ou SDK. O README é autoridade para as restrições específicas da VM; documentação genérica não substitui a inspeção do conector local.


## 16. Painel de observabilidade local — Claude ↔ Muse (requisito obrigatório v1.1)

### 16.1 Objetivo e implantação

Construir uma interface web operacional no PC de João para acompanhar a bridge sem depender do terminal nem abrir as sessões dos agentes. URL padrão proposta: **http://127.0.0.1:8766** (localhost). A porta 8765 continua reservada à bridge HTTP. O painel deve funcionar tanto com bridge local quanto com relay remoto: o backend local consulta a mesma fonte canônica via API autenticada; o navegador nunca se conecta diretamente ao Muse ou ao relay. Nenhuma porta inbound adicional na VM. Entregar aplicação real, não protótipo estático. Priorizar Python 3 stdlib, HTML5, CSS e JavaScript nativo, sem CDN ou build obrigatório. Adaptar a estrutura à auditoria do repositório.

```mermaid
flowchart LR
    J[João no navegador] -->|loopback:8766| UI[Dashboard + backend local]
    UI -->|API autenticada, leitura| B[Bridge canônica:8765 ou relay HTTPS]
    C[Claude Code / runner] <-->|MCP / HTTP| B
    M[Muse / worker] <-->|poll / sync outbound| B
    B --> E[Journal durável de eventos]
    E --> B
```

### 16.2 Interface e direção visual

Interface desktop-first e responsiva para uso em janela pequena: tema escuro neutro, contraste acessível, tipografia legível, Claude em terracota e Muse em verde/azul como diferenciação visual (não depender só de cor). Sidebar com Visão Geral, Tarefas, Comunicação, Atividades e Diagnóstico. Cabeçalho com última sincronização, ambiente (local/relay), status da bridge e dos agentes. Dados reais, estados vazios úteis, avisos de erro e reconexão. Não confundir dados de demonstração com produção; fixtures somente no modo teste explicitamente identificado.

| Tela | Funcionalidades obrigatórias |
|---|---|
| Visão Geral | Total, pendentes, em execução, concluídas e bloqueadas; contagem por direção; últimas atividades; tempos medidos de fila e execução; período selecionável |
| Tarefas | Lista e visualização por status; busca por ID/título; filtros por origem, destino, projeto, prioridade, estado e período; ordenação; paginação; seleção preservada ao atualizar |
| Detalhe da tarefa | ID, objetivo, contexto autorizado, critérios de aceite, executor, status, tentativas, progresso informado, timestamps, dependências, resultado, erros e artefatos; linha do tempo correlacionada |
| Comunicação | Feed em formato de conversa Claude ↔ Muse, com balões alinhados por emissor, destinatário, horário, tipo e referência da tarefa; filtros por direção, projeto e thread; visualizar solicitação, atualização pública, resposta, pedido de revisão, bloqueio e conclusão |
| Atividades | Timeline cronológica de eventos técnicos (criação, claim, wake confirmado, heartbeat resumido, execução, publicação, ACK, retry, bloqueio, sincronização e mudança de conexão); filtros por task_id/trace_id, agente e nível |
| Diagnóstico | Estado e latência da bridge, último poll/heartbeat por componente, hook, runner, outbox, erros recentes sanitizados, última atualização e indicador de dados desatualizados |

Na comunicação, diferenciar mensagem do agente de evento técnico e distinguir conteúdo realmente transmitido de conteúdo gerado localmente para exibição. Exibir somente mensagens de tarefa e atualizações explicitamente publicadas na bridge; não capturar raciocínio privado, conversas internas completas, histórico de outros projetos, credenciais ou logs brutos. Não criar a impressão de conversa em tempo real quando se trata de polling. Sem botão de enviar mensagens, cancelar, reenviar ou aprovar no MVP: painel de observação somente leitura. Controles operacionais poderão ser propostos separadamente após autorização, RBAC e QA.

### 16.3 Contrato de eventos e comunicação

Instrumentar eventos desde a fase 1, tanto nas rotas centrais quanto nos pontos reais de execução de cada agente. O estado da tarefa continua sendo canônico; o journal é histórico/auditoria e não uma segunda fila. Eventos de mutação devem ser gravados de maneira recuperável e reconciliável com a mudança de estado (transação se SQLite, journal/outbox com recuperação se file-backed). Não gerar evento de wake, execução ou ACK com base em mera intenção de executar. Eventos remotos precisam de publicação autenticada e idempotente, escopo de tarefa e tentativa, retry por outbox e confirmação.

```json
{
  "event_id": "uuid-estavel-na-origem",
  "sequence": 123,
  "task_id": "uuid-da-tarefa",
  "trace_id": "uuid-do-fluxo",
  "thread_id": "uuid-do-fluxo-ou-conversa-de-tarefa",
  "attempt": 1,
  "actor": "claude",
  "recipient": "muse",
  "kind": "message",
  "type": "task.requested",
  "occurred_at": "2026-12-06T15:00:00Z",
  "received_at": "2026-12-06T15:00:01Z",
  "summary": "Solicitação de revisão de documentação",
  "body": "Contexto público autorizado da tarefa",
  "visibility": "operator",
  "metadata": {}
}
```

Exemplo de schema proposto, não evento real. `kind=message|activity`; atores autorizados `claude|muse|bridge|runner|operator`, identificados pela credencial/componente, não por identidade arbitrária enviada no payload. `recipient` pode estar ausente para evento técnico. `sequence` monotônica atribuída na bridge; ordem de sincronização por sequência de recebimento, com horário de ocorrência preservado para leitura. Deduplicar por emissor autenticado e `event_id`; payload divergente com mesmo ID retorna conflito. Eventos imutáveis na operação normal, retenção autorizada e histórico paginado. Tipos iniciais: `task.requested`, `task.claimed`, `worker.wake_confirmed`, `task.progress`, `task.message`, `task.result`, `task.blocked`, `task.retry`, `sync.ack`, `agent.heartbeat`. Não transformar heartbeat em centenas de balões; agrupar ou resumir na timeline. Sem percentual de progresso inventado: quando o executor não reportar progresso numérico, mostrar estado e atividade mais recente.

### 16.4 API e atualização da interface

Adicionar ou adaptar após auditoria, sem quebrar rotas existentes:

| Método / rota na bridge | Finalidade |
|---|---|
| GET /events?after=...&limit=...&task_id=... | journal paginado, cursor estável, filtros e indicação de histórico truncado |
| POST /task/{id}/events | publicação idempotente de mensagem/atividade pelo principal autorizado e tentativa válida |
| GET /agents/status | último sinal por componente, bridge/poller/worker/runner; informações sanitizadas |
| GET /metrics?from=...&to=... | agregados consistentes com estados e período; definir timestamp usado para cada métrica |

Usar também GET /tasks, GET /task/{id}, GET /result/{id} e artefatos já previstos. O backend dashboard oferece somente endpoints de leitura explicitamente mapeados (ex.: `/api/tasks`, `/api/tasks/{id}`, `/api/events`, `/api/agents`, `/api/metrics`); não implementar proxy HTTP genérico. O browser consulta URLs relativas na mesma origem. A credencial do operador de observação fica no processo servidor local, com escopo read-only e sem permissões de aprovação. Downloads devem ser autorizados por ID de artefato, nunca por path arbitrário.

Atualizar a interface a cada 5 s (configurável), com polling incremental por cursor; carregar snapshot inicial e histórico paginado, reconciliar periodicamente estados, deduplicar por ID e não perder filtros/seleção. Definir timeout, backoff e recuperação ao reconectar; evitar requisições simultâneas sobrepostas. Se cursor expirar por retenção, sinalizar lacuna e recarregar snapshot, sem inventar registros. Mostrar data/hora local com timezone e armazenar UTC. SSE é evolução opcional após MVP; não é condição para entrega. A velocidade da interface não altera o intervalo real de execução/polling do Muse. Estado offline/atrasado deve considerar cadência configurada; sem telemetria, mostrar "sem sinal", não "online". Agente sem tarefas pode estar disponível, e runner desabilitado deve ser identificado separadamente. Métricas usam eventos confirmados, sem estimar duração ausente; apresentar denominador e período.

### 16.5 Segurança e privacidade específicas

Bind estrito em `127.0.0.1`, porta 8766, não na interface Tailscale. Validar Host e origem esperados, não habilitar CORS amplo, exigir proteção de sessão local do operador (especialmente em PC compartilhado), proteger requisições por sessão de mesma origem e bloquear métodos de mutação. Usar sessão expirada/revogável e cookie HttpOnly/SameSite quando aplicável, sem colocar credenciais em URL, JavaScript, localStorage ou HTML. A autenticação do navegador não substitui a credencial read-only do backend. Aplicar CSP restritiva, renderização de mensagens como texto seguro, limites/paginação, sem execução de HTML ou links arbitrários oriundos de tarefas; downloads com cabeçalhos seguros e autorização por ID. Nunca oferecer leitura de arquivos do PC ou VM por caminho informado pelo browser. Redigir segredos no produtor de eventos e novamente no backend antes da exibição. Logs, cache e journal seguem política de retenção e acesso do Master. Sem exposição pública ou acesso remoto ao painel por padrão.

### 16.6 Implementação, execução e aceite

1. Fase 0: auditar eventos/estado disponíveis e registrar lacunas; definir IDs, schema e mapeamento de transições.
2. Fase 1: implementar journal durável e testes de recuperação junto ao núcleo; instrumentar integração nas fases 2–5.
3. Fase 5A: implementar backend local read-only, layout, páginas, filtros, detalhes, feed e diagnóstico; conectar a API real e testar dados vazios, falhas, cursor e reconexão.
4. Entregar `dashboard/run.ps1` e `dashboard/run.sh` com instruções Windows/Linux, configuração de URL/token sem segredo versionado, checagem de porta e parada segura. Comando alvo a confirmar após implementação: `python dashboard/server.py`, depois abrir `http://127.0.0.1:8766`. Não abrir a porta na Internet; manter bridge e dashboard como processos separados.
5. Homologar Q21–Q28 e integrar ao QA_REPORT. Teste de demonstração obrigatório: Claude cria tarefa real para Muse, painel mostra solicitação e estados confirmados, Muse publica resposta e Claude consulta; repetir sentido Muse → Claude Code quando runner autorizado. Verificar também desconexão durante execução e sincronização posterior sem duplicatas. Registrar IDs, horários, capturas sanitizadas e evidências de ambos sentidos. Se rede/runner não disponíveis, marcar homologação remota BLOCKED e separar teste local de funcionamento real.

**Critério de entrega:** João consegue abrir o painel local, acompanhar a comunicação pública e as atividades reais de Claude e Muse por tarefa, distinguir falha de conexão de falta de atividade e consultar resultados sem abrir o terminal. Não é aceitável apresentar dados mockados como execução real, expor segredos ou declarar integração completa antes dos gates remotos. O painel faz parte do produto, não é melhoria opcional.
