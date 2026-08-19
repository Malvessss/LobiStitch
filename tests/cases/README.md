# Casos reais de calibração

Esta pasta é a base mínima para preservar regressões encontradas em capítulos reais sem transformar o MVP 0.2 em um sistema de benchmark.

Registre cada caso em `manifest.json`. Imagens só devem ser adicionadas quando puderem ser mantidas no repositório legalmente; caso contrário, use um identificador e mantenha o arquivo local fora do controle de versão. Um caso deve informar:

- `id`: identificador estável;
- `category`: `text_cut`, `balloon_cut`, `truncated_edge`, `visual_false_positive`, `problematic_join`, `manual_correction` ou `needs_review`;
- `images`: nomes relativos e ordenados das fontes;
- `expected`: resultado observável (por exemplo, faixa proibida ou revisão necessária);
- `notes`: contexto sem transcrever conteúdo protegido.
- `automated_test`: teste sintético que preserva a geometria quando a imagem real não pode ser versionada.

Ao converter um caso real em teste automatizado, prefira uma reprodução sintética pequena que preserve a geometria responsável pela regressão.
