# LobiStitch — Estado atual

Atualizado em 2026-08-27 após o MVP 0.11. A base oficial preparada é `C:\Projetos\LobiStitch`; `C:\Projetos\Smart stitch` permanece preservada como origem da migração. A Beta pública permanece **v0.7.0-beta.2** e não foi alterada.

> A especificação do repositório chama-se `PROJETO.md`; não existe `PROJECT.md`.

## Funcionalidades concluídas

### MVP 0.11 — lotes, capítulos e descoberta

- O projeto passou a manter uma coleção de `ChapterDocument` com um capítulo ativo. Importações locais e Online convergem para esse mesmo modelo; projetos antigos de capítulo único continuam abrindo como uma coleção com um único item.
- A importação local aceita imagens, uma pasta de capítulo ou uma pasta-raiz com subpastas, preservando ordem natural e sem misturar páginas. A importação Online preserva a separação do staging e os metadados disponíveis da fonte.
- A interface mostra os capítulos do projeto, permite ativá-los sem misturar páginas e processa análises sequencialmente. Capítulos concluídos podem ser revisados enquanto outro capítulo avança na fila; o capítulo ativo não é trocado pela conclusão posterior.
- A fila mantém cancelamento, pausa após o atual, remoção da fila sem excluir o capítulo e remoção explícita do projeto sem destruir o alvo em análise. Exportação em lote reutiliza o exportador atual e cria uma pasta determinística por capítulo.
- Persistência guarda capítulos, capítulo ativo e pendências de fila. Um capítulo interrompido retorna a estado seguro, sem iniciar automaticamente ao reabrir.
- Há instrumentação de desempenho para análise e Online. O experimento de proxy de detecção não substituiu o processamento normal: 75% e 50% não compensaram a perda/complexidade observada. Não houve mudança especulativa no lifecycle do Online.
- A UI multicápitulo foi compactada: a importação local fica no menu **Importar…** de **Imagens de origem**, e **Capítulos do projeto** reúne as ações em menus Analisar, Exportar, Remover e Fila, responsivos entre 2×2 e uma coluna.
- Regressões de UI anteriores que chamavam análise sem criar o capítulo comum foram ajustadas para exercitar o fluxo real. Não houve alteração no pipeline de análise, Online, exportação ou persistência por essa correção de teste.

Validação final do source: `python -m compileall -q lobistitch` **OK**; `python -m pytest -q tests` — **441 testes aprovados em 33,10 s**. O empacotamento de teste está bloqueado antes do PyInstaller: o vendor local não expõe `PyInstaller.__main__`; nenhum novo EXE ou ZIP foi gerado. Não houve publicação nem tag.

### MVP 0.10 — evolução da Importação Online

- A aba **Fontes** usa somente os metadados já confirmados do Suwayomi: nome amigável, versão, fontes e idioma. `pkgName` técnico saiu do texto principal e fica apenas em tooltip; como o contrato atual não fornece ícone de extensão, a UI usa um fallback neutro sem fabricar URLs. O filtro de idioma normaliza códigos como `pt-BR`, `en`, `ja` e `ko`.
- Resultados e fixadas usam `thumbnailUrl` já exposto pelo adapter. As capas são requisitadas de modo assíncrono, têm cache local pequeno e fallback neutro: falha de imagem não interrompe busca, pin ou download.
- Capítulos preservam número, nome, `sourceOrder`, scanlator e páginas, agora com multiseleção e fila sequencial de downloads nativos. Cada staging continua separado por capítulo; falhas parciais, cancelamento do atual ou da fila e o resultado por capítulo ficam visíveis. A incorporação local ainda acontece somente depois de o worker Online terminar, portanto as decisões Adicionar/Substituir/Cancelar continuam fora de callback ativo.
- Validação final: `python -m compileall -q lobistitch` OK; `python -m pytest -q tests` — **390 testes aprovados**. O onedir de staging abriu sem erro de Qt/DLL e gerou `dist\LobiStitch-0.9-beta.3-candidate-windows-x64.zip` (331.798.204 bytes, SHA-256 `F2105638803725563B9C68AFE2FDAC4FF0C9689FAF77C3D358DC5C900987608F`). O smoke humano do novo fluxo em lote permanece pendente; não houve publicação.

### MVP 0.8A — identidade LobiStitch e nova experiência local

- O pacote principal foi migrado de `smart_stitch` para `lobistitch` sem manter uma cópia paralela. `main.py`, testes e launcher local usam somente o pacote novo; a versão visível é **LobiStitch 0.8 Dev**.
- Novas configurações/runtime preferem `LOBISTITCH_*`. A leitura centralizada mantém `SMART_STITCH_*` apenas como fallback temporário, com precedência explícita da identidade nova. O launcher relativo agora se chama `LobiStitch.cmd`.
- Novos dados locais, cache, logs e recovery usam `%LOCALAPPDATA%\LobiStitch`. Se apenas `%LOCALAPPDATA%\SmartStitch` existir, ele é copiado de forma segura e a origem é preservada; se ambos existirem, nenhum é sobrescrito. QSettings seguem a mesma regra: importação única somente quando o store LobiStitch ainda está vazio, e toda gravação posterior usa a identidade nova.
- Projetos novos usam `.lobistitch`; `.smartstitch` continua abrindo e salvando no caminho original quando escolhido. O conteúdo JSON e `format_version: 1` não mudaram por branding, preservando cortes, revisões, produção e watermark.
- A tela vazia agora orienta a importar imagens ou abrir projeto. Uma barra superior reúne Novo, Abrir, Salvar, Importar, Analisar, Revisar e Exportar. O painel central preserva **Original contínuo**, **Saída / Editor** e **Comparação**; perfil, altura e janela ficam junto da análise, enquanto threads/escopo/resoluções/dispositivo ficam recolhidos em **Processamento avançado**.
- O preview diferencia sem depender só de cor: **CORTE REAL** usa linha sólida e define o fim exportado; **PONTO IDEAL** usa linha tracejada; **LIMITE MÁXIMO** possui rótulo próprio; e **PRÓXIMA SAÍDA** é uma área sombreada que existe apenas como contexto. Tooltips e legenda explicam cada marcador.
- A lista de saídas combina forma/texto com o estado (`● Seguro`, `◆ Revisar`, `▲ Risco alto`, `✎ Manual`, `✓ Aceito`). Ao selecionar um corte, o resumo contextual mostra posição, deslocamento, evidência de texto/balão e ação recomendada; o diagnóstico técnico completo continua recolhido.
- A tela Sobre identifica produto/versão e a pasta local de logs. O cache mostra tamanho aproximado e explica que a limpeza força recálculo futuro sem apagar projetos. O formulário de watermark agora oculta campos incompatíveis com o tipo, modo e agendamento escolhidos, mantendo o renderer e a persistência existentes.

Validação automática do 0.8A na raiz de origem: `python -m compileall -q lobistitch` e `python -m pytest -q tests` — **189 testes aprovados**. Na nova raiz oficial, `compileall` concluiu e a suíte final com `--basetemp` controlado passou **189 testes em 4,25 s**. Um smoke Qt offscreen iniciou a janela real pela nova raiz, confirmou título/empty state e encerrou sem erro. O smoke sintético completo de importação até exportação também passou e preservou os hashes das fontes.

A primeira tentativa de pytest na nova raiz encontrou `PermissionError` no diretório temporário global do Windows antes dos fixtures; não foi falha do produto. A repetição com temporário isolado passou integralmente e o diretório temporário foi removido. Clareza visual, ergonomia em 1080p/telas variadas e escalas Windows 100–200% continuam **NÃO VERIFICADAS** por avaliação humana.

### MVP 0.8A Final — polimento visual e ancoragem visível da watermark

