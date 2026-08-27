# Changelog

## LobiStitch 0.9 Beta 3 — em preparação

Grande evolução do LobiStitch desde a última Beta pública.

### MVP 0.11 — lotes e multicápitulo

- novo modelo `ChapterDocument` para capítulos Local e Online;
- projetos podem manter vários capítulos independentes;
- importação local por imagens, pasta ou pasta-raiz com subpastas;
- importação Online em lote mantendo capítulos separados;
- fila sequencial de análise;
- revisão de capítulos concluídos enquanto a fila continua;
- cancelamento, pausa após capítulo atual e remoção da fila;
- persistência de estados, capítulo ativo e pendências;
- exportação em lote com pasta própria por capítulo;
- gerenciamento separado entre remover da fila e remover do projeto;
- interface multicápitulo responsiva e compactada.

### Importação Online

- backend Suwayomi integrado;
- catálogo e metadados Keiyoushi;
- organização por extensão, idioma e variante;
- capas de obras;
- obras fixadas;
- browse e busca;
- seleção de múltiplos capítulos;
- fila de download/importação;
- staging separado por capítulo;
- melhorias de estabilidade em lifecycle, Qt e callbacks assíncronos.

### Interface e identidade

- migração do pacote principal de `smart_stitch` para `lobistitch`;
- nova identidade LobiStitch;
- nova organização de workflow;
- melhorias de responsividade;
- revisão visual, comparação e produção reorganizadas.

### Performance

- benchmark real multicápitulo;
- instrumentação de CPU, RAM, cache e inferências;
- cache semântico preservado e reaproveitado;
- experimentos de downscale 75%/50% rejeitados por perda de regiões sem ganho suficiente;
- paralelismo adicional do CTD não adotado por não apresentar ganho confiável.

### Validação

- `compileall`: aprovado;
- suíte completa atual: **441 testes aprovados**.

O novo executável/ZIP da Beta 3 ainda está em preparação e não foi publicado.

## LobiStitch 0.7.0 Beta 2 — 2026-08-19
...