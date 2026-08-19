# LobiStitch — Estado atual

Atualizado em 2026-08-19 para a correção portátil do **MVP 0.7 — Validação Real / Beta Público**.

## Identidade e distribuição pública

- **Produto público:** LobiStitch.
- **Versão:** 0.7.0 Beta 2 (`v0.7.0-beta.2`).
- **Status:** Beta público publicado.
- **GitHub:** https://github.com/Malvessss/LobiStitch
- **Release:** https://github.com/Malvessss/LobiStitch/releases/tag/v0.7.0-beta.2
- Os imports, os projetos `.smartstitch`, o `format_version`, o `QSettings("SmartStitch", "SmartStitch")` e `%LOCALAPPDATA%\SmartStitch` permanecem compatíveis para a instalação normal. No launcher portátil, as preferências passam a usar somente `data/settings.ini` e dados locais do pacote; configurações pessoais antigas não são migradas automaticamente.
- O repositório público exclui runtime, checkpoints, caches, recovery, logs, outputs, diagnósticos CSV, projetos e conteúdo do usuário.
- A Release portátil usa caminhos relativos. Por cautela, os checkpoints são baixados das origens oficiais no primeiro uso e validados por SHA-256; não são incorporados ao ZIP.
- O código próprio é AGPL-3.0-only, autorizado pelo titular. Licenças de terceiros continuam separadas em `THIRD_PARTY_NOTICES.md` e `docs/LICENSE_AUDIT.md`.

> A especificação do repositório chama-se `PROJETO.md`; não existe `PROJECT.md`.

## Funcionalidades concluídas

### Projeto persistente e recuperação (MVP 0.6)

- Projetos são arquivos JSON inspecionáveis com extensão `.smartstitch` e `format_version: 1`. Eles guardam referências às fontes, planejamento, cortes automáticos/atuais, revisão, override de altura, produção, watermark, posições inteligentes/manuais e um pequeno estado útil da interface. Imagens, modelos, cache semântico e exports não são incorporados.
- `Novo`, `Abrir`, `Salvar`, `Salvar como` e `Fechar projeto` ficam no menu **Arquivo**. O título mostra `*` quando há alterações não salvas. Trocar/fechar com estado modificado oferece **Salvar**, **Descartar** ou **Cancelar**.
- O salvamento usa temporário, `fsync` e `os.replace`; uma falha não substitui o projeto anterior. Fontes próximas ao projeto usam caminhos relativos; caminhos externos permanecem absolutos.
- O autosave tem debounce de 1,8 s e grava uma recuperação separada em `%LOCALAPPDATA%\SmartStitch\recovery`. Na abertura, somente uma recuperação válida e mais nova que o projeto salvo é oferecida. Recuperar mantém o projeto sujo para o usuário decidir onde salvar.
- Cada fonte registra dimensões, tamanho, `mtime_ns` e SHA-256 de amostras limitadas do início/fim. Ausência, alteração de metadados, dimensões ou conteúdo amostrado marca a análise como desatualizada. Fontes movidas podem ser relocalizadas por pasta, nome, dimensões e fingerprint, sem descartar as decisões salvas.
- A pilha completa de undo/redo reinicia ao reabrir, mas o estado humano final sobrevive: cortes manuais, sugestões aceitas, risco confirmado, override de altura, watermark manual, sugestão inteligente e posição automática usada para restauração.

### Invalidação explícita e preservação

- `smart_stitch/invalidation.py` centraliza os níveis `NONE`, `EXPORT`, `WATERMARK`, `CUTS`, `ANALYSIS` e `GEOMETRY`. Formato, qualidade, compressão, pasta e nomes afetam somente exportação; aparência/posição da watermark não invalidam cortes; altura/janela invalidam cortes; detector/perfil invalidam análise; fontes, ordem e resize invalidam geometria.
- Exportar uma análise desatualizada é bloqueado com os motivos concretos. Uma nova verificação de fingerprint ocorre antes da exportação e ao criar snapshot/autosave.
- Reanálise de geometria compatível conserva cortes `MANUAL` e `REVIEWED_ACCEPTED`, mas mantém o novo diagnóstico automático como base para **Restaurar automático**. Posições manuais da watermark são preservadas e limitadas à nova saída; mudanças estruturais incompatíveis não fingem preservar um corte inválido.
- Alterar zoom, aba, overlays, formato, qualidade, pasta, nomes ou aparência da watermark não executa CTD/segmentação. Cache semântico continua independente do arquivo de projeto.

### Robustez e ergonomia

- Resize extremo é detectado quando a largura fica abaixo de 64 px ou de 10% da referência. O diálogo mostra largura original/final e redução, oferecendo continuar explicitamente, corrigir ou cancelar; casos avançados não são proibidos.
- Presets possuem mapeamento único e testado: **Alta qualidade** = WEBP 92/Lanczos; **Compacto** = WEBP 76/Bicubic; **Lossless** = WEBP lossless 100/Lanczos. Alteração manual volta o rótulo para **Personalizado**.
- **Restaurar configurações padrão** atualiza imediatamente processamento, corte, produção, watermark e visualização, sem apagar projetos ou cache.
- Watermark de imagem pode remover padding transparente apenas em memória. O bounding box usa alpha maior que 3, preservando antialias, sombra e glow suaves; imagem opaca ou sem alpha usa a área completa e o arquivo original nunca é alterado.
- O editor manual da watermark possui snap opcional e suave em bordas/cantos, com tolerância configurável. Setas movem 1 pixel lógico e `Shift + seta`, 10 pixels lógicos, respeitando limites, zoom, saída e histórico.
- Estado vazio desabilita análise/exportação/estimativa/diagnóstico quando não são válidos. O painel de configurações e o fluxo principal continuam roláveis em janelas menores.
- `QSettings` preserva tamanho/posição da janela, splitters, último modo de visualização, preferências globais e últimos diretórios de fontes/projetos. Estado específico do trabalho fica no `.smartstitch`.
- Cache semântico possui chave versionada; entrada JSON corrompida é removida e vira cache miss. A tela informa quantidade/tamanho aproximado e mantém **Limpar cache** separado do runtime/modelos.
- Exportação trata falta de espaço com mensagem localizada, remove temporários e saídas finalizadas somente pela operação que falhou e preserva exports anteriores. Cancelamento continua atômico.
- Logs técnicos locais e rotativos (até três históricos de 1 MB) ficam em `%LOCALAPPDATA%\SmartStitch\logs`; registram projeto, recuperação, cancelamento e falhas de background/exportação. Não há telemetria, upload ou coleta remota.
- Importação deduplica caminhos idênticos e isola arquivo vazio, corrompido, extensão errada e formatos/modos suportados variados sem derrubar o capítulo.

