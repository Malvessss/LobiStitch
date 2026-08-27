# Detectores semânticos opcionais — MVP 0.2.2

O LobiStitch executa o `comic-text-detector` (CTD) e o segmentador de balões em um Python 3.11 externo. O ambiente principal PySide6 permanece leve. Os dois adapters usam processos persistentes JSON-lines, carregam cada modelo uma vez por sessão, analisam uma imagem de origem por vez e respeitam o cancelamento do worker.

No MVP 0.3.2, essas opções também ficam na aba `Configurações`. O perfil `Equilibrado` analisa fontes que intersectam janelas possíveis de corte, com antecipação configurável; `Econômico` usa uma thread e remove a antecipação; `Preciso` analisa todas. Navegação e zoom não executam inferência. Uma edição manual que alcance fonte ainda não analisada dispara somente essa fonte ao aplicar o corte.

Em resolução automática, o CTD permanece em 1.024 porque o checkpoint ONNX oficial rejeita outras dimensões e batch maior que 1. Balões usam 960/1.280/1.600 nos perfis Econômico/Equilibrado/Preciso. Econômico e Equilibrado podem repetir somente o segmentador a 1.600 quando uma máscara de baixa confiança fica próxima ao corte; o modelo permanece carregado no mesmo processo.

Se um detector dedicado não estiver configurado ou falhar, o aplicativo continua com as proteções visuais existentes. Para balões, regiões de texto não cobertas pelo segmentador ainda passam pelo adapter geométrico/contorno anterior. Se o CTD falhar, o segmentador de balões ainda roda sem sementes e conserva apenas máscaras com confiança própria alta; o status geral continua `unavailable` para deixar explícita a falta da camada de texto.

## Soluções investigadas para balões