- `lobistitch/ui/theme.py` concentra a identidade visual: fundo e superfícies escuras, um único azul de destaque, cores semânticas para seguro/revisão/risco/manual, estados de foco/hover/pressed/disabled, abas, listas, formulários, scrollbars, splitters, status e tooltips. Não foi adicionada dependência nem animação.
- A toolbar mantém o fluxo aprovado e passou a usar ícones vetoriais/nativos do estilo Qt com texto. Projeto e produção são separados por divisor; **Analisar** e **Exportar** possuem destaque moderado e estado desabilitado legível.
- As seções do fluxo usam superfície e título em vez de bordas pesadas. A revisão ganhou cinco badges com símbolo, número e texto, seleção de saída com contorno de destaque e hierarquia entre aceitar, editar, aprovar/próxima e risco alto, sem alterar nenhuma decisão de negócio.
- Zoom, legenda dos quatro marcadores e overlays semânticos agora ocupam três grupos visuais distintos sob o preview. A semântica de **CORTE REAL**, **PONTO IDEAL**, **LIMITE MÁXIMO** e **PRÓXIMA SAÍDA** permanece inalterada.
- Configurações ganharam introdução, cartões consistentes e contraste reduzido para **Processamento avançado**, que continua recolhido. O cache e todas as opções existentes permanecem disponíveis. Os três painéis principais não podem mais colapsar completamente por um estado antigo do splitter; larguras continuam ajustáveis. A rolagem global do painel direito descrita nesta etapa foi substituída pela arquitetura contextual abaixo.
- Refinamento após validação visual: o seletor **Econômico / Equilibrado / Preciso** voltou a aparecer também no primeiro cartão de Configurações e permanece sincronizado com **Preparar e analisar**, sem criar dois estados. A coluna é centralizada e limitada a 1.180 px em telas largas; em janelas menores os formulários quebram linhas, preservam somente rolagem vertical e não comprimem rótulos/campos. O viewport recebeu o mesmo fundo do tema, eliminando a superfície clara padrão do Qt.
- A causa da margem superior incorreta era uma divergência de definição de alpha: o trim tratava alpha até `3/255` como resíduo invisível, mas `watermark_visible_bounds()` aceitava qualquer alpha maior que zero. Padding, escala ou rotação podiam produzir pixels quase invisíveis acima do conteúdo e ancorar esse resíduo na margem, recuando a logo percebida.
- Trim e ancoragem agora compartilham `watermark_visible_bounds()`. O limiar é proporcional ao alpha máximo da camada, para permanecer estável após a opacidade global. `_anchored_origin()` continua sendo a única geometria para os quatro cantos e posiciona `visible_left/top/right/bottom` exatamente pela margem; preview e exportação continuam chamando o mesmo renderer.
- Regressões sintéticas cobrem quatro cantos, margem zero/positiva, logo opaca, padding transparente, resíduo alpha, trim, escala, rotação e equivalência de posição entre preview e arquivos PNG/JPG/WEBP reabertos. Um smoke estrutural cobre tema central, ícones, badges e os três grupos do preview.

Validação anterior local: `python -m compileall -q lobistitch` — **OK**; `python -m pytest -q tests` — **196 testes aprovados em 4,72 s**. Esse valor passou a ser o baseline formal da revisão estrutural abaixo.

### MVP 0.8A Final — arquitetura candidata a congelamento

- O painel direito deixou de ser uma coluna única rolável. `WorkflowPanel` mantém quatro páginas permanentes e livremente selecionáveis: **Preparar**, **Revisar**, **Produção** e **Exportar**. Somente uma etapa aparece por vez; não existe `workflow_scroll` global.
- **Preparar** concentra perfil Econômico/Equilibrado/Preciso, largura/resize, altura, janela, políticas de limite/upscale e a ação de análise. O perfil continua visível também como preferência sincronizada nas Configurações, sem criar dois valores concorrentes.
- **Revisar** reúne badges, filtro, navegação, lista compacta com scroll próprio, corte selecionado, edição em Y global, undo/redo/restauração e diagnóstico verdadeiramente recolhível. A seleção da saída sobrevive à troca de etapa. Em janela baixa, somente esta página recebe scroll local para não elevar a altura mínima da aplicação.
- **Produção** possui scroll somente dentro da própria página e concentra resize/presets, codificação PNG/JPG/WEBP e watermark. Os controles de geometria nessa página e em Preparar são espelhos do mesmo estado; uma alteração continua usando a matriz de invalidação existente.
- **Exportar** é curto: pasta do trabalho, padrão de nome, conflito, estimativa, ação principal de exportação e CSV secundário. A toolbar apenas navega para essa mesma página; ela não mantém um fluxo paralelo nem exporta sem mostrar o contexto.
- Após importação o workflow volta a Preparar. Uma análise com pendências abre Revisar e atualiza o indicador `Revisar (N)`; uma análise totalmente resolvida não força trabalho adicional. Navegar entre etapas não chama CTD, balões, scoring ou render semântico.
- A toolbar continua separando Projeto de Fluxo. Listas de fontes/saídas ganharam densidade maior e rolagem contida. O empty state e as três abas centrais permanecem inalterados.
- `lobistitch/ui/workflow.py` contém somente navegação/apresentação (`WorkflowStage` e `WorkflowPanel`); regras de análise, corte, watermark, exportação, cache e persistência não foram movidas para widgets.
- O projeto continua em `format_version: 1`. O estado opcional `interface.workflow_stage` é ignorável por leitores antigos; projetos sem esse campo abrem em Revisar quando possuem capítulo e em Preparar quando não possuem. `.lobistitch`, `.smartstitch` e posições legadas permanecem compatíveis.
- A ancoragem da watermark não foi recalibrada nesta rodada: o renderer já centraliza os quatro lados pela área alpha visível depois de trim, escala e rotação. As regressões existentes confirmaram margem simétrica e equivalência preview/exportação.

Baseline antes da mudança: `compileall` **OK** e **196 testes aprovados em 4,75 s**. Validação final: `compileall` **OK** e **203 testes aprovados em 5,64 s**. O conjunto focado de UI, produção/watermark e smoke passou **59 testes** antes da regressão final adicional. O smoke sintético completo existente reabriu projeto, preservou decisões/watermark, exportou e confirmou fontes inalteradas.

Fluxo humano real, ausência de scroll global em monitor físico, revisão de capítulo grande, 1080p, janela menor, DPI 125–200%, legibilidade, marcadores e ergonomia geral permanecem **NÃO VERIFICADOS**.

### Correção cirúrgica: SAFE semântico e watermark inteligente (2026-08-22)

- Foi centralizada a transformação de `SemanticRegion` entre fonte, capítulo global e janela local do planejador. Antes, a bounding box local era deslocada corretamente, mas os polígonos de máscara no metadata permaneciam globais durante a busca local. Agora caixa e polígono usam a mesma função arredondada; overlay, `ProtectionMap` e planejador voltam à mesma referência geométrica.
- O overlay continua mostrando todas as detecções, inclusive evidência suave. O planejador continua — deliberadamente — vetando somente texto/balão confirmado (`protection_strength=hard` ou confiança suficiente). Essa diferença explica por que uma região visível no overlay pode não ser uma proteção semântica confirmada; não se promoveu toda detecção visual a risco alto.
- A garantia contra `SAFE` passou a ser regra normal do pipeline, não apenas uma `assert`: o planejador passa ao seletor a máscara confirmada original e um envelope interno de **4 px**. Interseção real é proibida; linha apenas dentro desse envelope fica em `UNCERTAIN`/Revisar na linha livre mais próxima. Se nem essa linha existir, o resultado é Sem corte seguro; nenhuma normalização posterior pode manter `SAFE`/`SAFE_SHIFTED` sobre texto/balão confirmado.
- `visual_detail`, bordas, emendas, `source_edge` e `source_junction` continuam exclusivamente contextuais. A guarda de 4 px é aplicada somente a texto/balão confirmados; por isso não restaura a avalanche anterior de `HIGH_RISK`.
- A watermark inteligente agora usa ao menos a mesma guarda semântica de 4 px, mesmo quando um projeto antigo tiver distância configurada como zero; a distância configurada pelo usuário continua podendo ser maior. Colisão real ou proximidade imediata de texto/balão confirmado invalida o candidato antes de contraste e complexidade, sem sair da região escolhida.
- O diagnóstico interno/CSV passou a expor distância mínima para texto/balão confirmados, margem aplicada e regiões semânticas próximas, além da posição global, escolha e alternativa já registradas.

Validação sintética: máscara de balão pelo centro/borda, proximidade de poucos pixels, texto, texto+balão, alternativa limpa, janela completamente ocupada, máscara junto de detalhe/emenda, dois offsets globais com polígono, watermark em colisão/proximidade e ausência de posição segura. Nenhum caso com texto/balão confirmado recebe `SAFE`. A conferência visual nos capítulos reais continua **NÃO VERIFICADA**.

### Correção fina local pós-calibração (2026-08-22)