### Correção e refinamento da marca d'água (MVP 0.5.1)

- **Causa corrigida do logo ausente:** o renderer compartilhado já compunha a marca, mas o caminho JPEG descartava `export_image` e convertia novamente a imagem original antes de salvar. A codificação JPEG agora usa a imagem já marcada, como PNG e WEBP. O relatório de exportação registra também os índices aos quais a marca foi aplicada; uma marca inteligente sem posição resolvida falha com erro claro, em vez de desaparecer silenciosamente.
- **Regressão de exportação real:** testes criam logo PNG transparente e reabrem cada arquivo PNG/JPG/WEBP exportado. Eles conferem pixels da marca em posição manual e inteligente, tanto para todas as saídas quanto para saídas selecionadas.
- **Modo separado da região:** a configuração agora separa `Fixo`, `Personalizado` e `Inteligente`. Apenas o modo inteligente habilita a região preferida: quatro cantos, esquerda, direita ou livre. A região é uma restrição efetiva dos candidatos; o fallback para fora dela é opcional e desativado por padrão, sempre explicado no diagnóstico.
- **Editor direto:** a caixa ocupada pela marca pode ser arrastada diretamente no preview de saída ou comparação. As coordenadas permanecem lógicas e independentes do zoom; são limitadas à saída e não disparam inferência. Arrastar transforma apenas aquela saída em `Manual`, preserva posição/diagnóstico automático para restauração e possui desfazer/refazer próprios.
- **Feedback visual:** a caixa editável mostra verde para livre, amarelo para risco, vermelho para proteção rígida e azul para região ainda não analisada. O usuário pode confirmar uma posição manual mesmo em risco; o diagnóstico deixa essa decisão explícita.
- **Cache e consistência:** a chave de sugestões inclui região, política de fallback e modo consistente. Alterar pasta, nomes ou navegação não recalcula sugestão nem reinicia CTD/segmentação. O modo consistente continua recusando forçar posição comum que sacrifique proteção rígida.

### Correção crítica de geometria (pós-MVP 0.4)

- A causa comprovada era uma largura-alvo solicitada maior que uma fonte enquanto upscale estava desativado. O layout preservava a fonte menor, mas `ChapterPlan.width` permanecia na largura solicitada; `render_region` então colava conteúdo menor à esquerda de um canvas branco maior, e a exportação codificava esse canvas incorreto.
- `build_chapter_plan` e o caminho legado `compose_images` agora resolvem uma única `effective_target_width` antes de qualquer raster: quando upscale está bloqueado, ela é limitada à menor largura de origem. Todas as fontes maiores são reduzidas para essa largura e nenhuma menor é ampliada. Assim, layouts normalizados, canvas lógico, raster de segmento e arquivo exportado possuem a mesma largura.
- `ChapterPlan` registra largura solicitada/efetiva, upscale e filtro; `geometry_diagnostic()` expõe por fonte dimensões original/transformada, fator de resize, intervalo global e cortes. Assertions internas rejeitam divergência entre fonte preparada, layout, raster e largura lógica/exportada.
- Zoom continua exclusivamente na apresentação Qt (`QGraphicsView`/`QTransform`). Tiles e preview podem criar miniaturas apenas para exibir, sempre remapeadas às coordenadas lógicas; esses pixmaps não são reaproveitados pela composição ou exportação.
- A aba antes chamada **Original contínuo** passou a chamar-se **Capítulo de produção**, pois mostra a geometria normalizada do plano ativo; a lista à esquerda continua expondo os arquivos de origem e suas dimensões originais.

### Auditoria e produção (MVP 0.4)

Antes desta fase, PNG/JPG/WEBP, qualidade JPG/WEBP, compressão PNG, pasta, padrão de nomes, política de conflitos, largura comum, bloqueio de upscale, preview e configurações persistentes já existiam. A exportação era incremental e atômica, mas esses controles estavam parciais: não havia presets, WEBP lossless, otimização PNG configurável, estimativa de tamanho, watermark nem resumo com tamanho real.

- **Conversão:** PNG, JPG/JPEG e WEBP são formatos finais independentes da origem. JPG é convertido para RGB sobre fundo branco quando necessário; PNG e WEBP preservam alpha quando o formato permite.
- **Qualidade/compressão:** JPG/WEBP usam qualidade de 1–100; há presets Baixa (70), Média (82), Alta (92) e Máxima (98). WEBP possui modo lossless. PNG possui nível 0–9 e otimização opcional, explicitamente sem perda.
- **Resize:** largura comum opcional, preservação de proporção e upscale desativado por padrão permanecem no plano antes dos cortes. Há escolhas Rápida/Bilinear, Padrão/Bicubic e Alta/Lanczos, além do filtro exato em Configurações avançadas de produção.
- **Marca d'água básica:** texto ou imagem PNG/JPG/WEBP, fonte do sistema ou arquivo TTF/OTF, tamanho/escala, opacidade, rotação, margem, cinco posições rápidas, posição personalizada percentual, repetição e aplicação a todas ou a várias saídas selecionadas.
- **Renderer compartilhado:** `smart_stitch/production.py` aplica uma marca a uma única saída. Preview usa o mesmo renderer na porção exportável da saída; exportação usa-o antes da codificação. O contexto visual após o corte continua sem marca porque não pertence ao arquivo atual.
- **Estimativa e resumo:** uma ação em background codifica no máximo 512 linhas da primeira saída e apresenta uma faixa aproximada. Ao exportar, a UI apresenta arquivos, formato, pasta, tamanho total real e duração.
- **Presets de produção:** `Alta qualidade` (WEBP 92 / Alta), `Compacto` (WEBP 76 / Padrão) e `Lossless` (WEBP lossless / Alta) preenchem controles, que continuam editáveis depois.
- Produção não inicia CTD, segmentação nem invalida cache semântico. Alterações de watermark/formato/qualidade/compressão/pasta/nome são estritamente de saída. Alterar largura ou resize requer uma nova análise, pois eles definem a geometria virtual global que os cortes usam; regiões semânticas são escaladas no mesmo plano durante essa nova análise.

