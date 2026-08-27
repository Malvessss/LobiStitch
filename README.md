# LobiStitch

Ferramenta desktop para organização, junção, divisão e processamento de capítulos de mangás, manhwas e webtoons.

> **Estado atual do source: LobiStitch 0.9 Beta 3 / MVP 0.11.**  
> A Beta 3 está em preparação para distribuição pública de teste. O binário anterior permanece em Releases até a publicação do novo build.

O LobiStitch monta capítulos virtualmente, procura pontos de corte mais seguros, protege regiões de texto e balões, oferece revisão visual e exporta PNG, JPG ou WEBP sem modificar as imagens de origem.

## Principais recursos da Beta 3

- projetos com múltiplos capítulos;
- importação local por imagens, pasta de capítulo ou pasta-raiz com vários capítulos;
- Importação Online por meio do backend Suwayomi;
- capítulos Local e Online usando o mesmo modelo interno;
- fila sequencial de análise;
- revisão de capítulos concluídos enquanto a fila continua;
- cancelamento e remoção da fila sem perder o capítulo;
- persistência de capítulos, estados e pendências;
- exportação em lote com pasta própria por capítulo;
- corte inteligente com proteção de texto e balões;
- CTD e segmentação de balões;
- editor visual, comparação e cortes manuais;
- resize, conversão, compressão e watermark;
- cache semântico e instrumentação de performance.

## Fluxo principal

```text
Importar → Analisar → Revisar → Produção → Exportar