- O planejador agora registra por corte a quantidade de candidatos na janela, os vetados por semântica confirmada, os livres de semântica, os visualmente limpos, o candidato limpo mais próximo e se o ponto ideal já estava vetado. O CSV detalhado inclui também confiança, bounding box, estratégia e quantidade de polígonos das máscaras de balão confirmadas cruzadas.
- Texto confirmado e máscara/região de balão confirmada seguem como veto forte: a busca elimina suas interseções antes de comparar risco visual e distância. A regra normal do planejador rebaixa qualquer escape para revisão; a assertion permaneceu apenas como verificação de desenvolvimento. Se toda a janela válida estiver ocupada, o corte retorna `NEEDS_REVIEW_NO_SAFE_LINE`, sem ser promovido silenciosamente a seguro.
- `visual_detail`, `source_edge` e `source_junction` isolados continuam evidência contextual suave; a redução anterior de falsos `HIGH_RISK` foi preservada. A métrica de veto semântico não conta esses indícios como se fossem texto/balão.
- O diagnóstico agora permite classificar casos reais internamente: ausência de região de balão indica cobertura/detecção ausente; região presente cujo bbox/polígono não alcança a linha indica máscara parcial; interseção confirmada é vetada pela regra normal. A identidade de cada caso já ocorrido nos capítulos reais permanece **NÃO VERIFICADA**, mas não bloqueia esta correção.
- A ancoragem horizontal/vertical da watermark foi centralizada em `production.py` e usa o bounding box alpha efetivamente visível depois de trim, escala e rotação. À direita, a distância visual é `largura da saída - borda visível direita - margem`; o antigo cálculo prendia a borda do raster transparente/rotacionado e podia recuar o conteúdo. A resolução de posição fixa também não reutiliza mais uma sugestão inteligente anterior no preview.
- A interface normal mostra, em modo fixo, somente **Superior esquerda**, **Superior direita**, **Inferior esquerda** e **Inferior direita**; no modo inteligente, os mesmos quatro cantos e **Livre**. Valores persistidos antigos `left`, `right` e `center` continuam válidos internamente e são preservados até o usuário escolher explicitamente uma nova opção compatível.
- O resumo de análise e o log local mostram tempo, fontes, hits/misses de cache, inferências CTD/balões e contagens Seguro/Incerto/Risco alto, permitindo anotar comparações fria/quente sem criar benchmark novo.

Validação automática local: cortes com texto/balão, balão combinado a detalhe/emenda, alternativa limpa, janela semanticamente ocupada, indícios contextuais isolados e emenda forte; margem dos quatro cantos com logo opaca, trim transparente e rotação; preview/exportação compartilhados; persistência de posição antiga e agendamento de watermark. A validação visual nos dois capítulos usados na calibração permanece **NÃO VERIFICADA**.

### Refinamento pós-Beta: classificação, diagnóstico e watermark

- A camada de decisão agora distingue **proteção semântica rígida** de indícios estruturais: texto CTD de confiança suficiente e máscara forte de balão continuam impedindo um corte automático e o classificam como `HIGH_RISK` quando atravessados. `visual_detail`, bordas de fonte e emendas isoladas passam a ser evidência contextual, não sinônimo de proteção rígida.
- A escolha ainda procura toda a janela permitida e penaliza evidências suaves pela distância: uma linha distante de texto/balão, borda ou emenda recebe penalidade menor que uma linha vizinha. Quando houver alternativa visualmente limpa, ela é preferida; se a janela estiver semanticamente ocupada, o resultado continua `NEEDS_REVIEW`/`HIGH_RISK`, nunca `SAFE`.
- Uma emenda herdada somente chega a `HIGH_RISK` sem evidência semântica quando há sinal forte nos dois lados; uma emenda isolada, uma borda isolada ou detalhe visual ficam em `UNCERTAIN` com nível/razão explicável. O editor usa a mesma distinção: amarelo para risco contextual e vermelho somente para semântica rígida ou emenda severa.
- O CSV de calibração inclui agora interseção e distância para texto, balão, detalhe visual, borda e emenda, além do score, risco, deslocamento, estado e motivos já existentes. Esses campos enriquecem o diagnóstico sem poluir a lista principal.
- A região inteligente da watermark é uma restrição espacial efetiva: cantos usam os 40% correspondentes da saída e esquerda/direita a faixa lateral de 40%. Sem candidato, o diagnóstico informa **“Sem posição segura na região …”**; só há fallback fora dela se a opção explícita estiver marcada.
- A aplicação da watermark suporta **Todas**, **Saídas selecionadas** e **Intervalo / frequência**. O intervalo é inclusivo e visível em numeração humana: `de 2 até 20, a cada 3` aplica nas saídas 2, 5, 8, 11, 14, 17 e 20. Essa decisão é usada pelo preview, sugestões inteligentes e exportação, persiste nas configurações e no projeto `.lobistitch`/legado `.smartstitch`, e não invalida análise semântica.
- Uma logo configurada mas ausente não deixa mais `Errno 2` chegar ao fluxo normal de preview, estimativa ou exportação. O diálogo permite **Localizar imagem**, **Desativar watermark** (sem apagar caminho/estilo) ou **Cancelar**.

Validação sintética pós-Beta: a matriz de classificação cobre texto/balão atravessado, detalhe visual, borda+detalhe, emenda isolada, emenda severa, alternativa segura e janela sem alternativa. O comportamento anterior promovia todo detalhe/borda/emenda que entrasse em `hard_regions()` para risco alto; a regressão atual conserva risco alto para a semântica e para a emenda severa, reduzindo os demais casos a revisão explicável. A taxa em capítulos reais permanece **NÃO VERIFICADA**.

### Projeto persistente e recuperação (MVP 0.6)

- Projetos são arquivos JSON inspecionáveis com extensão corrente `.lobistitch` e `format_version: 1`; `.smartstitch` permanece aceito como formato legado. Eles guardam referências às fontes, planejamento, cortes automáticos/atuais, revisão, override de altura, produção, watermark, posições inteligentes/manuais e um pequeno estado útil da interface. Imagens, modelos, cache semântico e exports não são incorporados.
- `Novo`, `Abrir`, `Salvar`, `Salvar como` e `Fechar projeto` ficam no menu **Arquivo**. O título mostra `*` quando há alterações não salvas. Trocar/fechar com estado modificado oferece **Salvar**, **Descartar** ou **Cancelar**.
- O salvamento usa temporário, `fsync` e `os.replace`; uma falha não substitui o projeto anterior. Fontes próximas ao projeto usam caminhos relativos; caminhos externos permanecem absolutos.
- O autosave tem debounce de 1,8 s e grava uma recuperação separada em `%LOCALAPPDATA%\LobiStitch\recovery`. Recoveries legados são copiados pela migração segura quando não há raiz nova. Na abertura, somente uma recuperação válida e mais nova que o projeto salvo é oferecida. Recuperar mantém o projeto sujo para o usuário decidir onde salvar.
- Cada fonte registra dimensões, tamanho, `mtime_ns` e SHA-256 de amostras limitadas do início/fim. Ausência, alteração de metadados, dimensões ou conteúdo amostrado marca a análise como desatualizada. Fontes movidas podem ser relocalizadas por pasta, nome, dimensões e fingerprint, sem descartar as decisões salvas.
- A pilha completa de undo/redo reinicia ao reabrir, mas o estado humano final sobrevive: cortes manuais, sugestões aceitas, risco confirmado, override de altura, watermark manual, sugestão inteligente e posição automática usada para restauração.

### Invalidação explícita e preservação

- `lobistitch/invalidation.py` centraliza os níveis `NONE`, `EXPORT`, `WATERMARK`, `CUTS`, `ANALYSIS` e `GEOMETRY`. Formato, qualidade, compressão, pasta e nomes afetam somente exportação; aparência/posição da watermark não invalidam cortes; altura/janela invalidam cortes; detector/perfil invalidam análise; fontes, ordem e resize invalidam geometria.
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
- `QSettings` LobiStitch preserva tamanho/posição da janela, splitters, último modo de visualização, preferências globais e últimos diretórios de fontes/projetos. Estado específico do trabalho fica no projeto `.lobistitch` ou legado `.smartstitch`.
- Cache semântico possui chave versionada; entrada JSON corrompida é removida e vira cache miss. A tela informa quantidade/tamanho aproximado e mantém **Limpar cache** separado do runtime/modelos.
- Exportação trata falta de espaço com mensagem localizada, remove temporários e saídas finalizadas somente pela operação que falhou e preserva exports anteriores. Cancelamento continua atômico.
- Logs técnicos locais e rotativos (até três históricos de 1 MB) ficam em `%LOCALAPPDATA%\LobiStitch\logs`; registram projeto, recuperação, cancelamento e falhas de background/exportação. Não há telemetria, upload ou coleta remota.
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
- **Renderer compartilhado:** `lobistitch/production.py` aplica uma marca a uma única saída. Preview usa o mesmo renderer na porção exportável da saída; exportação usa-o antes da codificação. O contexto visual após o corte continua sem marca porque não pertence ao arquivo atual.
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
- O limite efetivo de threads é aplicado ao pool de tiles e aos runtimes OpenCV/PyTorch via `LOBISTITCH_MAX_THREADS` (`SMART_STITCH_MAX_THREADS` apenas como fallback legado). O pipeline pesado continua sequencial para preservar o working set incremental.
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