Ordem de produção atual:

```text
Fonte → resize/normalização por fonte → capítulo virtual/cortes → uma saída por vez
      → watermark convencional → codificação PNG/JPG/WEBP → temporário → finalização atômica
```

O capítulo nunca é materializado inteiro para resize, watermark, estimativa ou exportação.

### Marca d'água inteligente (MVP 0.5)

- **Estilo de texto:** cor hexadecimal livre com seletor visual, opacidade independente, contorno opcional com cor e espessura. O texto é desenhado por Pillow com `stroke_width`/`stroke_fill`; a caixa ocupada inclui o contorno e a rotação, e é a mesma usada para preview, inteligência e exportação.
- **Posicionamento inteligente:** o novo modo `Inteligente` avalia a caixa real da marca (fonte/escala, contorno, rotação e repetição). Gera cantos e posições internas, favorece contraste e baixa variância local e penaliza proximidade de borda.
- **Proteção:** `ProtectionMap` já normalizado — incluindo texto CTD de confiança suficiente, máscaras fortes de balões, bordas/emendas e demais proteções rígidas — é convertido de coordenadas globais para a saída atual. Cada caixa/cópia repetida é testada contra essas regiões com a margem configurável.
- **Cobertura parcial:** uma área que toca uma fonte não analisada nunca é classificada como segura. Ela recebe `Revisar`; ao clicar em **Recalcular posição inteligente**, somente a(s) fonte(s) do melhor candidato ainda desconhecido são enviadas a `analyze_chapter_semantics`. CTD/segmentador continuam usando o cache persistente por estágio. Navegação e preview não fazem inferência.
- **Resultados:** os estados apresentados são `Ótima`, `Boa`, `Aceitável`, `Revisar`, `Sem posição segura`, `Sem posição consistente segura` e `Manual`, com motivo compreensível. Sem área segura, o preview não aplica automaticamente uma marca inteligente sem uma posição sugerida/revisada.
- **Por saída/consistência:** a adaptação por saída é padrão. O modo consistente só mantém uma família de âncora relativa se todas as saídas-alvo possuírem uma posição comprovadamente segura; caso contrário informa a falha sem forçar uma posição ruim.
- **Controle manual:** `Aplicar posição manual à saída` fixa a posição percentual atual para a saída selecionada; uma posição manual não é substituída por novo cálculo automático. Escolher `Personalizada` continua sendo o controle manual global convencional.
- **Diagnóstico visual:** `Mostrar análise da marca` desenha a caixa inteligente escolhida no preview; os overlays de texto, balões, bordas/emendas e `ProtectionMap` existentes continuam disponíveis para conferir a decisão.
- **Cache da sugestão:** há cache de sessão da sugestão, chaveado pela saída, geometria/estilo da marca, margem, layouts semanticamente analisados e proteções relevantes. Alterar pasta/nome não o afeta. Alterar aparência, rotação, repetição ou margem invalida a posição inteligente, pede recálculo e nunca executa inferência por si só.

### Capacidades preservadas

- Importação, ordenação natural, reordenação e dimensões de PNG/JPG/JPEG/WEBP.
- Pipeline incremental para capítulos grandes, sem bitmap único do capítulo.
- Heurística visual de corte, bordas/emendas perigosas, CTD, segmentação de balões e `ProtectionMap`.
- Cache semântico, processos externos persistentes, cancelamento seguro e progresso.
- Ajuste manual, exportação PNG/JPG/WEBP atômica e diagnóstico CSV.
- Continuidade exata: o fim da saída N é o início da N+1, sem perda ou duplicação de pixels.

### Confiança e revisão de cortes

- O estado apresentado ao usuário agora separa segurança, incerteza e perigo:
  - `SAFE`: corte automático seguro; `SAFE_SHIFTED` permanece como detalhe interno e aparece como **Seguro**;
  - `UNCERTAIN`: a análise não comprovou segurança suficiente, sem evidência forte de travessia;
  - `REVIEWED_ACCEPTED`: a sugestão automática foi vista e aceita sem mudança de posição;
  - `MANUAL`: o usuário alterou a posição;
  - `HIGH_RISK`: a linha automática atravessa proteção rígida ou risco herdado de borda/emenda;
  - estados `NEEDS_REVIEW_*` permanecem somente como resultados internos da heurística antes da normalização.
- A incerteza possui nível interno `low` ou `elevated`. A classificação combina travessia e distância de proteções, texto/balão e confiança próximos, risco visual, borda/emenda, deslocamento e disponibilidade semântica; não usa apenas um score.
- A ação **Aceitar corte sugerido** conserva a posição, cria uma decisão humana distinta de edição manual e entra no mesmo histórico de desfazer/refazer.
- Um corte `HIGH_RISK` também pode ser confirmado sem mover a linha, mas a interface o apresenta como **Confirmar risco alto**, exige confirmação explícita, mantém a evidência no diagnóstico e o exibe como **Aceito com risco alto**. A exportação pede uma confirmação final adicional para esse caso.
- As confirmações `Sim/Não` usam igualdade de valor do enum PySide6; o `Sim` não depende mais da identidade interna do objeto retornado pelo diálogo.
- A posição, estado, score, risco e motivo automáticos originais continuam preservados após aceitação ou edição e agora também aparecem no diagnóstico CSV.
- Restaurar automático retorna o corte à classificação automática original; mover um corte aceito o transforma em `MANUAL`.
- O painel mostra resumo de seguros, incertos, aceitos, manuais e riscos altos, além de filtros `Todos`, `Revisar`, `Risco alto`, `Aceitos`, `Manuais` e `Seguros`.
- O modo de revisão percorre apenas pendências, oferece voltar, aprovar e avançar, aceitar isoladamente, editar e ir ao risco alto, centralizando o preview correspondente.
- O painel lateral de produção possui rolagem vertical própria e reserva espaço mínimo para a lista, seletor e ações de revisão, evitando sobreposição em janelas baixas. O seletor exibe no máximo dez cortes por vez e rola os demais.
- As ações usam rótulos explícitos: `← Pendência` apenas volta, enquanto `Aprovar e próxima →` registra a pendência atual como aceita e avança. Em `HIGH_RISK`, a confirmação explícita continua obrigatória e o avanço é cancelado se o usuário responder não. `Aceitar sugestão`/`Confirmar risco alto` permite registrar a decisão sem depender do botão de avanço.
- Atalhos no modo de revisão: `Enter` aceita, `Alt+←`/`Alt+→` navegam, `Ctrl+H` vai para risco alto e `Esc` encerra o modo.
- Aceitar, filtrar e navegar trabalham apenas sobre evidências já existentes; não executam CTD nem segmentação novamente.

