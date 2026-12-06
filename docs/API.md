# API da bridge (schema_version 1)

Auth: `Authorization: Bearer <token do papel>`. Papéis: `claude` (cria tarefas p/ muse; também executa target=claude via MCP `answer_muse_task`), `muse` (executa target=muse; cria p/ claude), `runner` (executa target=claude automaticamente, opt-in), `operator` (retry), `observer` (leitura total, usado pelo painel). Identidade vem do token; `created_by`/`actor` do payload são ignorados. `X-Component` opcional (ex.: `poller`) alimenta `/agents/status`.

Erros: `{"error":{"code","message","retryable"},"request_id"}`; header `X-Request-Id`.

| Rota | Quem | Notas |
|---|---|---|
| GET /health | público | sem segredos |
| POST /task | claude, muse | `title`,`objective` obrigatórios; `context, inputs, acceptance_criteria, priority(low/normal/high), project_id, idempotency_key, parent_task_id, retry_safe, external_effects, approval_required`. 201 criada / 200 mesma intenção / 409 chave reutilizada c/ payload diferente. `external_effects` ou `approval_required` → nasce `blocked` (sem mecanismo de aprovação ainda). Limites: profundidade 2, 3 filhas, ciclo rejeitado |
| GET /tasks?target&status&created_by&project_id&q&limit&cursor | todos (escopo próprio; observer/operator tudo) | `next_cursor` |
| GET /task/{id} | solicitante, executor, observer | 404 se fora do escopo |
| POST /task/{id}/claim | executor do target | atômico; retorna `lease_token` (só aqui), `attempt` |
| POST /task/{id}/heartbeat | executor | `{lease_token, progress?}` renova lease |
| POST /task/{id}/result | executor | `{lease_token, status: done/blocked, result, artifacts:[ids], error, result_files}`; replay idêntico → `duplicate:true`; divergente → 409 |
| POST /task/{id}/retry | operator | só `blocked` sem aprovação pendente |
| GET /result/{id} | solicitante/executor | compatível com v1 |
| POST /task/{id}/events | claude, muse, runner | `{event_id, type ∈ task.message/task.progress/worker.wake_confirmed/review.requested, summary, body, lease_token?}`; dedupe por (ator, event_id) |
| GET /events?after&limit&task_id | todos (filtrado) | cursor `next_after`, `has_more`, `truncated` |
| GET /agents/status, GET /metrics?from&to | observer, operator | métricas: fila = claimed_at−created_at; execução = finished_at−claimed_at |
| POST /task/{id}/artifacts?name=x.md | executor (com `X-Lease-Token`) ou solicitante (só em pending) | corpo bruto; .txt .md .json .csv .diff .patch .log; 20 MiB/arquivo, 50 MiB/tarefa |
| GET /task/{id}/artifacts/{artifact_id} | autorizados | `X-Artifact-Sha256`, `attachment` |

Estados: `pending → doing → done | blocked`; lease expirado → `pending` só se `retry_safe` e houver tentativas, senão `blocked/lease_expired`.

## MCP (claude/mcp_server.py)
`delegate_to_muse`, `get_muse_result`, `list_muse_tasks`, `get_muse_task_status`, `download_muse_artifact` (staging/<task_id>/, SHA-256, sem sobrescrever), `muse_inbox`, `answer_muse_task`, `message_muse` e `bridge_health`. JSON-RPC 2.0, protocolos 2025-06-18/2025-03-26/2024-11-05, logs só em stderr.