- [`huyvux3005/manga109-segmentation-bubble`](https://huggingface.co/huyvux3005/manga109-segmentation-bubble): YOLO11n de segmentação de instâncias treinado para uma classe de balão. Foi escolhido por produzir máscaras completas, usar uma variante pequena e publicar um checkpoint pronto. A revisão utilizada foi fixada no manifesto local.
- [`mayocream/speech-bubble-segmentation`](https://huggingface.co/mayocream/speech-bubble-segmentation): YOLOv8m-seg dedicado, também produz máscaras, mas é substancialmente maior (27,3 milhões de parâmetros) e o próprio card recomenda validar o estilo-alvo. Continua como alternativa de benchmark, não como dependência simultânea.
- [`ogkalu/comic-speech-bubble-detector-yolov8m`](https://huggingface.co/ogkalu/comic-speech-bubble-detector-yolov8m): cobre vários estilos de quadrinhos, porém retorna caixas. A caixa não resolve a regressão principal de representar toda a geometria irregular do balão com precisão visual.
- A extensão de segmentação do [Manga109](https://openaccess.thecvf.com/content/CVPR2025/papers/Xie_Advancing_Manga_Analysis_Comprehensive_Segmentation_Annotations_for_the_Manga109_Dataset_CVPR_2025_paper.pdf) fornece dados/anotações úteis, mas não substitui um runtime pronto.
- Segmentadores genéricos como SAM não foram incorporados: exigiriam mais memória, latência e lógica de prompts para uma pergunta que o modelo dedicado já responde diretamente.

Não houve treinamento nem ajuste de pesos. A heurística de escolha de corte não foi recalibrada.

## Como a confiança é usada

O bridge converte cada máscara do modelo para a resolução original, aplica uma margem elíptica de segurança de 0,6% da menor dimensão da imagem (limitada a 4–16 px), extrai contornos e registra área, preenchimento e contato com borda.

Uma máscara entra como proteção forte quando:

- possui geometria mínima válida; e
- contém o centro de uma região de texto CTD com confiança do modelo a partir do piso configurado; ou
- possui confiança própria de pelo menos 0,60 mesmo sem texto detectado.

As demais máscaras ficam como evidência suave. Esse critério reduz a chance de transformar um falso positivo isolado em bloqueio rígido. Para cortes horizontais, o `ProtectionMap` usa a extensão vertical conservadora da máscara; o preview desenha os polígonos reais. Máscaras fortes aparecem preenchidas e com linha contínua; máscaras suaves, com preenchimento mais leve e linha tracejada.

## Configuração

Variáveis do CTD:

```powershell
$env:LOBISTITCH_CTD_PYTHON = 'C:\caminho\python.exe'
$env:LOBISTITCH_CTD_REPO = 'C:\caminho\comic-text-detector'
$env:LOBISTITCH_CTD_MODEL = 'C:\caminho\comictextdetector.pt.onnx'
$env:LOBISTITCH_CTD_DEVICE = 'cpu'
$env:LOBISTITCH_CTD_INPUT_SIZE = '1024'
```

Variáveis do segmentador de balões:

```powershell
$env:LOBISTITCH_BALLOON_PYTHON = 'C:\caminho\python.exe'
$env:LOBISTITCH_BALLOON_MODEL = 'C:\caminho\best.pt'
$env:LOBISTITCH_BALLOON_DEVICE = 'cpu'
$env:LOBISTITCH_BALLOON_INPUT_SIZE = '1600'
$env:LOBISTITCH_BALLOON_CONFIDENCE = '0.25'
$env:LOBISTITCH_BALLOON_ADAPTIVE = '1'
$env:LOBISTITCH_BALLOON_FALLBACK_INPUT_SIZE = '1600'
```

Quando `LOBISTITCH_BALLOON_PYTHON` não é definido, o adapter reutiliza `LOBISTITCH_CTD_PYTHON`. A configuração é parte do fingerprint do cache.

`LOBISTITCH_MAX_THREADS` limita threads internas de OpenCV/PyTorch, e `LOBISTITCH_BALLOON_SAFETY_MARGIN` permite substituir a margem automática. A UI persiste esses valores indiretamente pelas configurações de recursos e margem.

Durante a transição, as variáveis antigas `SMART_STITCH_*` ainda são lidas como fallback. `LOBISTITCH_*` sempre tem precedência e o aplicativo grava/configura somente a identidade nova.

### Runtime local deste Windows

```text
Python externo:      C:\Projetos\LobiStitch\.runtime\python311\python.exe
CTD:                 C:\Projetos\LobiStitch\.runtime\comic-text-detector
Checkpoint CTD:      C:\Projetos\LobiStitch\.runtime\models\comictextdetector.pt.onnx
Checkpoint balões:   C:\Projetos\LobiStitch\.runtime\models\best.pt
Dispositivo:         cpu
Entrada CTD:         1024
Entrada balões:      1600
```

Execute `LobiStitch.cmd` para aplicar todos esses caminhos apenas ao processo do aplicativo. O launcher não altera o ambiente global do Windows. As dependências pesadas não foram adicionadas ao `requirements.txt` principal.

O manifesto com versões, revisões e hashes está em `.runtime/CTD_RUNTIME.txt`; o ambiente completo está em `.runtime/pip-freeze.txt`. O NumPy permanece fixado em 1.26.4: a versão 2.4.6 instalada inicialmente pelo resolvedor removeu `numpy.bool8` e impediu o CTD de carregar. Após o pin, `pip check`, CTD e segmentador passaram juntos.

## Validação local

Na imagem oficial `AisazuNihaIrarenai-003.jpg` (1654 × 1170 px), uma análise real combinada em CPU retornou:

- status semântico `available`;
- 24 regiões de texto CTD;
- 10 máscaras de balão dedicadas, todas classificadas como proteção forte nesse caso;
- 14 regiões de fallback orientadas por texto para textos não cobertos pelas máscaras;
- 34 regiões semânticas rígidas no `ProtectionMap` (24 textos + 10 máscaras);
- 10,101 s na primeira execução combinada, incluindo inicialização dos dois processos/modelos;
- 0,074 s na repetição atendida pelo cache local.

Em uma medição separada do processo persistente de balões, três inferências consecutivas produziram 10 máscaras cada em 5,075 s totais (média de 1,692 s por requisição incluindo a carga inicial).

O preview offscreen criou 24 itens de texto, 24 itens da camada de balões (máscaras dedicadas mais fallbacks) e 34 itens do `ProtectionMap`. A evidência está em `.runtime/validation/balloon-mask-overlay.png`.

O CTD também foi reexecutado isoladamente depois da instalação do Ultralytics e retornou novamente 24 regiões. `python -m pytest -q` passou com 48 testes, incluindo máscara atravessada fora da área de texto, balão parcial na borda, operação do segmentador sem CTD, confiança forte/suave, diagnóstico de confiança/margem/fallback, transformação de coordenadas, cache, streaming e cancelamento durante espera do processo externo.

## Cache, streaming e fallback

O cache fica em `%LOCALAPPDATA%\LobiStitch\semantic-cache`. Desde o MVP 0.3.2, o schema `semantic-cache-v3-stage` separa texto e balões. Cada chave inclui hash do conteúdo e o fingerprint da camada, modelo, dispositivo, entrada, confiança e margem relevantes. Alterar somente balões reaproveita o CTD; nome de arquivo, zoom, navegação e exportação não invalidam nem executam inferência.

O capítulo completo não é montado para detecção: cada origem é aberta, analisada e liberada. Máscaras e polígonos são convertidos para coordenadas virtuais do capítulo. Preview e exportação continuam por saída. Se o segmentador dedicado estiver indisponível, o diagnóstico do fallback registra `primary_status=unavailable` e o motivo; se apenas não cobrir um texto, registra `available_uncovered_text`.

## Licenças e limites

O modelo selecionado declara Apache-2.0 no card. O runtime [`ultralytics`](https://github.com/ultralytics/ultralytics) é distribuído sob AGPL-3.0 e oferece licença empresarial separada. O CTD é GPL-3.0. O isolamento de processos reduz acoplamento técnico, mas não é uma conclusão jurídica sobre distribuição; empacotamento comercial/conjunto exige revisão própria.

O checkpoint escolhido foi treinado principalmente em mangá. Generalização para webtoons coloridos, caixas narrativas, balões muito estilizados e páginas com baixa resolução ainda precisa de benchmark autorizado. Contato com a borda é diagnosticado e combinado com a camada existente de bordas/emendas, mas nenhuma segmentação consegue reconstruir conteúdo que já não existe na imagem de origem.