### Editor visual e navegação

- A área principal agora possui modos `Original contínuo`, `Saída / Editor` e `Comparação`.
- O original é uma cena virtual nas coordenadas globais do capítulo. Ela renderiza tiles de 1.600 px somente na região visível mais um buffer e remove tiles distantes.
- A cena virtual mantém linhas de início das fontes, cortes e overlays vetoriais, mas nunca monta uma coluna raster completa.
- Roda do mouse rola verticalmente; `Ctrl + roda` altera zoom. O ajuste padrão é por largura, portanto páginas altas continuam roláveis.
- Clicar numa imagem da lista navega ao início global correspondente. Ao rolar o original, a fonte visível atualiza a seleção da lista.
- O preview de saída também rola por conteúdo. Ao insistir no fim/início, seleciona e carrega a saída seguinte/anterior; a seleção e o corte associado permanecem sincronizados.
- A lista de saídas foi redesenhada como cartões compactos com número, altura, estado, corte e alertas. Um seletor de cortes permite acesso direto.
- Diagnóstico detalhado foi movido para grupo secundário recolhível.

### Comparação original × resultado

- O modo `Comparação` mostra o capítulo original virtual à esquerda e a saída/contexto à direita.
- Selecionar uma saída ou corte centraliza a posição global correspondente no original.
- O preview da saída inclui contexto após o corte, claramente informado como não pertencente à saída exportada, permitindo ver os dois lados da linha e junções de fontes.

### Edição global de cortes

- A linha do corte selecionado pode ser arrastada diretamente com o mouse no preview.
- A posição é global no capítulo e pode atravessar a fronteira da próxima imagem-fonte.
- O movimento é limitado pelo corte anterior/seguinte e pelo tamanho mínimo do segmento.
- Somente a fronteira selecionada muda; consequentemente apenas as duas saídas adjacentes alteram altura/conteúdo.
- `CutCandidate` preserva posição, estado, score, risco e motivo automáticos originais separadamente do estado manual atual.
- Há histórico de comandos com `Desfazer`, `Refazer` e `Restaurar automático`.
- O limite máximo da saída aparece como linha tracejada. Quando o movimento manual faz uma saída ultrapassá-lo, é exigido override explícito ou o movimento é bloqueado conforme a política configurada.
- O override fica persistido no corte durante a sessão e aparece na lista, diagnóstico e CSV.
- A linha fica verde em região livre, amarela em risco, vermelha ao atravessar proteção rígida e azul quando entra numa fonte ainda não analisada.
- A edição manual pode atravessar proteção rígida por decisão do usuário, mas o diagnóstico registra explicitamente essa decisão.

### Otimização semântica e CPU

- A construção foi dividida em plano visual barato, seleção das fontes relevantes, análise semântica seletiva e plano final com proteção.
- Navegação, zoom, troca de saída e comparação nunca chamam CTD/segmentação.
- Uma fonte é selecionada para inferência quando intersecta a janela de qualquer corte possível; o modelo ainda recebe a fonte inteira selecionada para não perder geometria/contorno.
- Se um corte manual alcançar uma fonte ainda não analisada, somente essa fonte é analisada antes da confirmação. Durante o arraste ela aparece em azul.
- Perfis:
  - `Econômico`: 1 thread, somente fontes relacionadas às janelas, sem antecipação, balões em 960 e escalada conservadora quando uma máscara próxima ao corte é ambígua;
  - `Equilibrado` (recomendado): até 4 threads, fontes das janelas, antecipação configurável, balões em 1.280 e fallback seletivo em 1.600;
  - `Preciso`: todas as fontes, limite de threads solicitado e balões em 1.600.
- O CTD permanece em 1.024 em todos os modos automáticos: o checkpoint ONNX oficial rejeita outras dimensões e batch maior que 1.
- A resolução adaptativa é aplicada somente ao segmentador de balões. A mesma instância/modelo persistente recebe `imgsz` por requisição; não há recarga para escalada.
- O cache persistente agora é separado por estágio (`semantic-cache-v3-stage`): texto e balões possuem chaves próprias por conteúdo/fingerprint. Alterar somente balões reaproveita o CTD.
- Zoom, navegação, exportação, reordenação de visualização e nome de arquivo não invalidam cache. Conteúdo, modelo, dispositivo, resolução, confiança e margem que alterem o resultado invalidam apenas a camada afetada.
- A janela raster da heurística foi reduzida ao conjunto de candidatos que `choose_cut` realmente avalia. Candidatos, score e escolha não foram alterados; isso reduziu as duas passagens visuais em 68,5% no benchmark.
- O limite efetivo de threads é aplicado ao pool de tiles e aos runtimes OpenCV/PyTorch via `SMART_STITCH_MAX_THREADS`. O pipeline pesado continua sequencial para preservar o working set incremental.
- Tamanho de balões manual, dispositivo, margem, cache, escopo e antecipação podem ser configurados sem misturar dependências com o Python principal. O controle CTD fica fixo em 1.024 para este ONNX.
- Trocar uma configuração que afeta detector encerra os subprocessos antigos e cria o analyzer novamente; navegar não faz isso.
- A análise registra tempo total, CTD, balões, `ProtectionMap`, passagens de corte, inferências, cache, fontes selecionadas, estados de corte e RSS aproximado do app + subprocessos diretos. O resumo aparece na barra de status; o benchmark completo está em `BENCHMARK_MVP032.md`.

### Configurações e exportação

