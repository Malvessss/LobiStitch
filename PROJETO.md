# LobiStitch — Especificação do Projeto para Codex

## 1. Visão do produto

O **LobiStitch** é uma ferramenta desktop simples para organizar, unir, dividir e exportar imagens verticais, com foco em mangás, manhwas, webtoons e materiais semelhantes.

Seu diferencial principal é permitir que o usuário defina uma altura máxima para os arquivos finais e, quando um corte precisar ocorrer dentro de uma imagem, procurar um ponto próximo que evite atravessar balões, textos e outras regiões importantes.

O produto também oferece conversão de formato, compressão, redimensionamento e marca d’água.

A prioridade é **reduzir trabalho manual sem transformar o programa em uma suíte complexa de edição ou visão computacional**.

Stack proposta:

- Python;
- PySide6;
- Pillow para operações de imagem sempre que suficiente;
- OpenCV ou outra dependência de visão apenas quando houver benefício claro para a análise de cortes.

## 2. Problema que o produto resolve

Ferramentas convencionais conseguem juntar imagens verticalmente, mas normalmente cortam exatamente na altura solicitada.

Isso cria um problema quando o limite atravessa:

- balões;
- caixas de texto;
- onomatopeias;
- legendas;
- elementos visuais importantes.

Hoje esse ajuste precisa ser feito manualmente.

O LobiStitch deve automatizar a maior parte desse processo:

1. organizar as imagens;
2. calcular onde cada arquivo final deverá terminar;
3. analisar uma faixa próxima desse limite;
4. evitar regiões protegidas;
5. escolher um ponto de corte seguro;
6. permitir ao usuário corrigir a sugestão;
7. exportar o resultado.

## 3. Resultado mínimo que comprova valor

Com um conjunto de imagens importadas, o usuário deve conseguir:

1. ordenar as imagens;
2. definir uma largura comum opcional;
3. definir a altura máxima desejada para os arquivos finais;
4. visualizar onde os cortes ocorrerão;
5. receber uma sugestão automática que evite texto e balões quando possível;
6. mover manualmente qualquer corte;
7. exportar os arquivos resultantes;
8. escolher PNG, JPG ou WEBP;
9. controlar qualidade/compressão;
10. preservar as imagens de origem sem modificá-las.

O LobiStitch só comprova seu valor se reduzir de forma mensurável a necessidade de procurar e ajustar manualmente cada ponto de corte.

## 4. Limites deliberados

O MVP não deverá incluir:

- OCR completo da página;
- tradução;
- inpaint;
- reconstrução de balões;
- edição de quadrinhos;
- reconhecimento de personagens;
- classificação semântica de painéis;
- processamento em nuvem;
- conta de usuário;
- sincronização;
- edição avançada de imagens;
- modelos pesados de IA sem necessidade demonstrada.

A detecção existe para responder a uma pergunta simples:

> **É seguro cortar nesta faixa?**

Ela não deve virar um segundo produto dentro do LobiStitch.

## 5. Fluxo principal

```text
Importar imagens
        ↓
Ordenar / reorganizar
        ↓
Normalizar dimensões quando solicitado
        ↓
Construir sequência vertical lógica
        ↓
Calcular limites ideais pela altura máxima
        ↓
Analisar faixa próxima de cada limite
        ↓
Detectar zonas protegidas
        ↓
Escolher melhor ponto de corte disponível
        ↓
Mostrar cortes sugeridos
        ↓
Permitir ajuste manual
        ↓
Aplicar operações opcionais
        ↓
Marca d'água
        ↓
Exportar
```

As imagens originais nunca devem ser sobrescritas.

## 6. Funcionalidades

### 6.1. Importação e organização

- importar múltiplas imagens;
- aceitar PNG, JPG, JPEG e WEBP;
- ordenar automaticamente por nome usando ordenação natural;
- permitir arrastar para reorganizar;
- mostrar nome, dimensões e formato;
- remover itens da lista;
- limpar a lista;
- detectar arquivos inválidos sem derrubar toda a importação.

A ordem exibida na interface deve ser a mesma usada na exportação.

### 6.2. União e divisão vertical

O usuário poderá:

- unir todas as imagens verticalmente;
- definir altura máxima dos arquivos finais;
- permitir que a divisão ocorra dentro de uma imagem;
- visualizar os limites;
- ajustar manualmente cada corte;
- desabilitar temporariamente um corte sugerido quando aplicável.

A largura final deverá ser consistente.

Quando imagens tiverem larguras diferentes, o programa deverá seguir a configuração de redimensionamento escolhida pelo usuário.

## 7. Corte inteligente

### 7.1. Princípio

O corte inteligente não precisa compreender semanticamente toda a página.

Ele deverá encontrar **linhas ou pequenas faixas horizontais com baixo risco visual** próximas ao limite ideal.

O ponto de corte ideal é:

```text
altura acumulada ≈ altura máxima solicitada
```

O ponto realmente escolhido poderá deslocar-se para cima ou para baixo dentro de uma faixa configurável.

### 7.2. Janela de procura

Para cada limite ideal, analisar uma janela:

```text
limite ideal - tolerância superior
até
limite ideal + tolerância inferior
```

Exemplo inicial configurável:

- procurar até 15% da altura-alvo para cima;
- procurar até 15% para baixo;
- nunca criar um segmento acima da altura máxima se o usuário tiver ativado modo de limite rígido.

O valor final deverá ser definido por benchmark, não tratado como constante arquitetural.

### 7.3. Zonas protegidas

A análise poderá produzir regiões protegidas para:

- texto;
- balões;
- caixas de texto;
- onomatopeias detectáveis;
- regiões explicitamente marcadas pelo usuário.

No MVP, **texto e balões têm prioridade**.

Uma zona protegida deve conter pelo menos:

```text
x1
y1
x2
y2
tipo
confiança opcional
origem da detecção
```

Um corte não deve atravessar uma zona protegida considerada válida.

### 7.4. Estratégia progressiva

Começar simples.

#### Nível 1 — complexidade visual da linha

Calcular sinais como:

- quantidade de bordas;
- contraste;
- variação de luminância;
- densidade de detalhes;
- presença de pixels não uniformes.

Linhas visualmente simples recebem pontuação melhor.

#### Nível 2 — proteção de texto

Adicionar um detector leve de regiões de texto.

O detector não precisa fazer OCR.

Seu objetivo é indicar:

> “Existe texto aqui?”

#### Nível 3 — balões

Somente se os testes mostrarem ganho real, adicionar detecção específica de balões ou usar regiões já inferidas de texto como aproximação.

Não introduzir um modelo pesado apenas porque ele existe.

### 7.5. Pontuação do candidato

Cada linha candidata poderá receber uma pontuação baseada em:

#### Restrições rígidas

- não atravessar zona protegida;
- respeitar limite mínimo do segmento;
- respeitar limite máximo quando configurado como rígido;
- não criar segmento vazio ou extremamente pequeno.

#### Preferências

- menor distância do limite ideal;
- menor densidade de bordas;
- menor contraste local;
- menor quantidade de informação visual;
- maior distância de uma zona protegida;
- evitar cortar imediatamente acima ou abaixo de texto quando houver alternativa semelhante.

O peso exato deverá ser calibrado por testes.

### 7.6. Fallback

O algoritmo deve sempre retornar um resultado compreensível.

Ordem sugerida:

1. melhor linha segura dentro da janela preferida;
2. ampliar moderadamente a janela se autorizado;
3. usar uma linha de baixo risco que não atravesse zona protegida;
4. marcar `NEEDS_REVIEW` quando não houver corte satisfatório;
5. deixar o usuário selecionar manualmente.

Nunca atravessar deliberadamente texto só para fingir que a análise teve sucesso.

### 7.7. Estados de diagnóstico

Cada corte sugerido deverá ter um estado:

- `SAFE` — corte considerado seguro;
- `SAFE_SHIFTED` — seguro, mas deslocado do limite ideal;
- `NEEDS_REVIEW_NO_SAFE_LINE` — nenhuma linha segura encontrada;
- `NEEDS_REVIEW_LOW_CONFIDENCE` — análise insuficientemente confiável;
- `MANUAL` — definido manualmente pelo usuário;
- `ERROR` — falha isolada na análise.

A interface deve distinguir claramente sugestão automática de ajuste manual.

## 8. Redimensionamento

O usuário poderá:

