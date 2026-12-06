# QA Report — 2026-12-06 (UTC)

Ambiente: Windows 10 Pro, Python 3.14.3, Claude Code 2.1.319. Todos os testes rodaram em ambiente **local** do PC. A VM Muse não foi acessada.

## Comandos executados
- `python -m unittest discover -s tests -p "test_*.py"` → **Ran 32 tests, OK** (~48 s).
- Bridge real em 127.0.0.1:8765 e painel real em 127.0.0.1:8766, ambos com `.env` local de tokens aleatórios.
- Fluxo real local, executado com os scripts de produção:
  - `client.py delegate` e `poll_remote.py poll|wake|message|heartbeat`;
  - `sync_results.py` e `client.py result|download`;
  - `poll_remote.py delegate` e `runner.py once`.
  - A fila Muse foi simulada em `data/muse-sim-queue`, no PC.
- `claude -p ... --mcp-config` (host real) → falhou: `Failed to authenticate: this login reached its time limit` (o CLI headless está sem login válido).
- Backup/restore: `sqlite3.backup` da base viva → Store isolada; os IDs e estados das 4 tarefas coincidem e os 13 eventos foram preservados.

## Matriz
| ID | Status | Evidência |
|---|---|---|
| Q01 | PASS (host real) | Sessão Claude Code do app desktop carregou `.mcp.json`, listou 6 tools; bridge_health, delegate_to_muse, get_muse_result, get_muse_task_status, list_muse_tasks OK; task `81a48f52-2482-4dff-83ff-42fb139db233`. Protocolo também em `test_mcp` |
| Q02 | PASS local | `test_q02_invalid_payload` (7 payloads → 4xx, nenhum registro) |
| Q03 | PASS local | `test_q03_idempotency` (mesmo ID; 409 com payload diferente) |
| Q04 | PASS local | `test_q04_concurrent_claims` (10 threads → 1 lease, 9×409) |
| Q05 | PASS local | `Lease.test_q05_*` (token antigo recusado; blocked/lease_expired; retry → attempt 2) |
| Q06 | PASS local | `test_q06_auth_and_roles` (401 sem token; 403 por papel; sem efeito) |
| Q07 | PASS local | `test_q07_disconnect_before_and_after_publish` (outbox preservada; replay `duplicate:true`; 1 único `task.result`) |
| Q08 | PASS local | `test_q08_restart_during_claim` (restart com lease ativo → conclui com o mesmo lease) |
| Q09 | PASS (real) | 2026-12-06 16:45–16:47Z: Muse real (VM <MUSE_TAILNET_IP>) importou `81a48f52-2482-4dff-83ff-42fb139db233` via tailnet, wake (seq 17), message (seq 18), result done; mesmo ID consultado no PC |
| Q10 | **BLOCKED** (real) / PASS local (binário fake) | `test_q10_local_fake_binary`: runner roda no cwd da allowlist, ferramentas read-only, tokens fora do env da sessão. Real: runner desativado por política + CLI sem login. Tarefa real `c13abc56-…` (Muse→Claude) segue `pending` |
| Q11 | BLOCKED | `ANTHROPIC_API_KEY` não provisionada na VM; `call_claude.py` sai com código 2 "BLOCKED" |
| Q12 | PASS (real Muse→Claude) / PASS local (Claude→Muse) | `relatorio.md` 1477 B publicado pelo Muse; baixado no PC para `staging/81a48f52…/` com SHA-256 `1f41ffd0…8644` idêntico. Upload Claude→Muse real ainda não exercitado |
| Q13 | PASS local | `test_q13_traversal_types_size` (`../` → basename; .exe/.zip/.sh/oculto → 422; >20 MiB → 413/abort sem gravar; lease inválido → 409) |
| Q14 | PASS local + real | `test_q14_*`; tarefa real `80c866d3-…` nasceu `blocked/approval_required` e não aparece para claim |
| Q15 | PASS local | `test_q15_depth_cycle_children` (profundidade 2, ciclo, 3 filhas) |
| Q16 | PASS local | `test_q16_secrets_redacted`, `test_q16_stdout_clean_on_errors` |
| Q17 | PASS (lado PC) | bridge em 127.0.0.1 + <PC_TAILNET_IP>; regra `muse-bridge tailnet 8765` LocalIP <PC_TAILNET_IP>, RemoteIP <MUSE_TAILNET_IP>, interface Tailscale; sem bind 0.0.0.0. Varredura externa não executada |
| Q18 | PASS local | backup/restore isolado (ver acima) |
| Q19 | PASS local + real | `test_q19_disabled_and_allowlist`; real: `runner.py once` → `{"enabled": false, "processed": 0}` |
| Q20 | PASS local | `test_q20_light_load` (10 tarefas, 3 workers, sem perda nem duplicação) |
| Q21 | PASS local + real | bind 127.0.0.1; sessão via link único; CSP; nenhum token no HTML/JS/API (`test_q21_*`) |
| Q22 | PASS local + real | `test_q22_q23_*` (IDs do painel = API canônica); captura real: 4 tarefas, contadores por direção |
| Q23 | PASS (real) | pedido (claude) → wake/message/result (muse) correlacionados por task_id/trace_id no painel |
| Q24 | PARCIAL (real) | stop/start do poller com tarefas finalizadas não duplicou resultado; teste de livro pendente na tarefa `73872797-c4f8-4bbd-afd9-579ed82f0302`. Bug do lock stale corrigido em v2.2 |
| Q25 | PASS local | Host 421, Origin/Sec-Fetch 403, mutação 405, path traversal 404, HTML entregue como dado, sem `innerHTML` |
| Q26 | PASS local | histórico e sequência preservados após restart |
| Q27 | PASS local + real | `/agents/status` por componente; o painel distingue ativo/atrasado/sem sinal/runner desativado (captura real) |
| Q28 | PASS local | download só por artifact_id referenciado; arquivo ausente → 410 |

## Aceite
A integração bidirecional real **não** está concluída. Os gates remotos (fases 2–4 e 5 real) estão BLOCKED pelas ações pendentes de João listadas em `IMPLEMENTATION_LOG.md`. O baseline legado `tests/test_bridge.sh` não foi executado (NOT RUN): o código original não estava disponível.

## Evento real relevante
- `b3ef69f5-…` ("Pagar fatura", tarefa de teste sem dados) foi **bloqueada pelo Muse** com `missing_information`, sem execução: comportamento correto de segurança (Q14 no executor).