- `lobistitch/settings.py`: modelo persistente e testável das configurações, perfis e limpeza de cache.
- `lobistitch/performance.py`: medição de estágios e sampler leve de working set; não participa da decisão de corte.
- `lobistitch/semantic.py`: cache por estágio, métricas de CTD/balões e resolução adaptativa conservadora de balões no mesmo processo persistente.
- `lobistitch/review.py`: normalização explicável de confiança, resumo/filtros, fila de revisão e decisão de exportação por perfil.
- `lobistitch/ui/chapter_view.py`: viewport virtual assíncrono por tiles; nenhum detector é conhecido por esse widget.
- `lobistitch/ui/preview.py`: scroll por largura, navegação entre saídas e linha de corte arrastável com feedback de proteção.
- `lobistitch/ui/workflow.py`: navegação contextual estável das quatro etapas do painel direito, sem conhecer regras de negócio.
- `lobistitch/stitcher.py`: seleção/análise semântica por fontes, estado global do capítulo, histórico de edição, override e avaliação de segurança.
- `lobistitch/ui/main_window.py`: orquestra o fluxo importar → analisar → navegar → revisar → corrigir → comparar → exportar; processamento de imagem continua fora da UI.
- `lobistitch/export.py`: nomes configuráveis, política segura de arquivo existente, codificação PNG/JPG/WEBP, estimativa leve e relatório de tamanho/duração.
- `lobistitch/production.py`: filtros de resize e renderer único/testável de watermark convencional, sem conhecer UI, cortes ou detectores.
- `lobistitch/watermark_intelligence.py`: geração e pontuação conservadora de candidatos usando apenas pixels locais, `ProtectionMap` e cobertura semântica já existente; não inclui detector novo.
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

Última execução na raiz oficial do 0.8A Final: `python -m compileall -q lobistitch` — **OK**; `python -m pytest -q tests` — **203 passed em 5,64 s**. O baseline imediatamente anterior a esta reorganização era 196. A suíte principal permanece explicitamente `tests/`.

- `tests/test_identity_mvp08.py`: import exclusivo do pacote `lobistitch`, precedência/fallback das variáveis de ambiente, diretório LocalAppData novo, cópia segura do legado, conflito sem sobrescrita e migração única de QSettings.
- `tests/test_project_mvp06.py`: além das regressões anteriores, cobre criação `.lobistitch`, reabertura com `format_version: 1` e preservação de `.smartstitch` no caminho legado.
- `tests/test_ui_mvp03.py`: além das regressões anteriores, cobre empty state, ativação do workspace ao importar, barra do fluxo, About e presença textual/tooltip de corte real, ponto ideal e próxima saída.
- A suíte de UI agora cobre as quatro páginas, ausência de scroll global, toolbar navegando para o mesmo workflow, transição análise→Revisar, badge de pendências, preservação de seleção, diagnóstico recolhível, estado compartilhado Produção/Exportar, 120 fontes/60 saídas com scroll contido e persistência opcional da etapa sem alterar `format_version`.
- `tests/test_local_smoke_mvp08.py`: fluxo sintético completo de importar, analisar/planejar, mover corte, salvar `.lobistitch`, reabrir, aplicar watermark, exportar e conferir que os hashes das fontes não mudaram.

- `tests/test_post_beta_refinement.py`: regressões para classificação de texto/balão versus detalhe/borda/emenda, penalidade por distância, fallback de corte, agendamento 1-based da watermark, logo ausente e todas as regiões inteligentes.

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
  - workflow contextual sem scroll global; listas grandes e a página Produção mantêm rolagem local.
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
- `python -m compileall -q lobistitch`: concluído.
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
- Licenças do CTD, Ultralytics e checkpoint continuam exigindo revisão antes de distribuição conjunta.
- Não há OCR, tradução, inpaint, reconstrução de balões, nuvem ou funcionalidades fora do escopo desta fase.
- A equivalência visual do preview para JPG/WEBP com perdas, a ergonomia dos novos controles de modo/região e do arraste da watermark em monitor real, fontes TTF/OTF específicas, os formatos de imagem de watermark do usuário e a estimativa em capítulos reais são **NÃO VERIFICADOS** fora dos testes sintéticos/offscreen. A presença da watermark exportada em PNG/JPG/WEBP está coberta por reabertura e inspeção de pixels sintéticos.
- O texto da watermark usa uma fonte Windows comum quando nenhuma fonte é escolhida; disponibilidade/resultado em sistemas não Windows é **NÃO VERIFICADO**.
- O posicionamento inteligente implementado usa `ProtectionMap` e análise visual leve local; IA adicional, faces, personagens e painéis continuam explicitamente fora do MVP 0.5.
- A pontuação de contraste/complexidade é uma heurística inicial por variância local e luminância; taxa real de acerto visual, falsos positivos/negativos, adequação da margem padrão e qualidade de posicionamento consistente em capítulos representativos são **NÃO VERIFICADAS**.
- A análise sob demanda de watermark usa a fonte inteira candidata porque CTD/segmentador atuais trabalham por fonte. O número de inferências extras, cache hits e impacto de tempo/RSS em capítulo real para watermark inteligente são **NÃO VERIFICADOS**.
- O cache de cálculo da sugestão de watermark é de sessão, mas sugestões resolvidas e overrides manuais são persistidos no projeto. Após mudança relevante, o cálculo pode ser refeito reutilizando o cache semântico separado.
- A correção foi validada em imagens sintéticas e UI offscreen. Reproduzir a sessão intermitente original, com as configurações persistidas reais do usuário e capítulo real, permanece **NÃO VERIFICADO**.
- Não há ajuste automático de cor/contraste, detector de rostos/personagens/painéis ou novo OCR. Esses itens permanecem fora do MVP 0.5.
- A identidade de cada corte histórico em balão não pode ser inferida apenas pelas contagens agregadas: **NÃO VERIFICADO**. Isso não depende mais de CSV para a correção; o pipeline agora separa internamente proteção confirmada, proximidade, detecção suave e máscara transformada.
- A margem direita foi validada por pixels sintéticos com raster opaco, PNG com padding transparente e rotação; aparência em logos e capítulos reais, nos quatro cantos e em preview JPG/WEBP, é **NÃO VERIFICADA**.
- A comparação fria/quente foi instrumentada no resumo/log, mas a medição real dos dois capítulos desta calibração, sem cache semântico e depois com cache válido, é **NÃO VERIFICADA**.
- Esta correção é exclusivamente local. A Beta pública continua **Beta 2**; Beta 3 não foi criada e permanece condicionada à validação real e à distribuição por executável.
- A transformação e os vetos foram validados por imagens sintéticas reproduzíveis. Confirmar, nos dois capítulos reais, quais overlays eram proteção confirmada versus evidência suave e se a guarda de 4 px produz revisões aceitáveis permanece **NÃO VERIFICADO**.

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
24. Reanalisar os dois capítulos de calibração e, para cada balão atravessado, usar o overlay/diagnóstico detalhado para conferir se era evidência suave, máscara parcial ou proteção confirmada.
25. Fazer uma execução fria e outra quente do mesmo capítulo, anotando a barra de status/log: tempo, fontes, hits/misses, CTD, balões e estados dos cortes.
26. Conferir margem visual da watermark nos quatro cantos com logo opaca, PNG transparente com padding e logo rotacionada, comparando preview e PNG/JPG/WEBP exportados.
27. Nos dois capítulos de calibração, conferir que todo corte automático Seguro está fora da máscara verde de `ProtectionMap`; se houver item em Revisar a poucos pixels do balão, avaliar se a guarda curta de 4 px é ergonomicamente adequada.
28. Recalcular watermark inteligente nas quatro regiões e confirmar que ela não ocupa texto/balão nem troca de região quando não há posição segura.

## MVP 0.8A Final — compactação estrutural e congelamento da UI

### Estrutura consolidada

- A arquitetura principal continua Fontes à esquerda, Preview/Editor ao centro e workflow contextual à direita, com as páginas permanentes **Preparar**, **Revisar**, **Produção** e **Exportar**.
- Produção passou a usar três accordions reais: **Redimensionamento da saída** (aberto inicialmente), **Formato e qualidade** (fechado) e **Marca d'água** (fechado).
- A antiga seção interna `Exportação` foi renomeada para **Formato e qualidade**, eliminando ambiguidade com a etapa final **Exportar**.
- Configurações passou a usar os accordions **Processamento** (aberto), **Processamento avançado**, **Corte inteligente**, **Revisão e exportação**, **Visualização** e **Diretórios padrão** (fechados inicialmente).
- `Processamento avançado` agora realmente remove seu conteúdo do layout ao ser recolhido; o antigo `QGroupBox` checkable apenas aparente deixou de ser usado como mecanismo de disclosure.
- O componente reutilizável `CollapsibleSection` usa cabeçalho focável/acionável por mouse, Enter ou Espaço, indicadores `▸`/`▾`, nome/descrição acessíveis e não possui animação pesada.
- O estado aberto/fechado é persistido exclusivamente em `QSettings` sob `ui/accordions/*`. Nenhum campo foi adicionado ao projeto e `format_version: 1` permanece inalterado.

### Densidade e responsividade

