# Changelog

## LobiStitch 0.7.0 Beta 2 — 2026-08-19

Correção do Beta portátil: as configurações agora ficam em `data/settings.ini`
dentro do pacote e não herdam o `QSettings` ou `%LOCALAPPDATA%\SmartStitch`
da máquina de desenvolvimento. A marca d’água de imagem começa desativada e
vazia; quando uma imagem salva não existe mais, o aplicativo oferece localizar,
desativar ou cancelar antes de preview/exportação.

## LobiStitch 0.7.0 Beta 1 — 2026-08-19

Primeira Beta pública do produto anteriormente chamado Smart Stitch.

### Principais recursos

- montagem virtual e incremental para capítulos grandes;
- corte inteligente com diagnóstico e proteção de texto/balões;
- CTD e segmentação de balões isolados do ambiente principal;
- editor visual, comparação, revisão e cortes manuais globais;
- projetos persistentes, autosave e recuperação;
- exportação incremental e atômica em PNG, JPG e WEBP;
- resize, presets e estimativa de tamanho;
- watermark textual, de imagem e posicionamento inteligente;
- cache, cancelamento seguro e logs locais.

### Beta

- versão destinada a validação real com um grupo inicial pequeno;
- resultados automáticos devem ser revisados;
- runtime portátil ainda é grande e não foi otimizado para instalação final;
- checkpoints semânticos são configurados no primeiro uso em vez de redistribuídos no ZIP.
