# LobiStitch — Benchmark do MVP 0.3.2

Medição local em 2026-08-13, antes e depois das otimizações. Este arquivo preserva a linha de base solicitada; não é um benchmark genérico de hardware.

## Cenário

- Windows, CPU, Python principal 3.14 e runtimes externos já configurados.
- Página real oficial `AisazuNihaIrarenai-003.jpg` usada para criar 12 fontes distintas de 800 × 1.280 px, com pequenas variações determinísticas de posição/contraste.
- Capítulo virtual: 800 × 15.360 px; altura máxima 2.560 px; janela 15%; limite estrito.
- CTD oficial ONNX em 1.024; checkpoint de balões Manga109 YOLO11n-seg.
- RSS amostrado a cada 100 ms, somando processo principal e subprocessos diretos CTD/balões. É uma aproximação, não inclui descendentes indiretos que eventualmente fossem criados.
- A utilização percentual de CPU não foi coletada com precisão: **NÃO VERIFICADO**. Limites de threads e tempos foram medidos.

## Linha de base anterior às alterações

Perfil Equilibrado anterior, 4 threads, CTD 1.024, balões 1.600, cache desativado, fontes próximas aos cortes mais uma vizinha:

| Métrica | Linha de base |
|---|---:|
| Tempo total | 57,332 s |
| Layout/bordas | 0,087 s |
| Cortes provisórios | 6,221 s |
| Semântica total | 44,666 s |
| CTD | 36,922 s |
| Balões | 7,682 s |
| ProtectionMap | 0,000540 s |
| Cortes finais | 6,358 s |
| Fontes analisadas | 12/12 |
| Inferências CTD / balões | 12 / 12 |
| Acertos / faltas de cache | 0 / não separado no código anterior |
| RSS aproximado de pico | 2.168,1 MiB |
| Cortes | 2 `SAFE`, 3 `SAFE_SHIFTED`, 1 `HIGH_RISK` |

O gargalo dominante era o CTD. A análise visual também renderizava desde o início do segmento até o limite ideal, embora `choose_cut` só avaliasse a janela final permitida; as duas passagens consumiram 12,579 s.

## Resultado retido

Todos os perfis abaixo usaram cache vazio na passagem fria e um novo `SemanticAnalyzer` na passagem quente. Cada cache frio foi isolado por perfil.

| Perfil | Frio | Quente, nova sessão | Fontes | CTD | Balões | Escaladas | RSS frio | RSS quente |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Econômico | 59,073 s | 4,508 s | 11/12 | 11 | 11 | 0 | 2.011,5 MiB | 52,8 MiB |
| Equilibrado | 41,431 s | 4,356 s | 11/12 | 11 | 12 | 1 | 2.078,3 MiB | 51,9 MiB |
| Preciso | 45,063 s | 4,303 s | 12/12 | 12 | 12 | 0 | 2.170,3 MiB | 52,2 MiB |

Detalhes frios:

| Perfil | CTD | Balões | Cortes provisórios + finais | Regiões semânticas | Proteções rígidas |
|---|---:|---:|---:|---:|---:|
| Econômico | 49,497 s | 5,353 s | 3,934 s | 509 | 395 |
| Equilibrado | 30,600 s | 6,567 s | 3,964 s | 510 | 406 |
| Preciso | 32,920 s | 7,888 s | 3,972 s | 574 | 453 |

No Equilibrado, o total frio caiu 27,7% e o RSS aproximado 4,1% contra a linha de base. As passagens visuais caíram 68,5%, de 12,579 s para 3,964 s. A nova sessão quente teve 23 acertos de cache, zero inferências e não iniciou os modelos externos.

Os três perfis retidos produziram as mesmas posições globais `[2560, 4858, 7418, 9978, 12517, 14695]` e os mesmos estados: 2 seguros, 3 seguros deslocados e 1 risco alto. Isso comprova estabilidade neste cenário, mas taxa de falsos negativos em capítulos diversos e equivalência a uma referência humana permanecem **NÃO VERIFICADAS**.

## Resolução e paralelismo

- CTD: o ONNX rejeitou entradas 640/768 e um blob com batch 2. A resolução automática permanece 1.024 e o batch permanece 1.
- Balões, uma página: 960 encontrou 11 regiões/10 confiáveis em 0,268 s persistente; 1.280 encontrou 11/11 em 0,349 s; 1.600 encontrou 10/10 em 0,481 s. As dez regiões da referência 1.600 foram correspondidas por 960 e 1.280 com IoU de caixa ≥ 0,3 nesse caso.
- Threads, uma página persistente CTD: 1 thread 4,422 s; 2 threads 4,533 s; 4 threads 2,682 s. O Econômico usa 1 para reduzir pressão; Equilibrado limita a 4; Preciso respeita o limite solicitado.
- Batch de quatro imagens no segmentador a 1.280: sequencial 0,740–0,763 s e cerca de 490 MiB antes de o lote expandir buffers; batch 0,853–0,877 s e 919–933 MiB. Foi rejeitado por ser mais lento e quase duplicar o RSS observado.

## Experimento rejeitado

Foi prototipada análise semântica por bitmap virtual de janela, uma inferência por corte. Ela reduziu o frio para 28,183 s e o CTD para seis chamadas, mas alterou o resultado de 1 `HIGH_RISK` para 0. Sem referência manual que prove que a mudança era segura, isso foi tratado como possível falso negativo; o protótipo não ficou no pipeline.

## Cache

O schema `semantic-cache-v3-stage` separa texto e balões. A chave continua baseada no hash do conteúdo e no fingerprint da configuração que produz aquela camada. Alterar tamanho/modelo/confiança de balões invalida somente balões e reaproveita o CTD. Zoom, navegação, exportação e nome de arquivo não fazem inferência nem invalidam o conteúdo.

O perfil faz parte indiretamente da chave somente quando muda resolução/dispositivo/modelo. Mudar apenas limite de threads não invalida uma inferência semanticamente equivalente.

