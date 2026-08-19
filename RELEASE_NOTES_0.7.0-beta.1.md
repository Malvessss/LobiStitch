# LobiStitch 0.7.0 Beta 1

## O que é

Ferramenta desktop da Lobizone Scan para unir e dividir imagens verticais, escolhendo cortes que evitem texto e balões quando possível e permitindo correção visual.

## Principais recursos

- corte inteligente e ProtectionMap;
- proteção por CTD e segmentação de balões;
- editor visual, comparação e revisão;
- capítulos grandes com pipeline incremental;
- projetos persistentes e recuperação;
- resize e exportação PNG/JPG/WEBP;
- watermark fixa, manual e inteligente.

## Como executar

Baixe o ZIP Windows x64, extraia por completo e execute `LobiStitch.cmd`. Na primeira execução, os modelos semânticos podem ser baixados das fontes oficiais e validados automaticamente.

## Beta

Esta é uma pré-versão. Revise resultados antes de exportar e preserve seus arquivos originais. O LobiStitch nunca deve modificá-los.

## Queremos testar principalmente

Cortes marcados como seguros, balões perto dos cortes, capítulos grandes, desempenho em PCs variados, reabertura de projetos, watermark e fidelidade da exportação.

## Problemas conhecidos

- runtime portátil grande;
- primeira análise sem cache pode ser lenta;
- proteção semântica continua probabilística e pode exigir revisão;
- checkpoints são baixados no primeiro uso e requerem internet nessa etapa;
- validação em Windows limpo ainda deve ser feita por testers.

## Reportar bugs

Use os formulários em https://github.com/Malvessss/LobiStitch/issues/new/choose e não anexe conteúdo que você não possa compartilhar publicamente.