- Nova aba `Configurações`, persistida por `QSettings`, com grupos:
  - `Processamento`: perfil, cache, limpeza, limite de threads, escopo, pré-análise e resolução automática/manual;
  - `Processamento avançado`: entrada manual de balões, CTD fixo em 1.024 e dispositivo;
  - `Corte inteligente`: altura/janela padrão, limite estrito, margem, revisão e override;
  - `Visualização`: zoom, modo inicial e overlays padrão;
  - `Exportação`: formato, qualidade, compressão, pasta, padrão de nome e política de conflito.
  - `Revisão e exportação`: seguir o perfil, confirmar uma vez ou exigir revisão individual, além de avanço automático após aceitação.
- A tela de produção conserva somente controles do trabalho atual e ações de análise/revisão/exportação.
- O padrão de nome aceita `{index}`, incluindo formatação como `{index:03d}`.
- Ao importar imagens, a pasta de saída do trabalho atual passa automaticamente a ser a pasta das imagens selecionadas. Isso não altera a pasta padrão persistida nas Configurações e não sobrescreve as origens.
- Conflitos podem incrementar o sufixo ou interromper a exportação. Originais continuam protegidos.
- O bloqueio genérico foi substituído por uma decisão explicativa com contagens de incerteza baixa/elevada e risco alto:
  - `Econômico`, ao seguir o perfil: permite somente incertezas baixas após uma confirmação-resumo;
  - `Equilibrado`, ao seguir o perfil: permite incertezas baixas/elevadas após uma confirmação única;
  - `Preciso`, ao seguir o perfil: exige revisar, aceitar ou ajustar cada incerteza;
  - `HIGH_RISK` e erro sempre bloqueiam `Exportar mesmo assim`; o diálogo oferece revisão imediata.
- A configuração explícita pode escolher confirmação única ou revisão individual em vez de seguir o perfil. Uma decisão manual explícita continua exportável e identificada como manual.
- Quando a política permitir, o diálogo de revisão apresenta **Exportar mesmo assim** de forma explícita. Para riscos altos sem erro técnico, também há um override de exportação com segunda confirmação: ele preserva os avisos e diagnósticos, sem reclassificar os cortes como seguros.
- Se um preview ainda estiver renderizando depois da revisão, uma exportação já confirmada fica enfileirada e começa automaticamente quando o worker atual termina, em vez de ser ignorada silenciosamente.
- Ao fechar com uma análise ou edição ainda não exportada, o aplicativo primeiro protege alterações do projeto com **Salvar/Descartar/Cancelar** e depois oferece **Exportar e sair**, **Fechar mesmo assim** ou **Cancelar** para os arquivos finais. Se a exportação falhar ou for cancelada, a janela permanece aberta.

## Mudanças arquiteturais

- `smart_stitch/settings.py`: modelo persistente e testável das configurações, perfis e limpeza de cache.
- `smart_stitch/performance.py`: medição de estágios e sampler leve de working set; não participa da decisão de corte.
- `smart_stitch/semantic.py`: cache por estágio, métricas de CTD/balões e resolução adaptativa conservadora de balões no mesmo processo persistente.
- `smart_stitch/review.py`: normalização explicável de confiança, resumo/filtros, fila de revisão e decisão de exportação por perfil.
- `smart_stitch/ui/chapter_view.py`: viewport virtual assíncrono por tiles; nenhum detector é conhecido por esse widget.
- `smart_stitch/ui/preview.py`: scroll por largura, navegação entre saídas e linha de corte arrastável com feedback de proteção.
- `smart_stitch/stitcher.py`: seleção/análise semântica por fontes, estado global do capítulo, histórico de edição, override e avaliação de segurança.
- `smart_stitch/ui/main_window.py`: orquestra o fluxo importar → analisar → navegar → revisar → corrigir → comparar → exportar; processamento de imagem continua fora da UI.
- `smart_stitch/export.py`: nomes configuráveis, política segura de arquivo existente, codificação PNG/JPG/WEBP, estimativa leve e relatório de tamanho/duração.
- `smart_stitch/production.py`: filtros de resize e renderer único/testável de watermark convencional, sem conhecer UI, cortes ou detectores.
- `smart_stitch/watermark_intelligence.py`: geração e pontuação conservadora de candidatos usando apenas pixels locais, `ProtectionMap` e cobertura semântica já existente; não inclui detector novo.
- A heurística base de escolha de corte não foi substituída nem recalibrada.

## Pipeline atual para capítulos grandes

1. Ler metadados e analisar bordas de uma fonte por vez.
2. Criar cortes visuais provisórios usando apenas janelas locais.
3. Selecionar fontes que intersectam janelas possíveis conforme o perfil, sem antecipação por padrão.
4. Executar CTD e balões somente nessas fontes, reaproveitando separadamente cache de texto e balões.
5. Transformar regiões/máscaras para coordenadas globais virtuais.
6. Recalcular os cortes com o `ProtectionMap` final.
7. Renderizar tiles, contexto de edição e saídas individualmente.
8. Analisar sob demanda uma nova fonte apenas se uma edição manual realmente alcançá-la.
9. Na exportação, renderizar, marcar e codificar cada saída individualmente em arquivo temporário antes de finalizar todos os resultados.
10. Quando solicitado pelo usuário, posicionar a marca inteligente a partir do mapa já disponível; analisar sob demanda somente layouts candidatos ainda sem cobertura e recalcular sem modificar cortes.

O teste arquitetural continua cobrindo 120 fontes, e a viewport mantém somente tiles visíveis. No benchmark local de 12 fontes, o pico aproximado frio foi 2.078,3 MiB no Equilibrado e 51,9 MiB numa nova sessão totalmente atendida pelo cache. Pico num capítulo real completo do usuário continua **NÃO VERIFICADO**.

## Testes existentes

Última execução na cópia pública: `python -m pytest -q -p no:cacheprovider` — **164 passed em 10,62 s**. `python -m compileall -q smart_stitch` também concluiu; o cache de bytecode foi redirecionado ao diretório temporário por restrição de ACL do staging.

- `tests/test_project_mvp06.py`: round-trip versionado, tamanho pequeno, caminhos relativos, salvamento atômico e preservação do arquivo anterior, fontes ausentes/movidas/alteradas, recuperação mais nova, formato inválido, matriz de invalidação, preservação de decisão humana, proteção de resize, presets, trim alpha e cache corrompido.
- A suíte de UI offscreen acrescenta estado vazio, restauração imediata de padrões, snapshot de projeto com corte/revisão/watermark manual e snap/teclado em pixels lógicos.
- A suíte de produção acrescenta falha simulada por falta de espaço, limpeza dos arquivos desta operação e preservação de exportação anterior.

