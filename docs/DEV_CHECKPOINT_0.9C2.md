# Checkpoint 0.9C.2 — 2026-08-26

## Causa de startup comprovada

O `lifecycle.jsonl` da execução manual em `%LOCALAPPDATA%\\LobiStitch\\online\\logs` registrou dois `STARTING` que morreram com `exit_code: 8`. Ambos usaram o JRE privado, o JAR pinado e portas distintas, mas o mesmo `data_dir`:

`C:\\Users\\Usuário\\AppData\\Local\\LobiStitch\\online\\data`

O tail de `server.out` prova `org.h2.mvstore.MVStoreException: The file is locked` para `database.mv.db`, seguido de `LocalSourceSetupFailure`. Havia um Java LobiStitch já vivo sob esse mesmo home (PID 21052, iniciado antes da tentativa). Portanto a regressão é concorrência entre processos Suwayomi sobre o mesmo H2, não JRE/JAR/porta.

## Evidência preservada

- Logs manuais: `%LOCALAPPDATA%\\LobiStitch\\online\\logs\\lifecycle.jsonl` e `server.out`.
- Cenário A limpo passou: PID 11700, porta 58140, `STARTING -> RUNNING -> STOPPING -> STOPPED`.
- Cenário B usado passou em cinco ciclos dentro do mesmo manager; isso não cobria ownership entre instâncias de aplicativo.

## Mudanças já implementadas

- `lobistitch/online/engine.py`: `LifecycleState`, `lifecycle.jsonl`, PID/porta/comando/data dir/exit-code/tail diagnóstico e eventos UI de suporte.
- `lobistitch/ui/online_import.py`: correlation id de diálogo e eventos de download/incorporação/callback/fechamento; instrumentação sem mudança de lifecycle.
- Hotfix anterior de callback de incorporação está presente.
- Identidade visível foi normalizada para `LobiStitch 0.9 Beta 3`.

## Testes executados

- Focados de lifecycle/UI: 23 aprovados após a instrumentação.
- Última suíte completa anterior à descoberta: 373 aprovados (em dois blocos por limitação conhecida do runner combinado).

## Próximo passo exato

Implementar ownership persistente e seguro entre instâncias: gravar runtime state atômico com PID/porta/root ao spawn; numa nova instância, validar que o PID persistido é o Suwayomi do mesmo root e reutilizar sua porta se GraphQL estiver ready, sem matar processo desconhecido. Limpar estado stale quando PID não existir. Depois adicionar regressões para runtime state vivo/stale e executar os testes direcionados antes da suíte completa.

## Continuação implementada nesta sessão

- `OnlineEngineManager` agora grava `runtime.json` atômico ao criar um processo próprio e o remove quando esse mesmo manager o encerra.
- Um novo manager reaproveita apenas uma porta GraphQL saudável cujo PID, JAR e `data_dir` coincidam com o estado persistido; PID morto ou metadata incompatível é removido como stale. Ele não mata nem assume processos desconhecidos.
- Testes focados passam: 16 em `test_online_mvp09a.py`, incluindo runtime próprio saudável sem segundo `Popen` e estado stale removido.
- A busca estática do fluxo pós-importação provou que `_finish_online_page_import()` apenas invalida o plano e abre `Preparar`; ela não chama `_analyze()`. As únicas conexões de análise são os botões explícitos da toolbar e da página Preparar. Ainda falta reproduzir/instrumentar a alegada análise fantasma num teste de worker antes de alterar esse fluxo.

## Pós-importação corrigido nesta sessão

- A cadeia real não iniciava `_analyze()`. O callback de sucesso do importador era, porém, entregue antes de `MainWindow._clear_worker()`: o diálogo Online podia voltar ao estado de sucesso enquanto `_thread`, progresso e cancelamento da MainWindow ainda estavam ativos.
- `_finish_online_page_import()` agora guarda o resultado e `_clear_worker()` entrega o callback Online somente depois de limpar thread/worker/progresso/cancelamento e recalcular ações. Isso impede a transição observada para estado ocupado residual.
- Nova regressão em `test_ui_mvp03.py` confirma que o callback não ocorre antes do clear e que Analisar fica habilitado depois.
- Validação final em blocos: 89 + 287 = 376 testes aprovados; `compileall` aprovado.
- Ainda falta: rebuild único limpo, runtime empacotado START/READY/STOP/START/READY e SHA final.