- manter dimensões originais quando compatíveis;
- definir largura final;
- manter proporção;
- normalizar todas as imagens para uma largura comum;
- escolher algoritmo de redimensionamento;
- impedir ampliação automática de imagens menores;
- autorizar ampliação explicitamente.

Algoritmos poderão incluir, conforme suporte da biblioteca:

- nearest;
- bilinear;
- bicubic;
- Lanczos.

O padrão deve priorizar qualidade de linhas e texto.

## 9. Conversão, qualidade e compressão

### 9.1. JPG

- qualidade de 1 a 100;
- presets baixa, média, alta e máxima;
- avisar que compressão é com perda;
- não preservar transparência.

### 9.2. WEBP

- qualidade configurável;
- suportar modo com perda;
- considerar opção lossless quando a biblioteca permitir e fizer sentido;
- preservar transparência quando compatível.

### 9.3. PNG

- nível de compressão;
- preservação de transparência;
- compressão sem perda;
- otimização opcional.

A interface deve deixar claro que:

- **qualidade** e **compressão** não significam a mesma coisa;
- reduzir demais JPG/WEBP pode degradar texto e linhas finas;
- PNG normalmente preserva os pixels, embora o tamanho varie conforme compressão/otimização.

## 10. Estimativa de tamanho

A estimativa de tamanho final é aproximada.

Para aumentar a utilidade:

1. usar amostragem ou codificação de prévia quando viável;
2. indicar explicitamente que é estimativa;
3. não bloquear exportação porque a estimativa divergiu;
4. mostrar tamanho real depois da exportação.

Não criar infraestrutura complexa apenas para prever bytes com precisão.

## 11. Marca d'água básica

Aceitar:

- texto;
- imagem.

Controles:

- posição;
- tamanho;
- margem;
- opacidade;
- rotação;
- repetição;
- todas as saídas ou seleção;
- posição personalizada.

Posições rápidas:

- superior esquerda;
- superior direita;
- inferior esquerda;
- inferior direita;
- centro.

A pré-visualização deverá mostrar a marca antes da exportação.

## 12. Marca d'água inteligente — pós-MVP

A função inteligente poderá analisar regiões candidatas e preferir áreas com:

- baixa densidade visual;
- fundo uniforme;
- espaços vazios;
- margens;
- menor importância aparente.

Deverá evitar, quando detectável:

- texto;
- balões;
- rostos;
- elementos importantes;
- regiões muito detalhadas.

Esta função deverá reutilizar sinais ou zonas protegidas já produzidos pelo sistema de corte quando possível.

Não criar um segundo pipeline de visão se o pipeline existente puder fornecer as informações necessárias.

O usuário sempre poderá reposicionar manualmente.

## 13. Interface

Estrutura principal consolidada no MVP 0.8A Final:

```text
┌──────────────────────────────────────────────────────────────┐
│ Toolbar: Projeto | Importar · Analisar · Revisar · Exportar │
├──────────────┬───────────────────────────┬───────────────────┤
│ Fontes       │ Preview / Editor          │ Workflow          │
│ compactas    │ Original · Saída ·        │ Preparar ·        │
│ e ordenáveis │ Comparação                │ Revisar ·          │
│              │                           │ Produção · Exportar│
└──────────────┴───────────────────────────┴───────────────────┘
```

O painel direito é contextual: somente uma das quatro etapas aparece por vez. Não existe scroll global atravessando o fluxo; listas e formulários longos possuem rolagem local. **Revisar** reúne lista, contexto, edição rápida e diagnóstico recolhível. Configurações globais/técnicas permanecem numa aba separada e não duplicam o estado do trabalho atual.

Prioridades da UI:

- poucos controles visíveis de uma vez;
- preview responsivo;
- cortes fáceis de identificar;
- arrastar um corte manualmente;
- indicação de diagnóstico;
- não bloquear a interface durante análise ou exportação longa.
- manter o preview central e acessível durante todo o fluxo;
- preservar a etapa e a saída selecionada ao navegar entre páginas;
- trocar de etapa nunca executa detector nem invalida a análise.

## 14. Arquitetura técnica

O projeto deve permanecer pequeno.

Estrutura lógica inicial:

