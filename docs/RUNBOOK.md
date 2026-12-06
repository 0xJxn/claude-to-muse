# Runbook

## PC (Windows)
1. `.env` a partir de `config/env.example`. Restrinja a ACL: `icacls .env /inheritance:r /grant:r "$env:USERNAME:F"`.
2. Bridge: `powershell -File server\run.ps1`. Verifique com `Invoke-RestMethod http://127.0.0.1:8765/health`.
3. Painel: `powershell -File dashboard\run.ps1`, depois abra o link `http://127.0.0.1:8766/login?t=...`. O link vale uma vez. Para gerar outro, reinicie o painel.
4. MCP: mescle `claude/claude_code_mcp.json` no `.mcp.json` do projeto, ajustando o caminho. Confira com `claude mcp list` / `/mcp`.
5. Tailscale (topologia A, só após aprovação de João):
   - Defina `BRIDGE_BIND_HOST=<IP tailnet do PC>`.
   - Crie uma regra de firewall que aceite 8765 apenas da interface Tailscale/IP da VM: `New-NetFirewallRule -DisplayName "muse-bridge tailnet" -Direction Inbound -LocalPort 8765 -Protocol TCP -RemoteAddress <IP_VM_tailnet> -Action Allow`.
   - O MCP passa a usar `MUSE_BRIDGE_URL=http://<IP tailnet>:8765`.
   - Bind `0.0.0.0` é recusado, a menos que se defina `BRIDGE_ALLOW_WILDCARD_BIND=1`. Não faça isso.
6. Runner (só com autorização):
   - Crie `config/projects.json` a partir do exemplo.
   - Defina `CLAUDE_RUNNER_ENABLED=true` e `CLAUDE_BIN=<caminho do claude.exe>`. Em instalações npm o caminho é `%APPDATA%\npm\node_modules\@anthropic-ai\claude-code\bin\claude.exe`; não use o `.cmd`.
   - Rode `python claude/runner.py loop`.
   - O Claude CLI precisa estar autenticado (`claude auth login`).

## VM Muse (Linux)
1. Leia `/opt/hatch/connectors/tailscale/CONNECTOR.md`. Peça a João a aprovação do `tailscale up`. Nunca abra inbound.
2. Na VM, o `.env` contém apenas `MUSE_BRIDGE_URL=http://<IP tailnet do PC>:8765`, `BRIDGE_TOKEN_MUSE=...` e, se o conector exigir, `BRIDGE_HTTP_PROXY`.
3. Teste com `python3 muse/poll_remote.py poll`. Resultado esperado: `{"remote_pending": N, "imported": N}`.
4. Recorrente: `systemd/muse-poller.service` (`loop` = poll + heartbeat + sync). Mantenha um único poller; o lock fica em `queue/poller.lock`.
5. Worker: siga `muse/muse_worker.md` (wake → execução → outbox).

## Diagnóstico
- **health falha:** verifique processo, bind, firewall e PC suspenso. Não troque para bind público.
- **401/403:** token do papel errado ou ausente. Nunca imprima o valor.
- **Tarefa parada:**
  - Confira lease e último heartbeat no painel (Tarefas → detalhe → Lease até) e em Diagnóstico.
  - Lease expirado vira `blocked/lease_expired`.
  - Revise e use `POST /task/{id}/retry` com o token operator.
- **Resultado não chega:** veja `queue/outbox` na VM. `sync_results.py` é idempotente: o mesmo lease e payload produz `duplicate:true`.
- **`LEASE LOST` no log:** pare a execução. Os dados ficam em `queue/blocked/*.lost-lease.json` para reconciliação.
- **Backup:** pare a bridge e copie `data/` (`bridge.db`, `-wal`, `artifacts/`). Também funciona a quente: `sqlite3 data/bridge.db ".backup bk.db"`.
- **Restore:** pare a bridge, substitua `data/` e reinicie. A reconciliação no boot expira leases vencidos.
- **Rollback:** pare bridge e workers, preserve `data/` e as filas, depois reverta o código. Não reexecute ações externas.