- Suíte anterior preservada: ordenação, stitching, heurística, bordas/emendas, semântica, cache, diagnóstico, formatos, atomicidade, cancelamento e streaming de 60/80/120 imagens.
- `tests/test_editor_mvp03.py`:
  - corte global dentro da próxima fonte;
  - alteração somente das duas saídas adjacentes;
  - reconstrução pixel a pixel sem perda/duplicação;
  - desfazer/refazer/restaurar automático;
  - override explícito de altura;
  - proteção semântica rígida;
  - exportação depois da alteração manual;
  - seleção semântica limitada às janelas;
  - capítulo grande/escopo preciso.
- `tests/test_ui_mvp03.py`:
  - viewport original virtual e limite de tiles;
  - navegação anterior/próxima por evento do preview;
  - clique da fonte navegando ao original;
  - arraste direto da linha de corte por eventos reais do Qt;
  - roda no limite solicitando a próxima saída;
  - smoke test das abas Produção/Configurações/Comparação;
  - preservação da altura digitada para o trabalho atual.
  - painel lateral rolável em janela baixa, sem sobreposição entre lista, seletor e ações de revisão.
  - ações de revisão desativadas quando não há pendência adjacente.
  - confirmação de saída com resultados não exportados, exportar antes de sair, descarte explícito e cancelamento seguro da exportação de saída.
  - pasta de saída atual seguindo automaticamente a pasta das imagens importadas sem alterar a configuração padrão.
- `tests/test_settings_mvp03.py`: comportamento dos perfis, persistência completa e limpeza isolada do cache.
- `tests/test_optimization_mvp032.py`:
  - cache persistente entre instâncias/sessões;
  - mudança de configuração de balões reaproveitando o CTD;
  - escalada adaptativa somente diante de máscara ambígua próxima ao corte;
  - ausência de escalada com evidência forte ou mera navegação;
  - cancelamento antes da passagem adaptativa de fallback;
  - políticas efetivas dos três perfis e resolução manual;
  - equivalência da escolha de corte após reduzir a região raster analisada.
- `tests/test_export.py`: padrão de nomes e falha controlada em conflito.
- `tests/test_review_mvp031.py`:
  - separação entre incerteza baixa/elevada e travessia de proteção rígida;
  - `UNCERTAIN → REVIEWED_ACCEPTED → MANUAL`, preservação do diagnóstico automático e restaurar;
  - desfazer/refazer da aceitação e da edição;
  - navegação anterior/próxima e filtros por estado;
  - políticas Econômico/Equilibrado/Preciso, confirmação única e bloqueio de risco alto;
  - confirmação explícita de risco alto e nova confirmação antes da exportação;
  - retorno `Yes` equivalente, mas não idêntico, aceitando risco alto e iniciando exportação;
  - exportação confirmada aguardando worker de preview e iniciando automaticamente depois;
  - `Aprovar e próxima` aceitando a pendência atual e avançando mesmo com avanço automático geral desligado;
  - risco alto não avançando sem sua confirmação explícita;
  - override de exportação para riscos altos somente após confirmação final explícita;
  - integração da política ao comando de exportação;
  - aceitação na UI sem mudança de posição e sem nova inferência;
  - explicação da ação `Aceitar sugestão` desativada para corte manual;
  - smoke test dos controles e atalhos do modo de revisão.
- `tests/test_production_mvp04.py`:
  - conversão PNG→JPG/WEBP, JPG→PNG e WEBP→JPG;
  - alpha em PNG/WEBP lossless, JPG sem alpha;
  - largura comum, proporção, upscale bloqueado/autorizado e filtro de resize;
  - watermark de texto/imagem, opacidade, rotação, posições, personalizada, repetição e seleção de saídas;
  - equivalência byte a byte entre renderer de preview e PNG exportado;
  - estimativa limitada, ausência de alteração da semântica durante exportação e cancelamento sem parcial.
- `tests/test_settings_mvp03.py` também cobre persistência de produção e watermark; o smoke da UI confirma os novos controles de preset, watermark e estimativa.
- `tests/test_watermark_intelligence_mvp05.py`:
  - cores, contorno, opacidade, rotação e bounding box real;
  - equivalência byte a byte entre preview estilizado e PNG exportado;
  - desvio de texto/balão em proteção rígida;
  - cobertura semântica desconhecida retornando `Revisar`, com fontes candidatas limitadas;
  - ausência honesta de posição segura, repetição e colisões;
  - posição consistente e prioridade de posição fixa/manual.
- O smoke da UI também cobre os novos controles de cor e recálculo inteligente.
- `tests/test_geometry_regression_mvp04.py`:
  - alvo com upscale bloqueado e permitido;
  - largura lógica, raster renderizado e PNG reaberto idênticos;
  - sem resize, troca de largura/reanálise e novo plano;
  - zoom de apresentação 50%/100% em `VirtualChapterView` e `PreviewWidget` sem alterar bytes ou dimensões exportadas.

## Validações executadas fora da suíte

- Fluxo PySide6 offscreen com 8 fontes sintéticas: 5 saídas, seleção semântica em background, viewport original de 1.920 px virtuais, lista/preview preenchidos e worker finalizado.
- Inferência real CPU após os controles de threads/margem, na página oficial `AisazuNihaIrarenai-003.jpg`:
  - 24 regiões de texto;
  - 24 regiões de balão no total;
  - 10 máscaras fortes;
  - 34 proteções rígidas;
  - status `available`;
  - 13,654 s com dois threads e cache frio para a configuração/fingerprint nova.
- `python -m compileall -q smart_stitch`: concluído.
- Benchmark preservado em `BENCHMARK_MVP032.md`, com cenário de 12 fontes reais derivadas:
  - linha de base Equilibrado: 57,332 s frio, 12/12 fontes, RSS aproximado 2.168,1 MiB;
  - Equilibrado atual: 41,431 s frio e 4,356 s quente em nova sessão, 11/12 fontes, RSS 2.078,3/51,9 MiB;
  - Econômico: 59,073/4,508 s e RSS 2.011,5/52,8 MiB;
  - Preciso: 45,063/4,303 s e RSS 2.170,3/52,2 MiB;
  - os três perfis mantiveram as mesmas seis posições e a mesma distribuição de estados.