- `Processamento avançado` usa `ResponsiveFieldGrid`: duas colunas de campos curtos em largura suficiente e uma coluna abaixo do breakpoint de 720 px.
- SpinBoxes e combos de valores curtos receberam larguras máximas coerentes; caminhos e mensagens continuam elásticos.
- Os controles de **Formato e qualidade** são condicionais: JPG mostra qualidade, PNG mostra compressão/otimização e WEBP mostra qualidade/lossless. A regra de exportação não foi alterada.
- Marca d'água mantém todos os controles e condicionais existentes; recolher sua seção não altera habilitação, conteúdo, agendamento, posições ou configurações de exportação.
- `Limpar cache` e `Exportar diagnóstico CSV` receberam peso visual discreto; `Estimar tamanho` permanece secundário. `Analisar capítulo` e `Exportar resultados` continuam sendo ações primárias.
- Scroll permanece apenas como fallback local nas páginas de Produção/Configurações; com as seções fechadas, o formulário extenso deixa de ser o mecanismo principal de navegação.

### Validação automática

- Baseline antes da alteração: `python -m compileall -q lobistitch` OK e **203 testes aprovados em 6,34 s**.
- Validação final: `python -m compileall -q lobistitch` OK e **210 testes aprovados em 7,65 s**.
- Novas regressões cobrem abertura/fechamento real, redução do `sizeHint`, teclado/acessibilidade, persistência em `QSettings`, defaults, Processamento avançado, layout responsivo, visibilidade por formato, preservação dos valores de watermark e compatibilidade do projeto.
- O smoke automatizado combina navegação/troca de páginas e reinício da UI com o fluxo sintético existente de análise, corte manual, watermark, salvamento/reabertura, exportação e verificação de que as fontes permanecem inalteradas.
- Nenhuma alteração foi feita em CTD, balões, `ProtectionMap`, scoring, planejamento, cache, streaming, renderer, exportação, persistência lógica ou formato de projeto.

### Validação humana pendente

- Aparência e ergonomia em 1080p, janela estreita e painel direito reduzido: **NÃO VERIFICADO** em monitor real.
- Escalas Windows 125%, 150%, 175% e 200%: **NÃO VERIFICADO** fisicamente; a responsividade foi validada somente por Qt offscreen.
- Densidade visual, foco por teclado, legibilidade dos cabeçalhos, sensação do scroll e fluxo real de watermark em capítulo longo: **NÃO VERIFICADO** humanamente.

Com esta compactação, a arquitetura principal do MVP 0.8A fica **congelada como candidata à 1.0**. Mudanças estruturais posteriores só devem ocorrer diante de bug grave ou falha crítica comprovada em validação humana. O MVP 0.8B não foi iniciado.

## Correção final de consistência do workflow — MVP 0.8A

- As quatro etapas agora compartilham o mesmo `CollapsibleSection`, indicadores `▸`/`▾`, teclado, acessibilidade, estilo e persistência em `QSettings`.
- **Preparar** usa **Preparação do capítulo** aberta por padrão. O formulário possui scroll local somente como fallback; **Analisar capítulo** fica fora dele e permanece fixo no rodapé da etapa.
- **Revisar** usa **Saídas para revisão**, **Corte selecionado** e **Diagnóstico detalhado**. A lista de saídas possui altura limitada a 280 px e scroll próprio. Selecionar uma saída com corte abre o editor; sem corte, os controles desaparecem e resta somente uma mensagem curta. O diagnóstico usa o mesmo accordion e fica fechado por padrão.
- **Produção** foi preservada com **Redimensionamento da saída**, **Formato e qualidade** e **Marca d'água**, sem alteração de lógica ou estado.
- **Exportar** usa **Destino e nomes** e **Opções finais**. O conteúdo possui scroll local de fallback; **Exportar diagnóstico CSV** e a ação primária **Exportar resultados** ficam fora dos accordions e sempre acessíveis.
- **Configurações** permanece com seus accordions consolidados, incluindo o grid responsivo de Processamento avançado.
- A abertura dos novos grupos é persistida somente em `ui/accordions/*`. Trocar de etapa ou recolher conteúdo não altera altura, nome, watermark, revisão, exportação, análise ou `format_version: 1`.
- A regressão intermediária encontrada foi o crescimento do `minimumSizeHint` da janela de 700 para 712 px ao adicionar o cabeçalho de Preparar. O formulário foi contido em scroll local e a regressão anterior de janela menor voltou a passar.

Validação desta correção: baseline com `compileall` OK e **210 testes aprovados em 6,37 s**; resultado final com `compileall` OK e **214 testes aprovados em 6,77 s**. O smoke dirigido das cinco áreas, análise, persistência visual e exportação sintética passou **7 testes em 0,83 s**. Avaliação visual em monitor 1080p, painel estreito e DPI 125–200% permanece **NÃO VERIFICADA** humanamente.

Checklist estrutural final: **Preparar — uniforme; Revisar — uniforme; Produção — uniforme; Exportar — uniforme; Configurações — uniforme**. As diferenças restantes são intencionais: ações de revisão ficam no contexto do corte, enquanto Analisar/Exportar ficam fixas; Revisar mantém scroll da página como fallback adicional por conter lista e editor.

## MVP 0.8A Final — preview autoexplicativo

- Os marcadores continuam nas coordenadas geométricas reais; somente seus rótulos agora usam um layout em coordenadas de tela. A prioridade é: **CORTE REAL**, ponto ideal, limite máximo e contexto da próxima saída.
- Marcadores de linha a até 6 px visuais são combinados em um rótulo único, mantendo `CORTE REAL` primeiro. Marcadores próximos, mas distintos, conservam linhas separadas e recebem rótulos empilhados sem sobreposição. Em viewport estreito, um rótulo combinado pode virar múltiplas linhas para permanecer legível dentro da área disponível.
- **PRÓXIMA SAÍDA** é tratada como contexto: seu rótulo é colocado dentro da área sombreada, na faixa direita, e usa o fallback curto `PRÓXIMA` quando a altura não comporta o texto completo. Ele não disputa a faixa dos marcadores de linha.
- A linha de corte editável agora informa a interação por cursor vertical, espessura/handle `↕` no hover e tooltip **Arraste para ajustar o corte**. Durante o arraste, um feedback temporário mostra `Y` global e deslocamento em relação à posição automática; o preview só solicita alteração lógica na soltura, preservando o fluxo existente que transforma um corte efetivamente movido em Manual.
- A watermark editável usa a mesma linguagem: cursor de mover, handle `✥`, tooltip **Arraste para reposicionar** e feedback temporário de `X`/`Y`. Hover não altera a posição, a classificação, a decisão manual nem qualquer geometria lógica.
- Nenhuma mudança foi feita em CTD, balões, `ProtectionMap`, scoring, planejamento, guarda semântica, cache, streaming, renderer/exportação, persistência ou formato de projeto.

Validação desta rodada: baseline **214 testes aprovados**; `python -m compileall -q lobistitch` concluiu e a suíte final passou **221 testes em 7,71 s**. As 7 regressões novas cobrem marcadores coincidentes/próximos, prioridade do corte real, contexto da próxima saída, topo/viewport estreito em zoom 50–200%, hover/tooltip/handle de corte, feedback de arraste e equivalência da interação da watermark. Um smoke Qt offscreen abriu a janela real, configurou preview sintético, arrastou corte, alternou abas, mudou zoom/redimensionou a janela e fechou sem erro.

Validação visual em capítulos reais, 1080p e DPI Windows 125–200% permanece **NÃO VERIFICADA**. Ainda é necessário conferir se a tolerância visual de 6 px, a pilha de rótulos em casos densos, os handles e os tooltips permanecem confortáveis no uso diário.

## Próximo marco recomendado

Validar humanamente a arquitetura congelada do 0.8A Final em um capítulo autorizado: Preparar → Revisar → Produção → Exportar. Conferir compactação dos accordions, responsividade em 1080p/janela menor, DPI 125–200%, revisão sequencial, watermark e exportação. Corrigir somente falhas reproduzidas antes de iniciar o MVP 0.8B.

## MVP 0.8B — executável Windows e distribuição local

