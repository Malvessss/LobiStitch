# Auditoria de licenças — LobiStitch 0.7.0 Beta 1

Data da auditoria: 2026-08-19. Esta é uma auditoria técnica de distribuição, não aconselhamento jurídico.

## Estratégia conservadora da primeira Beta

- O repositório Git contém código do LobiStitch, testes e documentação, sem runtime, modelos, cache ou conteúdo do usuário.
- O ZIP pode conter Python e dependências redistribuíveis com seus avisos.
- Os checkpoints CTD e de balões **não são incorporados** ao ZIP. `Configurar detectores.cmd` baixa os arquivos das origens, fixa revisão/URL e valida SHA-256.
- O código não cria um novo pipeline de visão nem altera os detectores.
- O código próprio é `AGPL-3.0-only`, autorizado pelo titular Lobizone Scan. A licença não concede automaticamente a opção de versões posteriores.

## Matriz

| Componente | Licença declarada | Uso no LobiStitch | Redistribuição no Beta | Obrigação principal | Risco/decisão |
|---|---|---|---|---|---|
| Código próprio LobiStitch | AGPL-3.0-only | aplicação | código-fonte público | publicar texto da licença e fonte correspondente | decidido pelo titular |
| comic-text-detector | GPL-3.0 | subprocesso local de texto | código pode ser incluído com fonte/licença; checkpoint separado | GPL, avisos e fonte | baixo para código; manter separado e documentado |
| checkpoint CTD | sem licença específica inequívoca no asset da Release | pesos ONNX | **não incluído**; download da origem | respeitar termos da origem | alto/ambíguo para redistribuição direta |
| Ultralytics 8.3.253 | AGPL-3.0 | runtime do segmentador | incluível somente com conformidade AGPL e fonte/avisos | disponibilizar fonte correspondente AGPL | determina a proposta AGPL do aplicativo distribuído |
| manga109-segmentation-bubble | card Apache-2.0 | pesos de segmentação | **não incluído**; download da revisão fixada | Apache-2.0/NOTICE quando aplicável | card claro, mas treinamento deriva de datasets; estratégia conservadora |
| PyTorch 2.5.1 / torchvision 0.20.1 | BSD-3-Clause | inferência CPU | incluído com avisos | preservar copyright/licença | baixo |
| OpenCV 4.10 | Apache-2.0 | visão e adapters | incluído com licença/NOTICE | licença e avisos | baixo |
| PySide6/Qt | LGPL-3.0/GPL-3.0/comercial | UI dinâmica | incluído como DLLs/wheels não modificados | licença, avisos e possibilidade de substituição/relink conforme LGPL | médio; não remover DLLs ou avisos |
| Pillow 10.4 | HPND | imagem/encode | incluído com licença | preservar licença | baixo |
| Python 3.11.9 | PSF License | runtime portátil | incluído com licença | preservar licença/avisos | baixo |
| NumPy/SciPy e dependências permissivas | BSD/MIT e variantes | runtime | incluído com textos do ambiente | preservar avisos | baixo; inventário gerado antes da Release |

## Evidências primárias

- CTD: https://github.com/dmMaze/comic-text-detector
- manga-image-translator: https://github.com/zyddnys/manga-image-translator/blob/main/LICENSE
- checkpoint CTD: https://github.com/zyddnys/manga-image-translator/releases/tag/beta-0.2.1
- Ultralytics: https://docs.ultralytics.com/
- modelo de balões: https://huggingface.co/huyvux3005/manga109-segmentation-bubble
- Qt for Python: https://doc.qt.io/qtforpython-6/
- PyTorch: https://github.com/pytorch/pytorch/blob/main/LICENSE
- OpenCV: https://github.com/opencv/opencv/blob/4.x/LICENSE
- Python: https://www.python.org/psf/about/legal-and-policies/

## Pendências que bloqueiam publicação

1. Inventário final do runtime efetivamente colocado no ZIP e cópia de todos os textos de licença presentes nos wheels/distribuições.