- Batching foi medido e rejeitado: CTD ONNX falha com batch 2; balões em lote de quatro foram mais lentos (0,853–0,877 s contra 0,740–0,763 s) e elevaram o RSS observado para cerca de 919–933 MiB.
- Análise por bitmap virtual de janela chegou a 28,183 s, mas eliminou um `HIGH_RISK` do caso sem referência humana; foi removida como possível regressão/falso negativo.

## Funcionalidades parciais e limitações conhecidas

- Recuperação foi validada por testes de escrita/leitura, comparação de timestamps e restauração de decisões. Encerrar o processo à força ou desligar o Windows no meio de uma sessão real e aceitar/descartar o diálogo na execução seguinte é **NÃO VERIFICADO**.
- Relocalização automática trabalha por pasta, nome original, dimensões e fingerprint. Busca recursiva ampla, mapeamento manual arquivo a arquivo e migração entre discos com nomes alterados não fazem parte desta versão.
- O fingerprint é conservador: qualquer mudança de `mtime_ns` marca a fonte para reanálise, mesmo que os pixels permaneçam iguais. O hash de conteúdo é amostrado e limitado para não tornar o salvamento pesado; uma alteração somente no meio de arquivo grande que preserve tamanho, timestamp e amostras é uma limitação teórica conhecida.
- A restauração de padrões é global para as seções de configuração; restauração independente por seção pode ficar para polimento posterior.
- Falta de espaço foi simulada no encoder e a limpeza foi comprovada. Pasta somente leitura, caminho longo extremo e disco realmente cheio no Windows são **NÃO VERIFICADOS** em ambiente real.
- O ciclo longo abrir/analisar/editar/exportar/fechar/reabrir continua coberto por testes determinísticos de pipeline, working set e estado, mas um soak test manual de horas com CTD/segmentador reais e medição de RSS é **NÃO VERIFICADO**. Não foi encontrado crescimento proporcional à altura total na regressão incremental existente.
- Escalas Windows de 100%, 125%, 150%, 175% e 200% foram auditadas apenas por layout Qt responsivo/offscreen e ausência de tamanhos rígidos críticos. Inspeção visual em monitores HiDPI reais é **NÃO VERIFICADA**.
- Tasks de tiles já iniciadas não são terminadas à força ao trocar capítulo: recebem uma geração inválida, fecham o raster ao terminar e não entram na cena nova. Cancelamento/fechamento com inferência externa real em andamento precisa de validação manual adicional: **NÃO VERIFICADO**.
- Os níveis `low` e `elevated` são uma primeira política conservadora baseada nas evidências existentes; a redução real de revisões e a taxa de falsos `HIGH_RISK`/`UNCERTAIN` em capítulos representativos são **NÃO VERIFICADAS**.
- A confirmação de exportação e os atalhos foram validados offscreen, mas ergonomia, clareza das mensagens e velocidade real de revisão em sequência num capítulo completo são **NÃO VERIFICADAS**.
- A pilha de undo/redo continua deliberadamente limitada à sessão. O resultado humano final é persistido no projeto e pode ser retomado; não é possível desfazer, após reabrir, cada passo da sessão anterior.

- Arraste real prolongado, sensibilidade da roda, ergonomia em monitor HiDPI e comparação visual em um capítulo do usuário: **NÃO VERIFICADO**. Os eventos e estados são cobertos por testes offscreen, não por automação de mouse em hardware real.
- O feedback semântico é imediato somente em fontes já analisadas. Numa fonte nova, a linha fica azul e a inferência ocorre ao soltar/aplicar; feedback vermelho/amarelo chega após essa análise.
- A viewport decodifica tiles em background, mas Pillow pode precisar decodificar uma fonte original para montar um tile. RSS nativo e latência com fontes excepcionalmente altas: **NÃO VERIFICADO**.
- O preview selecionado materializa uma saída mais contexto. O modo comparação mantém também pixmaps do original visível e do resultado; isso continua limitado, porém duplica a representação visual necessária à comparação.
- `Máximo de threads` controla tiles e bibliotecas do detector. CTD/balões não são paralelizados entre várias fontes, deliberadamente, para evitar picos de CPU/RAM. Utilização percentual de CPU no benchmark é **NÃO VERIFICADA**.
- O perfil muda escopo, antecipação, limite efetivo de threads e resolução de balões. A UI descreve os valores automáticos; o modo manual permite escolher balões explicitamente. CTD manual permanece em 1.024 por limitação comprovada do ONNX.
- `Preciso` continua caro por definição. `Equilibrado` pode analisar todas as fontes em capítulos pequenos quando as janelas e vizinhas cobrem todo o conjunto.
- Em capítulos compostos por imagens de 1.280 px e saídas de 2.560 px, quase toda fonte toca alguma janela de corte; no benchmark 11/12 precisaram de semântica. Reduzir isso por crop/composição virtual alterou a proteção e foi rejeitado.
- Projetos de versão futura/incompatível são recusados com mensagem clara; ainda não existem migrações porque o único formato publicado é `format_version: 1`.
- GPU, pico de RSS num capítulo completo, consumo energético, utilização média/pico de CPU e qualidade representativa em mangá/manhwa/webtoon permanecem **NÃO VERIFICADOS**.
- A auditoria de licenças está em `docs/LICENSE_AUDIT.md`. O CTD é GPL-3.0, Ultralytics é AGPL-3.0 e a licença específica de redistribuição do checkpoint CTD permanece ambígua; por isso os checkpoints não entram no ZIP e são baixados das origens no primeiro uso. O código próprio está sob AGPL-3.0-only.
- Não há OCR, tradução, inpaint, reconstrução de balões, nuvem ou funcionalidades fora do escopo desta fase.
- A equivalência visual do preview para JPG/WEBP com perdas, a ergonomia dos novos controles de modo/região e do arraste da watermark em monitor real, fontes TTF/OTF específicas, os formatos de imagem de watermark do usuário e a estimativa em capítulos reais são **NÃO VERIFICADOS** fora dos testes sintéticos/offscreen. A presença da watermark exportada em PNG/JPG/WEBP está coberta por reabertura e inspeção de pixels sintéticos.
- O texto da watermark usa uma fonte Windows comum quando nenhuma fonte é escolhida; disponibilidade/resultado em sistemas não Windows é **NÃO VERIFICADO**.
- O posicionamento inteligente implementado usa `ProtectionMap` e análise visual leve local; IA adicional, faces, personagens e painéis continuam explicitamente fora do MVP 0.5.
- A pontuação de contraste/complexidade é uma heurística inicial por variância local e luminância; taxa real de acerto visual, falsos positivos/negativos, adequação da margem padrão e qualidade de posicionamento consistente em capítulos representativos são **NÃO VERIFICADAS**.
- A análise sob demanda de watermark usa a fonte inteira candidata porque CTD/segmentador atuais trabalham por fonte. O número de inferências extras, cache hits e impacto de tempo/RSS em capítulo real para watermark inteligente são **NÃO VERIFICADOS**.
- O cache de cálculo da sugestão de watermark é de sessão, mas sugestões resolvidas e overrides manuais são persistidos no projeto. Após mudança relevante, o cálculo pode ser refeito reutilizando o cache semântico separado.
- A correção foi validada em imagens sintéticas e UI offscreen. Reproduzir a sessão intermitente original, com as configurações persistidas reais do usuário e capítulo real, permanece **NÃO VERIFICADO**.
- Não há ajuste automático de cor/contraste, detector de rostos/personagens/painéis ou novo OCR. Esses itens permanecem fora do MVP 0.5.