- A única base usada para esta etapa foi `C:\Projetos\LobiStitch`. As pastas históricas `C:\Projetos\Smart stitch` e `C:\Projetos\LobiStitch - Beta Publish` não foram lidas como fonte, alteradas, usadas como staging ou incluídas no bundle.
- O build reproduzível é `python tools/build_windows.py`. Ele limpa somente `build/windows` e `dist/windows`, gera `dist/windows/LobiStitch/LobiStitch.exe`, cria `dist/LobiStitch-0.8-dev-windows-x64.zip`, valida o staging e grava `build/windows/build-report.json`.
- O empacotador escolhido foi **PyInstaller 6.18.0 em modo onedir/windowed**. A prova mínima confirmou PySide6, `LobiStitch.exe` e a inclusão dos bridges; Nuitka/pyside6-deploy não estavam instalados e não justificavam um segundo build final para esta arquitetura com worker externo já validada.
- A UI é empacotada com o runtime interno do PyInstaller. CTD e segmentação compartilham um único Python privado em `_internal/worker-python` (Python 3.11 CPU), evitando duplicar Torch/OpenCV em executáveis independentes. Os bridges e o repositório CTD ficam em `_internal/lobistitch` e `_internal/comic-text-detector`.
- Checkpoints não são distribuídos. Em modo empacotado, o programa procura e baixa de forma validada para `%LOCALAPPDATA%\LobiStitch\models`; arquivos antigos válidos em `%LOCALAPPDATA%\SmartStitch\models` continuam sendo somente fallback de leitura. O download usa `.part`, tamanho e SHA-256 fixados e finalização atômica. Sem modelos, o diálogo permite baixar, continuar no fallback sem proteção semântica ou cancelar.
- A configuração mutável do Ultralytics também é redirecionada para `%LOCALAPPDATA%\LobiStitch`, evitando perfil de desenvolvimento ou diretórios relativos ao executável. Modelos, cache, logs e recovery continuam fora do bundle.
- Redução segura aplicada ao worker: headers, bibliotecas estáticas `.lib` do Torch, ferramentas/venv auxiliares de build e os pacotes não usados `polars`, `_polars_runtime_32` e suas metadata. `wandb` e `torchsummary` foram preservados depois de o smoke confirmar que o CTD os importa. Nenhum checkpoint, cache, projeto, log, recovery ou caminho pessoal entrou no artefato.
- Artefato final: **942,18 MiB** descompactado, **21.163 arquivos**; ZIP **316,33 MiB** (compressão de 66,4%). SHA-256: `75C6AAA0D69236B42DD7C81BCCD125D5FBD5F6143E65CE4877E4C030D34AA030`. O maior componente é o worker privado (842,53 MiB), seguido por PySide6 (91,89 MiB). Torch CPU e OpenCV continuam sendo os principais arquivos individuais.
- `LICENSE`, `LICENSE-AGPL-3.0.txt` e `THIRD_PARTY_NOTICES.md` são copiados para o bundle. Os checkpoints continuam externos, portanto não são redistribuídos.

### Validação 0.8B

- Baseline real antes da fase: `python -m compileall -q lobistitch` OK; `python -m pytest -q tests` — **221 testes aprovados em 8,00 s**.
- Validação final: `python -m compileall -q lobistitch tools` OK; `python -m pytest -q tests` — **226 testes aprovados em 10,12 s**.
- Novas regressões cobrem SHA/tamanho de modelo, download atômico, cancelamento sem `.part`, paths relativos à base oficial e isolamento da configuração do Ultralytics no diretório atual do LobiStitch.
- Smoke do bundle final: o worker privado carregou Torch CPU, OpenCV, CTD e Ultralytics; o CTD detectou texto na imagem sintética e o segmentador de balões respondeu sem erro. O `LobiStitch.exe` iniciou de uma cópia em `C:\Temp\LobiStitchSmoke-0.8B-çã`, com espaço/Unicode, sem `python.exe` no `PATH`, sem `PYTHONPATH`, sem fontes históricas e com fallback sem modelos. A cópia temporária foi removida após a validação.

### Limitações e próximo passo

- Download real de checkpoint pela interface, cancelamento visual e recuperação de download: **NÃO VERIFICADO** contra a rede nesta etapa; a lógica foi coberta por testes sintéticos.
- Fluxo completo interativo do EXE (importar, analisar, editar, salvar/reabrir e exportar PNG/JPG/WEBP): **NÃO VERIFICADO** manualmente no artefato; a suíte de source e os bridges do bundle passaram separadamente.
- Janela visível sem console, DPI e ergonomia do diálogo de primeiro uso: **NÃO VERIFICADO** por inspeção humana; o executável foi gerado com `--windowed` e permaneceu ativo no smoke offscreen.
- Windows limpo/VM, performance de abertura/memória e modelos baixados em LocalAppData por usuário final: **NÃO VERIFICADO**. Esses testes são necessários antes de qualquer Beta 3.
- As duas pastas históricas não são necessárias para desenvolver/buildar a base oficial atual, mas devem permanecer preservadas até decisão explícita do usuário. Nenhum Beta, tag, Release, instalador ou publicação foi criado.

### Correção localizada 0.8B — download real de checkpoints

- A URL do CTD já era válida e continua pinada na release `beta-0.2.1` de `zyddnys/manga-image-translator`: `comictextdetector.pt.onnx`, **94.669.756 bytes**, SHA-256 `1a86ace74961413cbd650002e7bb4dcec4980ffa21b2f19b86933372071d718f`.
- A URL do detector de balões retornava HTTP 404 porque apontava para o nome inexistente `manga109-balloon-yolo11n-seg.pt`. O repositório oficial pinado do Hugging Face expõe `best.pt`; o manifesto agora usa esse nome, na revisão `f9a4108c4955136a810e5e92207972f3fb3a65fd`, com **12.003.405 bytes** e SHA-256 `4028152940f7c910f40192f46ede3b3f6c7129e5c76849c324d3564f8ac50198`.
- O arquivo local com o nome antigo permanece como fallback compatível quando o SHA/tamanho são válidos. Nenhum arquivo válido é apagado por falha do outro download.
- Download e UI agora identificam o modelo que falhou, traduzem HTTP 404 e erro de validação sem exibir URL longa, preservam o modelo anterior instalado e reativam **Baixar agora** para retry. `download_model()` reutiliza arquivo já verificado, evitando redownload do CTD após uma falha posterior de balões.
- Validação upstream real baixou ambos os arquivos, conferiu tamanho e SHA-256. O `LobiStitch.exe` reconstruído foi iniciado com `%LOCALAPPDATA%` temporário e limpo; ele instalou CTD e `best.pt` em `%LOCALAPPDATA%\LobiStitch\models`, sem `.part` residual. O bridge CTD detectou texto sintético e o bridge de balões carregou/inferiu sem erro usando esses arquivos. O diretório real do usuário, que já continha CTD de tentativa anterior, foi preservado.
- Regressões adicionais cobrem HTTP 404, hash inválido, limpeza de `.part`, preservação do primeiro modelo quando o segundo falha, retry sem redownload do arquivo validado e reabilitação do botão no diálogo.
- Validação final: `python -m compileall -q lobistitch` OK e `python -m pytest -q tests` — **231 testes aprovados em 9,08 s**.
- Bundle reconstruído: **942,18 MiB** descompactado, ZIP **316,33 MiB**, SHA-256 `02B1CD1D04C9F4BAA68787CC2065FED07E2DEEFEB60DDB514A3E152688A4BF8D`. Nenhuma publicação/Beta 3 foi criada.

### Correção localizada — CTD em caminho Unicode e diagnóstico contextual

- A indisponibilidade de CTD observada na análise real não era limitação do harness: o OpenCV 4.10 não carregava o checkpoint ONNX por nome de arquivo quando o caminho de `%LOCALAPPDATA%` continha `Usuário`. O checkpoint instalado permanecia válido (94.669.756 bytes, SHA-256 `1a86ace74961413cbd650002e7bb4dcec4980ffa21b2f19b86933372071d718f`).
- A ponte CTD agora entrega checkpoints em caminhos não ASCII ao OpenCV por buffer `numpy`, preservando o carregamento normal por nome de arquivo para caminhos ASCII. A mesma ponte foi reconstruída no worker privado do bundle; source e bundle concluíram inferência real no checkpoint instalado.
- O diagnóstico de revisão separa agora texto/balão confirmado, guarda semântica, borda/emenda contextual e `visual_detail` contextual. `visual_detail` não é descrito nem persistido como proteção rígida. A classificação, pesos, planner e gates de corte não foram modificados.
- Projetos/recoveries já salvos preservam seu diagnóstico histórico; a descrição corrigida passa a ser persistida em novas análises ou reanálises, sem alterar decisões humanas silenciosamente.
- Validação desta correção: `python -m compileall -q lobistitch` OK; `python -m pytest -q tests` — **235 testes aprovados em 15,22 s**. A validação visual de um capítulo real reanalisado no executável continua **NÃO VERIFICADA**.

### Correção localizada — risco visual em fundos escuros

