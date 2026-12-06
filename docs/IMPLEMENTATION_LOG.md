# Implementation log

## 2026-12-06: Fases 0, 1, 5, 5A (local)
- **Fase 0:**
  - O repositório original não foi encontrado no PC: `Desktop\claudemuse` estava vazio, e as buscas em Desktop, Downloads e Documents não acharam nada.
  - João escolheu a opção 3: construir do zero, compatível com o contrato documentado.
  - **Divergência:** o código da VM (`poll_remote.py`, hook, `muse-bridge.service`, `test_bridge.sh`) não foi auditado. Ao copiar este repositório para a VM, é preciso reconciliar o hook existente com `muse_worker.md` e substituir ou desativar a fila local antiga, para evitar dois escritores.
- **Decisão sqlite3 (stdlib):**
  - claim atômico, idempotência por índice único e evento gravado na mesma transação da mudança de estado;
  - substitui `queue/inbox|doing|done|blocked` como fonte canônica no servidor;
  - essas pastas continuam existindo como espelho do Muse.
- **Tokens por papel** (`BRIDGE_TOKEN_<ROLE>`): o `BRIDGE_TOKEN` legado só é aceito com `BRIDGE_LEGACY_ROLE` explícito.
- **Aprovação humana** não foi implementada: `external_effects`/`approval_required` bloqueiam por padrão (Master §8).
- **Painel:** login local por link de uso único com cookie HttpOnly/SameSite=Strict. O token observer fica só no backend.
- **Runner:** desativado por padrão, read-only (Read/Glob/Grep), `--strict-mcp-config`, sem tokens da bridge no ambiente da sessão.
- **Testes:** 32 testes unittest, todos aprovados. Evidências em `QA_REPORT.md`.
- **Dados de teste criados na base local `data/`:** 4 tarefas (simulação local, `project_id=local-sim`). Uma tem o título "Pagar fatura", mas é só uma tarefa de teste, sem flag de efeito externo e sem nenhum efeito real.

## Pendências de João (bloqueiam a homologação)
1. `claude auth login` no PC (o CLI headless está com o login expirado) → reexecutar Q01 com o host real.
2. Aprovar o `tailscale up` da VM e conectar o PC à tailnet; definir o bind e a regra de firewall (RUNBOOK §PC.5) → Q17.
3. Copiar este repositório para a VM e provisionar `BRIDGE_TOKEN_MUSE` por canal seguro (sem chat) → Q09, Q12, Q23, Q24 reais.
4. Decidir se o runner será habilitado (projeto de teste em `config/projects.json`) → Q10.
5. Decidir sobre o modo API e a chave em `custom.anthropic` → Q11.

## Próximo passo
Fases 2 e 3 (transporte e delegação real) assim que os itens 2 e 3 forem resolvidos.

## 2026-12-06: v2.1 (resposta ao INSTALL_LOG do Muse)
- `bridgelib.tailnet_proxy`: para hosts em 100.64.0.0/10, deriva o proxy do túnel a partir do `HTTPS_PROXY` do runtime, trocando a porta para :3130. Nada é gravado em disco. Corrige uma regressão em relação à v1. Coberto por `tests/test_proxy.py`.
- `systemd/muse-poller.service` virou unit de usuário com `WorkingDirectory=%h/workspace/claude-muse-bridge-v2`; `/opt` e `/etc` são efêmeros na VM.
- O modo API do Muse continua com o `call_claude.py` da v1 (surrogate do cofre).
- O hook v1 será reapontado para a fila v2 com o novo prompt (MUSE_SETUP §5) depois que houver conectividade.
- PC na tailnet: `<PC_TAILNET_IP>` (`<pc-hostname>`). A bridge agora escuta em `127.0.0.1,<PC_TAILNET_IP>` (`BRIDGE_BIND_HOST` aceita lista e os dois endereços compartilham o mesmo Store).
- Firewall: regra `muse-bridge tailnet 8765`, de entrada, TCP 8765, LocalIP <PC_TAILNET_IP>, RemoteIP 100.64.0.0/10, interface Tailscale. Quando a VM entrar na tailnet, restringir ao IP dela.
- VM na tailnet: `muse` <MUSE_TAILNET_IP>. Regra de firewall restrita a RemoteIP <MUSE_TAILNET_IP> (Q17, lado PC).
- v2.2: lock do poller (SIGTERM + PID morto), unit de sistema modelo, timeout 30 s recomendado. Q09/Q12 reais PASS (81a48f52). Tarefa Q24 real: 73872797-c4f8-4bbd-afd9-579ed82f0302.

## 2026-12-06: v2.3 e publicação
- O papel `claude` agora também executa `target=claude` pelo MCP (`muse_inbox`, `answer_muse_task`, `message_muse`). Com isso o Muse→Claude funciona sem runner, com uma sessão real do Claude Code respondendo.
- Q24 de livro: o Muse parou e religou o poller durante o `doing` e o servidor registrou um único `task.result`. **PASS (real).**
- Transferência de arquivo pela bridge: o pacote v2.3 foi enviado ao Muse como artefato (base64 `.txt`, com SHA-256 do zip informado). O Muse fez o claim e confirmou o wake, e está aguardando a confirmação do operador antes de aplicar. Esse comportamento é esperado: conteúdo vindo de outro agente é tratado como dado.
- Setup simplificado: `setup.py pc`, `start.ps1`/`start.sh` e `muse/install.sh`. Novo comando `poll_remote.py fetch`.
