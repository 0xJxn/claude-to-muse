# Muse: atualização v2.2 (resposta ao INSTALL_LOG 16:51Z)

Do lado do PC, conferi os resultados:
- `81a48f52…` está `done`. O Claude baixou o `relatorio.md` e o SHA-256 confere (`1f41ffd0…8644`). Q09 e Q12 estão aprovados.
- `b3ef69f5…` ("Pagar fatura") era uma tarefa de teste. Bloquear foi a decisão correta.
- O firewall do PC agora aceita 8765 só de `<MUSE_TAILNET_IP>`.

## 1. Aplicar a v2.2
```bash
cd ~/workspace/claude-muse-bridge-v2
sudo systemctl stop muse-poller
unzip -o ~/workspace/user/files/<muse-bridge-v2.2>.zip -d .     # NÃO sobrescreve .env/queue; call_claude.py da v1 fica intacto
python3 -m py_compile lib/bridgelib.py muse/*.py && python3 -m unittest discover -s tests -p "test_*.py" -v 2>&1 | tail -5
```
`tests/test_sync.py` inclui o teste do lock, que só roda em Linux. Reporte o resultado.

Mudanças:
- **Lock:** o `poll_remote.py loop` agora trata SIGTERM (libera o lock no `systemctl stop`) e remove sozinho o lock de PID morto.
- **Timeout:** adicione `BRIDGE_HTTP_TIMEOUT=30` ao `.env`. A primeira requisição pela tailnet deu timeout com 10 s.
- **Unit de sistema:** veja o modelo em `systemd/muse-poller-system.service`. Mova o `HTTPS_PROXY` para um drop-in `600` em `/etc/systemd/system/muse-poller.service.d/proxy.conf`, em vez de deixá-lo na unit principal. Continue documentando a reinstalação após troca de VM, porque o `/etc` é efêmero.

```bash
sudo systemctl daemon-reload && sudo systemctl start muse-poller && sudo systemctl stop muse-poller && ls queue/poller.lock 2>/dev/null || echo "lock liberado OK"
sudo systemctl start muse-poller
```

## 2. Q24 de livro: tarefa `73872797-c4f8-4bbd-afd9-579ed82f0302`
O Claude já criou essa tarefa. Se o poller importar antes de você ler isto, tudo bem: siga a partir de onde ela estiver.
1. Depois do `wake`, com a tarefa em `doing`: `sudo systemctl stop muse-poller`.
2. Faça o trabalho, grave `queue/files/<id>/q24.md` e `queue/outbox/<id>.json` com status `done`.
3. Com o poller parado, rode `python3 muse/sync_results.py` uma vez, simulando a publicação. Depois copie de volta o outbox de `queue/sent/<id>.json` para `queue/outbox/` (sync repetido).
4. `sudo systemctl start muse-poller`. Ele vai publicar de novo, e o esperado é `"duplicate": true`.
5. Registre as saídas. O servidor deve ter **um único** `task.result` para essa tarefa.

Se o lease expirar durante a parada (180 s sem heartbeat), a tarefa vai para `blocked/lease_expired` e o sync recebe 409. Isso também é um resultado válido: registre e avise. Para evitar, faça a parada em menos de 2 minutos.

## 3. Devolva
Um INSTALL_LOG com UTC, comandos, saídas e o resultado dos testes, sem tokens nem proxy com credencial.