- A causa era a métrica visual de `line_risk`: ela somava fração de pixels escuros e escuridão absoluta. Assim, uma faixa inteiramente preta, cinza ou branca — sem texto, balão, emenda ou detalhe — recebia risco mínimo artificial de cerca de **0,50** no preto e não podia satisfazer o limiar `SAFE` de **0,12**.
- O risco visual agora mede somente variação local (`desvio-padrão / 96`); e o fallback `visual_detail` só marca linhas com contraste horizontal. Fundo uniforme preto, cinza e branco passa a ter risco comparável (zero) e permanece elegível. Não houve alteração no limiar `SAFE`, janela, planner, `ProtectionMap`, guards semânticos, CTD, detector de balões, classificação manual, exportação ou watermark.
- As proteções fortes continuam inalteradas: texto/balão confirmado e sua guarda ainda vetam a linha; emenda severa continua `HIGH_RISK`. Os testes sintéticos cobrem fundos uniformes, SFX/linhas/textura escuros, texto/balão confirmado e emenda severa em fundo preto.
- Replanejamento controlado com os mesmos parâmetros (`Equilibrado`, 4000 px, janela 15%, altura estrita) e os mesmos resultados semânticos: **DARK-KR** passou de 19 `UNCERTAIN`/16 `HIGH_RISK` para 11 `SAFE`/16 `SAFE_SHIFTED`/7 `UNCERTAIN`/2 `HIGH_RISK`; **DARK-EN**, de 28 `UNCERTAIN`/13 `HIGH_RISK` para 7 `SAFE`/27 `SAFE_SHIFTED`/6 `UNCERTAIN`/3 `HIGH_RISK`. Os riscos altos remanescentes no diagnóstico controlado intersectam balões confirmados (e, em um caso, texto confirmado). O controle **LIGHT-KR** permaneceu semanticamente protegido: 13 `SAFE`, 13 `SAFE_SHIFTED`, 5 `UNCERTAIN`, 3 `HIGH_RISK`, sendo os riscos altos remanescentes associados a balões confirmados.
- Validação final: `python -m compileall -q lobistitch` OK; `python -m pytest -q tests` — **239 testes aprovados em 7,25 s**.
- A redução de revisão e a aparência dos três capítulos reais reanalisados, principalmente SFX/linhas brancas sobre preto e emendas em páginas escuras, continuam **NÃO VERIFICADAS** por inspeção humana após esta correção.

### MVP 0.8A.1 — auditoria funcional de interface

- A revisão das páginas Preparar, Revisar, Produção, Exportar e Configurações eliminou dependências de refresh manual: ao terminar análise ou abrir projeto, a lista, contadores, badges, seleção e editor de Revisar são atualizados pela mesma rotina. Atualizações ordinárias de lista continuam preguiçosas e não iniciam render de preview sem seleção explícita.
- **Preparar** agora separa claramente `Manter largura original` de `Definir largura`; o campo em px e a opção de ampliar imagens menores só aparecem no modo definido. A qualidade de resize foi removida de Preparar e permanece em Produção. O texto do limite rígido passou a explicar a regra sem alterar seu comportamento.
- O runtime atual é explicitamente **CPU-only**: Dispositivo é uma seleção não editável com somente `CPU`; valores legados vazios/inválidos ou `cuda:0` voltam com segurança para `cpu`.
- Preferências persistidas inválidas são normalizadas para defaults/bounds seguros antes de chegarem aos widgets (perfil, enums, threads, dimensões, zoom, formato, qualidade, largura e dispositivo). Isso não muda projetos válidos.
- Regressões adicionadas cobrem refresh pós-análise, estado vazio, largura original/definida, qualidade fora de Preparar, dispositivo CPU-only e normalização de preferências legadas. A suíte final passou com **244 testes em 9,61 s**; smoke Qt dirigido do fluxo/accordions/responsividade passou com **4 testes em 0,61 s**.
- Não houve alteração em core, heurísticas, planner, CTD/balões, `ProtectionMap`, watermark inteligente, cache semântico, exportação ou bundle. A validação humana em 100/125/150% DPI, capítulo grande e fluxo interativo completo continua **NÃO VERIFICADA**.

### MVP 0.9A — Online Engine (concluído)

- O módulo opt-in `lobistitch.online` continua sem UI e não inicia Java ao importar ou construir o backend. O manifest usa o store Keiyoushi moderno pinado em `index.pb`, com nome, assinatura e `isLegacy=false` registrados; a configuração compatível do Suwayomi 2.3.2243 grava somente a URL do store porque essa versão lê `server.extensionStores` como lista de strings.
- A instalação de extensões provenientes do Store usa exclusivamente a mutation oficial `updateExtension(input: { id, patch: { install: true } })`. O schema vivo confirmou `UpdateExtensionInput`, `UpdateExtensionPayload`, `mutation updateExtension` e o nome GraphQL gerado `UpdateExtensionPatchInput` (campos `install`, `update`, `uninstall`). O upload `installExternalExtension` não é necessário para o fluxo normal e a instalação manual de APK/JAR externo permanece fora do escopo.
- O adapter expõe somente operações de alto nível para instalar, atualizar e remover extensões, procura fontes por nós e prefere `pt-BR`, depois `en`. IDs de fonte são enviados como `LongString`, não como número JSON. `SOURCE_UNAVAILABLE`, erro GraphQL, pacote ausente e confirmação inconsistente de instalação recebem erros explícitos.
- Smoke isolado real: MangaDex 1.4.212 foi instalada pelo Store oficial; a fonte `MangaDex (PT-BR)` foi confirmada, uma busca real foi fixada, o pin foi recuperado após restart sem nova busca e a variante inglesa atualizou diretamente 130 capítulos de `Yotsuba&!`. O download nativo do primeiro capítulo reportou progresso de fila/download, retornou 48 páginas, preparou staging ordenado `0001` a `0048` e validou importabilidade pelo importador atual. Um segundo capítulo foi enfileirado, cancelado por `dequeueChapterDownload` e não publicou novo staging. Todos os smokes usaram raízes isoladas sob a base oficial; nenhum `java.exe` ficou ativo.
- O encerramento do manager usa `CTRL_BREAK` em grupo de processo próprio para acionar o shutdown hook do Java; kill permanece somente como fallback. Isso preservou a instalação do Store entre stop/start no smoke isolado.
- A persistência de accordions foi corrigida sem alterar controles de trabalho: uma preferência explicitamente recolhida persiste mesmo quando coincide com o default; em ambiente Windows sem acesso ao store de usuário existe fallback transitório de uma reabertura, sem contaminar novas janelas. Os 11 testes de acordions/UI passaram.

### MVP 0.9B — Interface e integração de Importação Online (concluído)

- O painel **Imagens de origem** ganhou `Importar online`, sem criar quinta etapa do workflow. O diálogo modal tem as abas **Fixadas** (padrão) e **Buscar**, trabalha somente com MangaDex homologado e não expõe marketplace, WebView, login, bypass ou URLs de artefatos.
- O componente local continua estritamente opt-in: só é preparado após abrir o diálogo e confirmar a preparação. A tela de primeiro uso informa tamanho aproximado, progresso e cancelamento em linguagem de produto; instalação, inicialização, fonte, busca, refresh, download e parada executam em worker Qt próprio.
- Pins persistem por `source_id + URL/obra`, portanto títulos iguais de fontes distintas não se fundem. O registro local também guarda última atualização, capítulo mais recente e último capítulo importado; indisponibilidade da fonte não apaga pins. Refresh usa o pin diretamente, sem nova busca.
- Capítulos usam o downloader nativo, exibem progresso e entram somente após staging ordenado/importável. A ação converte as páginas pelo mesmo `load_image_items` já usado pelo importador local; com fontes existentes, o usuário escolhe adicionar, substituir ou cancelar (padrão seguro). Cancelamento pede dequeue e não publica staging parcial.
- Configurações possui seção recolhida **Importação online** com estado, tamanho, fonte homologada, versão, abrir/verificar e remoção confirmada. A remoção não apaga pins nem staging já referenciado por projeto.
- Testes offline cobrem pins iguais por fonte, metadados de refresh/import, dialog offline e registro somente após a aceitação das páginas. A compatibilidade e ordem do staging continuam cobertas por `test_online_mvp09a.py`.
- Smoke real novo, todo sob `.online-mvp09b-real-smoke-fresh`: extensão MangaDex instalada por `updateExtension`, busca/pin, stop/start e capítulos recuperados diretamente do pin sem busca (`Yotsuba&! - Yanda&! (Doujinshi)`), 56 páginas em staging validável e uma segunda fila nativa cancelada sem novo staging. A checagem posterior confirmou zero `java.exe`.
- Validação final: `python -m compileall -q lobistitch` — OK; `python -m pytest -q tests --basetemp ...` — **258 testes aprovados**. Não houve alteração de core, heurísticas, UI de workflow, rebuild de EXE, release ou publicação.

### MVP 0.9B.1 — auditoria final de marca d'água (concluído)