## Não fazer

- Não apagar H2/data como workaround.
- Não matar Java pessoal/desconhecido.
- Não rebuildar antes do ownership entre processos e dos testes.

## Falha manual das 14:59 e correção final de startup — 2026-08-26

- Evidência preservada em `docs/evidence/online-20260826-1459/`.
- O diálogo `14ee8c5d1f0341a2b5914a4115189ac1` criou o PID 23164 na porta 56477 às 14:59:04. O processo morreu com exit code 8; `server.out` comprova `MVStoreException: database.mv.db locked`.
- O lock pertencia ao PID 21052, iniciado em 25/08 às 22:07:44 pelo JRE privado, mesmo JAR e mesmo `data_dir`, saudável em `127.0.0.1:57871`. Seu processo pai já havia encerrado e `runtime.json` estava ausente.
- O manager novo só consultava `runtime.json`; por isso não descobriu o processo privado legado e executou um segundo `Popen`. O runtime do PID 23164 foi escrito após o spawn e removido após a falha.
- `lobistitch/online/engine.py` agora serializa START/STOP por mutex Windows nomeado derivado do `data_dir`, mantém o mutex até READY/falha, espera runtimes STARTING e impede que um PID remova metadata pertencente a outro.
- Quando `runtime.json` está ausente, a recuperação exige simultaneamente: listener em 127.0.0.1, executável exatamente igual ao JRE privado, argumento `rootDir` exatamente igual, mesmo JAR e GraphQL READY. Nenhum processo é morto nesse caminho.
- `_pid_alive` passou de `os.kill(pid, 0)` para `OpenProcess + GetExitCodeProcess` no Windows; o método antigo retornava falso para o PID saudável 21052 quando consultado por outro processo.
- Regressões adicionadas: recuperação sem runtime sem `Popen`, duas solicitações concorrentes convergindo para um único processo/runtime e verificação Win32 de PID vivo.
- Validação: `compileall` aprovado; 381 testes aprovados em blocos isolados (28 + 74 + 279).
- Validação real pelo source: PID 21052/porta 57871 reutilizado, `runtime.json` RUNNING coerente, sem spawn e sem alteração do Java ao fechar o manager não proprietário.

## Onedir final e bloqueio exclusivo do gate automatizado

- Onedir atual: `build/.windows-build-lifecycle-final-20260826/dist/LobiStitch` (21.163 arquivos).
- `LobiStitch.exe` abriu responsivo e encerrou normalmente com exit code 0.
- O módulo `lobistitch.online.engine` foi carregado diretamente do PYZ desse executável e reutilizou o PID 21052 em READY por dois ciclos lógicos.
- O smoke isolado de criação real tentou os PIDs 24456 e 7956. Ambos foram limpos sem runtime/Java residual e sem H2 lock, mas o Jetty não abriu porque o Java filho do ambiente Codex falhou em `WEPollSelectorImpl` com `Unable to establish loopback connection` / `UnixDomainSockets.connect0: Invalid argument`.
- Essa falha é específica do sandbox Windows que inicia o processo filho; não alterar LobiStitch, Suwayomi, JRE ou timeout por causa dela.
- Nenhum ZIP novo foi criado, pois o gate obrigatório `START -> READY -> STOP -> START -> READY` ainda precisa passar fora do sandbox.

### Próximo passo exato em PowerShell normal, fora do Codex

```powershell
$env:PYTHONPATH='C:\Projetos\LobiStitch\tools\_vendor'
& 'C:\Python314\python.exe' 'C:\Projetos\LobiStitch\build\packaged_online_smoke.py' 'C:\Projetos\LobiStitch\build\.windows-build-lifecycle-final-20260826\dist\LobiStitch\LobiStitch.exe' 'C:\Projetos\LobiStitch\build\.packaged-online-smoke-home-20260826'
```

Se os dois ciclos retornarem `ready: true` e `stopped: true`, gerar o ZIP diretamente desse onedir já validado, sem executar PyInstaller novamente.