## O que precisa ser validado na interface real

1. Salvar um capítulo real, encerrar, reabrir e conferir cortes aceitos/manuais, overrides e posições de watermark.
2. Forçar encerramento depois de uma edição, reiniciar e validar o diálogo e o conteúdo da recuperação automática.
3. Mover/substituir uma fonte real e verificar clareza da relocalização e do aviso de análise desatualizada.
4. Conferir snap e ajuste por setas/`Shift` da watermark em zooms diferentes.
5. Validar textos, botões, listas, splitters e scrollbars nas escalas Windows 100%, 125%, 150%, 175% e 200%.
6. Executar uma sessão longa com três capítulos e observar RSS após analisar, exportar, cancelar e trocar de projeto.
7. Conforto da rolagem contínua e do salto automático entre saídas.
8. Se o contexto de até 1.200 px após o corte é suficiente para os capítulos reais.
9. Precisão do arraste e clareza das quatro cores de risco.
10. Comportamento do diálogo de override de altura em decisões reais.
11. Utilidade da comparação lado a lado em diferentes resoluções de tela.
12. Perfil `Equilibrado` versus `Preciso` num capítulo real do usuário: pressão percebida de CPU, RSS e diferença visual de máscaras; o benchmark sintético-real derivado já confirmou tempos e cortes idênticos no caso medido.
13. Exportação de um capítulo revisado, confirmando visualmente as fronteiras manuais.
14. Se a diferença visual entre **Revisar** e **Risco alto** está clara nos casos reais já encontrados.
15. Quantos cortes incertos podem ser aceitos em sequência com `Enter` e avanço automático sem fricção.
16. Se as mensagens de exportação dos três perfis permitem uma decisão rápida sem ocultar risco relevante.
17. Se incertezas classificadas como baixas realmente não atravessam texto, balões ou emendas no conjunto real.
18. Se o perfil Econômico mantém a máquina responsiva durante uso simultâneo e se o tempo adicional é aceitável.
19. Confirmar que a barra de status (tempo, fontes e cache) corresponde à percepção da sessão fria/quente.
20. Validar visualmente watermark de texto rotacionado, logo PNG transparente, repetição, seleção de saídas e preview/exportação JPG/WEBP no capítulo real.
21. Comparar a faixa da estimativa com o tamanho real em um capítulo pequeno e um capítulo grande.
22. Validar em capítulo real se a posição inteligente evita texto/balões em áreas fora das janelas de corte, quanto a análise sob demanda realmente custa e se o modo consistente é útil sem gerar revisões excessivas.
23. Conferir visualmente cores, contornos, rotação, repetição e a caixa de diagnóstico em monitor HiDPI.

## Próximo marco recomendado

Confirmar a licença do código próprio, autenticar a conta GitHub, publicar `v0.7.0-beta.1` e executar a bateria manual com 5–10 testers usando capítulos autorizados. Priorizar falsos cortes `Seguro`, perda de trabalho, exportação e crashes; corrigir por novas Betas `v0.7.0-beta.N`, sem adicionar grandes funções.

## Preparação Beta 0.7

- Rebranding público centralizado em `smart_stitch/version.py`; título, Sobre, log de inicialização, documentação e launchers mostram **LobiStitch 0.7.0 Beta 1**.
- O subprocesso Ultralytics recebe `YOLO_OFFLINE=true`, `WANDB_MODE=disabled` e `WANDB_DISABLED=true` antes do import. O LobiStitch não implementa analytics, telemetria ou upload automático.
- A cópia pública possui `.gitignore`, README, changelog, guia de contribuição/segurança, Release Notes e formulários separados para bug, feedback Beta e sugestão, além de uma lista mínima de labels.
- A auditoria de segredos não encontrou credenciais nos arquivos candidatos. Não há mídia, projetos, CSV, checkpoints ou arquivos acima de 5 MB no código-fonte candidato.
- O runtime portátil usa Python 3.11.9 próprio, PySide6 6.11.1 e dependências semânticas isoladas; `pip check` passou. O smoke offscreen carregou a janela a partir do pacote e confirmou que `smart_stitch` e `sys.executable` apontam para a cópia portátil, não para o projeto de desenvolvimento.
- Os dois checkpoints locais existentes foram comparados com os hashes fixados no downloader e ambos passaram. Download real do primeiro uso pelo script da Release: **NÃO VERIFICADO** nesta preparação para não duplicar tráfego/arquivos já disponíveis.
- Execução do ZIP depois de compactar/extrair e smoke completo com capítulo sintético: **PENDENTE** até a licença pública ser confirmada e o artefato final ser fechado.
- Instalação realmente limpa/VM e validação visual humana do pacote: **NÃO VERIFICADO**.
- Repositório/Release GitHub: público em `Malvessss/LobiStitch`; `main`, o commit inicial `420716b`, a tag `v0.7.0-beta.1`, os templates de Issue, as labels e a Release de pré-lançamento foram publicados. O ZIP portátil e seu SHA-256 estão anexados à Release.