- A causa de divergência potencial era geométrica: âncoras fixas já usavam alpha visível, mas posicionamento inteligente, colisão, repeat, drag e hitbox ainda mediam o raster transformado inteiro. PNGs com padding transparente ou rotação podiam, portanto, criar margem aparente e proteção incoerentes — especialmente nas bordas direita/inferior.
- `WatermarkGeometry` passou a ser a fonte única do raster transformado e dos bounds de alpha visível pré-opacidade. Preview, exportação, âncoras fixas, posições inteligentes, repeat, snap e drag consomem essa mesma geometria. Margens são aplicadas ao conteúdo visível nos quatro lados; raster transparente pode ficar fora do canvas, mas conteúdo visível não.
- Opacidade não altera geometria; rotação e escala recalculam raster/bounds; logos totalmente transparentes ou corrompidas retornam erro de domínio amigável. Pins manuais legados continuam preservados e editáveis, inclusive quando uma saída posterior é pequena demais para acomodar a marca.
- A suíte dedicada cobre raster versus alpha visível, padding assimétrico, quatro âncoras, margens 0/5/20, escalas, rotações 0/15/45/90/180/270, opacidade, inteligente/fallback, proteção semântica, repeat/schedule, drag/snap e PNG/JPG/WEBP. O smoke usou uma página real já presente no staging isolado e logo temporária: no caso fixo, raster `142×122`, alpha visível `(17,15)-(119,105)` e margens visíveis direita/base de `19 px`; inteligente/free também exportou pela mesma geometria.
- Não havia logo configurada nem imagem de marca disponível no estado local para medir a arte pessoal observada; por isso nenhuma medida foi atribuída a ela. A reprodução determinística com padding assimétrico comprova a causa no programa e evita inferência sobre dados pessoais.
- Auditoria complementar por invariantes: foi encontrada uma segunda quebra de pipeline. `suggest_placement()` registrava corretamente `Sem posição segura`, mas o renderer aceitava qualquer placement inteligente persistido e podia desenhar o candidato rejeitado sobre texto CTD/balão. Agora somente `Ótima`/`Boa`/`Aceitável` ou uma decisão manual explícita são renderizáveis; posição automática fora do canvas não é clampada silenciosamente. Preview fica sem marca e exportação é bloqueada com erro recuperável até recalcular ou decidir manualmente.
- A distância de proteção `0` agora significa exatamente nenhuma folga adicional, sem desligar a caixa semântica confirmada. A repetição usa o mesmo `WatermarkGeometry` no scorer e no compositor, emitindo apenas instâncias completas com alpha visível dentro da saída; cada uma é verificada contra proteção, região e clipping.
- Regressões novas cobrem os quatro cantos com proteção `0/4/20`, fallback desligado/ligado, candidato inteligente rejeitado que não pode alcançar preview/export, instâncias repetidas completas e persistência dos insets visíveis. O smoke CTD real em `0001.png` confirmou que o candidato superior-direito `(483,0)-(600,21)` intersectava o texto confirmado `(454,18)-(559,33)` e foi rejeitado; o escolhido `(406,256)-(523,277)` não intersectou proteção. Preview e PNG exportado foram idênticos byte a byte. Não havia logo pessoal configurada para uma medição atribuível a ela.
- UX de exportação: placements inteligentes não renderizáveis são identificados antes do worker, somente entre as saídas programadas. Um diálogo único permite revisar diretamente a primeira saída, cancelar, tentar fallback temporário/recalculado apenas nas afetadas ou exportar explicitamente sem marca nelas. A última alternativa cria uma programação transitória da requisição e não muda o projeto; o exportador mantém sua recusa como defesa final.
- Validação final: `python -m compileall -q lobistitch` — OK; `python -m pytest -q tests --basetemp ...` — **361 testes aprovados**. Nenhuma alteração foi feita no planner, `line_risk`, CTD, balões, ProtectionMap base, Online, EXE ou publicação.

### MVP 0.9C — QA, licenças e candidata local à Beta 3

- A versão visível e o artefato foram normalizados para **LobiStitch 0.9 Beta 3 Candidate**. O pipeline oficial `python tools/build_windows.py` continua em PyInstaller onedir/windowed, agora produz `dist/LobiStitch-0.9-beta.3-candidate-windows-x64.zip` e recusa sobrescrever uma candidata existente.
- A auditoria encontrou e corrigiu dois problemas localizados de robustez/privacidade: cancelamento durante a cópia para staging agora remove o diretório transitório `*.part`; e o bridge CTD não inclui mais um exemplo de caminho de perfil pessoal. A regressão cobre a limpeza de staging cancelado.
- `THIRD_PARTY_NOTICES.md` agora separa componentes distribuídos, componentes/modelos baixados no primeiro uso e serviços externos; registra CTD `comictextdetector.pt.onnx`, balões `best.pt`, Suwayomi 2.3.2243, Temurin 21.0.12.1+1, Keiyoushi e a limitação de candidata não assinada. Modelos, JRE, Suwayomi, extensões, cache, pins e projetos continuam fora do ZIP.
- Build final: **988.017.807 bytes** descompactados, **21.163 arquivos**; ZIP **331.760.511 bytes** (316,39 MiB), SHA-256 `B6A5D75428461442576ED44B36BFB7A4D20903C88A8C19139C25EBF061631394`. A auditoria do ZIP encontrou zero artefatos proibidos e confirmou notices e ausência da antiga referência de caminho pessoal.
- Smoke do bundle fora da source, em caminho com espaço/Unicode, iniciou `LobiStitch.exe` com `PYTHONPATH` vazio e sem Python no `PATH`; nenhum Online Engine foi criado automaticamente. Os workers privados do bundle executaram CTD real (4 regiões) e balões em imagem com caminho Unicode, usando pesos externos ao ZIP.
- First-use Online foi refeito em raiz isolada nova: JRE/JAR validados, MangaDex PT-BR instalado, busca, pin, refresh de One Piece (63 capítulos), download nativo de 53 páginas em ordem e importabilidade confirmada. Stop/start recuperou o pin sem nova busca. O cancelamento real de outro capítulo retornou `DOWNLOAD_CANCELLED`, não publicou staging nem `.part`, e deixou zero `java.exe`. Uma obra retornada pela busca sem capítulos reportou honestamente `No chapters found`; fontes com capítulos permanecem utilizáveis.
- Validação final do source: `python -m compileall -q lobistitch` — OK; `python -m pytest -q tests` — **363 testes aprovados**. Não houve publicação, tag, release, instalador ou alteração da Beta pública.

### Beta 3 Candidate — correção de acesso à Importação Online

- A integração 0.9B do diálogo online permanecia ativa no painel de fontes e em Configurações, mas os pontos de descoberta inicial não a expunham: toolbar continha somente `Importar` local e o estado vazio só oferecia imagens locais/abrir projeto. A ação não era flag, falha opcional nem exclusão do bundle.
- A toolbar agora mantém `Importar` para o seletor local e adiciona `Importar online…`; o estado vazio expõe `Importar imagens…`, `Importar online…` e `Abrir projeto…`. As duas entradas online chamam o fluxo opt-in existente, sem modificar engine, GraphQL, pins, downloader, planner ou watermark.
- Regressões validam as duas entradas, preservação do seletor local, primeiro uso sem engine e as abas `Fixadas`/`Buscar` com engine disponível. `compileall` passou e a suíte ficou em **365 testes aprovados**.
- A candidata foi reconstruída pelo pipeline oficial. O ZIP atual mede **331.760.990 bytes** e SHA-256 `163F73CA422C2A26A6CB3518F3FF1794AE697628FDAFD912AA5ED8B0E03A340D`; a candidata anterior foi preservada apenas como obsoleta em `dist/archive/...pre-online-entry-fix...zip`.
- Smoke externo em dados locais isolados confirmou no EXE: controle `Importar online…` visível, clique abre `Preparar importação online` sem engine e `Importar imagens…` continua abrindo o seletor nativo. Não houve publicação.

### Beta 3 Candidate — correção bloqueante do first-use Online

- O EXE da candidata anterior reproduziu a falha no primeiro download do first-use, antes de JAR/JRE/hash/engine/GraphQL. O traceback local identificou `AttributeError: 'CancellationToken' object has no attribute 'cancelled'` em `online.engine._download`; a causa não era Suwayomi, Keiyoushi, MangaDex ou o bundle TLS.
- O downloader agora usa o contrato compartilhado `CancellationToken.raise_if_cancelled()` entre chunks. A regressão cobre cancelamento no download de first-use e confirma que nenhum arquivo final ou `.part` é publicado. Exceções inesperadas passam a registrar traceback no log local e a mensagem deixa de ser genérica, identificando a classe e orientando aos logs.
- Validação final: `python -m compileall -q lobistitch` — OK; suíte completa em dois blocos — **367 testes aprovados**. A candidata foi reconstruída: ZIP **331.760.104 bytes**, SHA-256 `2ABED95799336EF82DBC58BA8205101338E7B8355F317984393EC410ADACD1B5`.
- Smoke UI real do EXE em dados isolados: `Importar online` → first-use → download/validação de JAR e JRE → Suwayomi loopback → MangaDex pronto → busca real → pin de One Piece → capítulos reais exibidos. Shutdown final deixou zero `java.exe`. Não houve publicação.