```text
LobiStitch/
├── main.py
├── lobistitch/
│   ├── app.py
│   ├── models.py
│   ├── image_io.py
│   ├── stitcher.py
│   ├── cut_analysis.py
│   ├── protected_regions.py
│   ├── resize.py
│   ├── watermark.py
│   ├── export.py
│   └── ui/
│       ├── main_window.py
│       └── preview.py
├── tests/
│   ├── test_ordering.py
│   ├── test_stitcher.py
│   ├── test_cut_analysis.py
│   ├── test_resize.py
│   └── test_export.py
├── requirements.txt
└── AGENTS.md
```

Essa árvore é uma direção lógica, não uma obrigação.

A identidade interna corrente usa o pacote `lobistitch`, variáveis `LOBISTITCH_*`, dados em `%LOCALAPPDATA%\LobiStitch` e projetos novos `.lobistitch`. Projetos `.smartstitch` e variáveis `SMART_STITCH_*` permanecem aceitos apenas para compatibilidade com trabalhos anteriores ao MVP 0.8A; `format_version` continua 1.

O Codex não deverá criar dezenas de arquivos ou camadas sem necessidade.

## 15. Modelo de dados mínimo

### ImageItem

- caminho;
- nome;
- largura;
- altura;
- formato;
- posição na ordem;
- estado de carregamento.

### CutCandidate

- posição Y ideal;
- posição Y sugerida;
- pontuação;
- diagnóstico;
- origem;
- regiões protegidas próximas.

### ProtectedRegion

- retângulo;
- tipo;
- confiança;
- origem.

### ExportSettings

- formato;
- qualidade;
- compressão;
- largura;
- permitir upscale;
- altura máxima;
- modo de limite;
- marca d'água.

## 16. Ordem de desenvolvimento

### Fase 0 — Base e testes

- criar projeto;
- carregar imagens;
- ordenação natural;
- reorganização;
- modelos básicos;
- testes com imagens sintéticas.

**Critério de aceite:** importar um conjunto, alterar a ordem e manter a sequência correta internamente.

### Fase 1 — União e exportação simples

- unir verticalmente;
- dividir exatamente na altura configurada;
- exportar;
- preservar originais.

**Critério de aceite:** a concatenação e a divisão produzem pixels e ordem corretos em casos conhecidos.

### Fase 2 — Conversão e redimensionamento

- PNG/JPG/WEBP;
- qualidade;
- compressão;
- largura comum;
- controle de upscale.

**Critério de aceite:** todas as combinações suportadas exportam sem modificar os arquivos de origem e com dimensões previsíveis.

### Fase 3 — Corte inteligente v1

- janela de procura;
- análise de complexidade visual;
- geração de candidatos;
- escolha do melhor candidato;
- diagnósticos;
- ajuste manual.

**Critério de aceite:** em imagens de teste com regiões simples, o corte desloca-se corretamente para a alternativa de menor risco.

### Fase 4 — Proteção de texto

- detector leve de regiões de texto;
- `ProtectedRegion`;
- impedir cruzamento;
- benchmark em páginas reais.

**Critério de aceite:** cortes classificados como seguros não atravessam regiões de texto detectadas na amostra de teste.

### Fase 5 — Marca d'água básica

- texto;
- imagem;
- posição;
- opacidade;
- escala;
- rotação;
- preview.

**Critério de aceite:** preview e exportação final têm posicionamento equivalente.

### Fase 6 — Robustez e empacotamento

- processamento em segundo plano;
- cancelamento;
- mensagens de erro;
- lote grande;
- instalador ou executável empacotado.

**Critério de aceite:** falha em uma imagem não destrói todo o trabalho e nenhuma exportação parcial é apresentada como concluída.

### Futuro — Marca d'água inteligente

Somente depois do corte inteligente estar validado.

## 17. Testes obrigatórios

### 17.1. Ordenação

Testar nomes como:

```text
1.jpg
2.jpg
10.jpg
11.jpg
```

A ordem natural deve ser:

```text
1
2
10
11
```

e não:

```text
1
10
11
2
```

### 17.2. União

- larguras iguais;
- larguras diferentes;
- imagens muito altas;
- uma única imagem;
- várias imagens;
- transparência;
- formatos mistos.

### 17.3. Corte

Criar imagens sintéticas com:

- faixa vazia;
- texto exatamente no limite;
- texto acima;
- texto abaixo;
- duas regiões protegidas próximas;
- nenhuma linha segura;
- linha segura distante do ideal.

Verificar:

- posição escolhida;
- diagnóstico;
- respeito às zonas protegidas;
- comportamento do fallback.

### 17.4. Redimensionamento

- preservar proporção;
- não ampliar sem autorização;
- largura comum;
- transparência;
- dimensões finais exatas.

### 17.5. Exportação

- PNG;
- JPG;
- WEBP;
- transparência;
- qualidade;
- compressão;
- nomes de saída;
- conflitos de arquivo;
- cancelamento.

A exportação nunca deve sobrescrever os arquivos originais.

### 17.6. Marca d'água

- texto;
- imagem;
- opacidade;
- rotação;
- escala;
- cada posição rápida;
- posição manual;
- equivalência preview/exportação.

## 18. Benchmark do corte inteligente

Criar um pequeno conjunto de páginas representativas.

Para cada limite:

- posição ideal;
- posição escolhida manualmente por referência;
- posição sugerida;
- distância entre sugestão e referência;
- atravessou texto?;
- atravessou balão?;
- precisou de ajuste manual?;
- diagnóstico emitido.

Métricas úteis:

- porcentagem de cortes aceitos sem ajuste;
- porcentagem de cortes que evitaram regiões protegidas;
- deslocamento médio da altura ideal;
- falsos `SAFE`;
- tempo de análise.

A métrica mais importante é:

> **quantos cortes o usuário deixa de ajustar manualmente sem aumentar erros visuais.**

## 19. Critérios de aceite do MVP

O MVP estará pronto quando:

1. importar e ordenar imagens corretamente;
2. permitir reorganização manual;
3. unir imagens verticalmente;
4. respeitar largura e altura configuradas;
5. exportar PNG, JPG e WEBP;
6. controlar qualidade/compressão;
7. redimensionar sem upscale não autorizado;
8. sugerir cortes próximos ao limite;
9. não atravessar regiões protegidas nos casos classificados como `SAFE`;
10. mostrar cortes e permitir ajuste manual;
11. marcar honestamente casos sem solução confiável;
12. preservar os originais;
13. não travar a interface em operações longas;
14. reduzir de forma mensurável ajustes manuais em um conjunto real de teste.

## 20. Riscos conhecidos

| Risco | Mitigação |
| --- | --- |
| Detector de texto falhar | diagnóstico + ajuste manual |
| Corte seguro ficar longe demais | limite de deslocamento configurável |
| Nenhuma região segura existir | `NEEDS_REVIEW`, nunca fingir sucesso |
| Modelo pesado deixar análise lenta | começar com heurísticas leves |
| Imagens enormes consumirem memória | processamento por segmentos/stream quando necessário |
| Preview divergir da exportação | compartilhar o mesmo pipeline de transformação |
| Compressão degradar texto | presets conservadores e aviso |
| Upscale degradar imagem | desabilitado por padrão |
| Marca d'água inteligente virar outro projeto | somente após MVP e reutilizando sinais existentes |

## 21. Estado do projeto e governança

Enquanto o LobiStitch ainda estiver na fase de planejamento, este documento define o comportamento desejado.

Quando o desenvolvimento começar:

- o código será a fonte do comportamento atualmente implementado;
- este documento continuará sendo a fonte do produto desejado;
- `AGENTS.md` definirá como o Codex deve trabalhar;
- criar `CURRENT_STATE.md` somente quando o volume de implementação justificar manter um registro separado do estado real.

Não criar documentação extra sem necessidade operacional.

## 22. Primeira tarefa para o Codex

1. Ler este documento e `AGENTS.md`.
2. Criar a estrutura mínima do projeto.
3. Implementar somente importação, ordenação natural, reorganização e modelo de dados.
4. Criar testes para ordenação e carregamento.
5. Implementar união vertical e divisão exata pela altura configurada.
6. Validar exportação sem tocar nos arquivos originais.
7. Somente depois iniciar o algoritmo de corte inteligente.

O primeiro objetivo técnico não é detectar balões.

É provar que o pipeline:

```text
importar → ordenar → unir → dividir → visualizar → exportar
```

é correto, previsível e testável.

