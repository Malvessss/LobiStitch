# AGENTS.md — LobiStitch

## Missão

Desenvolver o LobiStitch como uma ferramenta desktop pequena, previsível e confiável para unir e dividir imagens verticalmente, escolhendo pontos de corte que evitem texto e balões quando possível.

A prioridade é reduzir trabalho manual sem transformar o projeto em uma suíte de OCR, edição de quadrinhos ou visão computacional.

## Identidade e compatibilidade

- O produto, pacote Python e novos caminhos locais usam `LobiStitch`, `lobistitch`, `LOBISTITCH_*` e `.lobistitch`.
- `SMART_STITCH_*`, `%LOCALAPPDATA%\SmartStitch`, QSettings antigos e `.smartstitch` existem somente como entradas legadas compatíveis.
- Não remova esses fallbacks sem uma migração de formato deliberada; código novo nunca deve voltar a gravar na identidade antiga.

## 1. Leitura obrigatória

Antes de alterar arquitetura ou implementar uma nova fase:

1. leia a especificação principal do LobiStitch;
2. identifique a fase atual;
3. verifique os testes existentes;
4. preserve funcionalidades já validadas.

Se `CURRENT_STATE.md` existir, leia-o também.

## 2. Regra central

A detecção visual existe principalmente para responder:

> É seguro cortar nesta faixa?

Não adicione OCR completo, tradução, inpaint, reconhecimento de personagens, classificação de painéis ou modelos pesados sem uma necessidade explícita do produto e evidência de que uma solução mais simples não é suficiente.

## 3. Desenvolvimento incremental

Implemente uma fase por vez.

Não antecipe recursos futuros porque uma biblioteca ou modelo torna isso possível.

Ordem geral:

1. importação e ordenação;
2. união/divisão determinística;
3. exportação e redimensionamento;
4. corte inteligente por heurística;
5. proteção de texto;
6. marca d'água;
7. robustez;
8. somente depois recursos inteligentes adicionais.

## 4. Preservação

Nunca sobrescreva imagens de origem.

Toda transformação deve produzir dados derivados ou arquivos novos.

Uma falha durante exportação não pode deixar um arquivo parcial apresentado como resultado válido.

Use escrita temporária + finalização segura quando apropriado.

## 5. Corte inteligente

Separe:

- cálculo do limite ideal;
- geração de candidatos;
- detecção de zonas protegidas;
- pontuação;
- escolha do candidato;
- diagnóstico;
- ajuste manual.

Não esconda esses passos dentro de uma função monolítica.

Resultados devem ser explicáveis por diagnóstico.

Nunca classifique como `SAFE` um corte que atravessa uma zona protegida válida.

Quando não houver solução confiável, retorne `NEEDS_REVIEW`.

## 6. Complexidade

Prefira nesta ordem:

1. algoritmo determinístico;
2. heurística visual simples;
3. detector leve;
4. modelo mais complexo somente mediante benchmark.

Não introduza infraestrutura de IA, servidor ou API externa sem necessidade explícita.

## 7. Arquitetura

Mantenha separadas as responsabilidades de:

- UI;
- leitura de imagens;
- união/divisão;
- análise de cortes;
- regiões protegidas;
- redimensionamento;
- marca d'água;
- exportação.

Isso não significa criar um módulo, classe ou interface para cada detalhe.

Evite abstrações prematuras.

## 8. Interface

A UI PySide6 não deve conter a lógica principal de processamento.

Widgets coletam intenção e exibem estado.

Operações de imagem devem viver fora da janela principal e ser testáveis sem abrir a interface.

Operações longas não podem bloquear a thread da UI.

Grupos opcionais extensos do workflow/Configurações devem reutilizar
`CollapsibleSection`: o conteúdo fechado precisa sair do layout visível e o
estado aberto/fechado pertence ao `QSettings`, nunca ao formato lógico do projeto.

A arquitetura principal da UI usa um workspace fixo com fontes à esquerda, preview/editor no centro e as páginas contextuais `Preparar`, `Revisar`, `Produção` e `Exportar` à direita. Não volte a empilhar essas etapas num scroll global. Uma troca de página deve reutilizar o mesmo estado do projeto e nunca disparar inferência ou invalidação por navegação.

## 9. Testes

Antes de considerar uma mudança concluída, execute testes relevantes.

Priorize imagens sintéticas para comportamento determinístico.

Teste pelo menos:

- ordenação natural;
- dimensões da união;
- divisão;
- zonas protegidas;
- fallback de corte;
- redimensionamento;
- transparência;
- formatos;
- marca d'água;
- preservação dos originais.

Para bugs, adicione um teste de regressão quando viável.

## 10. Benchmark

Não declare que o corte inteligente melhorou apenas porque uma página parece boa.

Compare em um conjunto representativo:

- corte sugerido;
- referência manual;
- cruzamento de texto/balão;
- necessidade de ajuste;
- distância do limite ideal;
- tempo de processamento.

A principal métrica é redução de ajustes manuais sem aumento de cortes ruins.

## 11. Refatorações

Não faça refatoração ampla para corrigir um problema local.

Não substitua bibliotecas funcionais apenas por preferência.

Uma refatoração estrutural deve ter pelo menos uma destas justificativas:

- bug recorrente;
- acoplamento bloqueando a próxima fase;
- dificuldade objetiva de teste;
- problema de desempenho medido;
- requisito novo impossível de atender com a estrutura atual.

## 12. Dependências

Antes de adicionar uma dependência:

1. confirme que a biblioteca padrão, Pillow ou a stack atual não resolvem adequadamente;
2. avalie tamanho e manutenção;
3. documente por que ela existe.

OpenCV é aceitável quando realmente necessário para análise visual.

Modelos de ML não são dependência padrão do MVP.

## 13. Definition of Done

Uma tarefa não está concluída apenas porque o código executa.

Ela está concluída quando:

- comportamento solicitado foi implementado;
- testes relevantes passam;
- erros previsíveis são tratados;
- originais permanecem intactos;
- UI continua responsiva quando aplicável;
- não houve regressão conhecida;
- documentação foi atualizada somente se a mudança afetou arquitetura, comportamento ou uso.

## 14. Quando houver dúvida

Prefira a solução:

- menor;
- testável;
- reversível;
- local;
- explicável;
- compatível com o escopo atual.

Se duas abordagens funcionarem, escolha a menos complexa até benchmark justificar a outra.

## 15. Build Windows

- A distribuição local deve partir exclusivamente da base oficial atual e usar `python tools/build_windows.py`.
- O bundle não incorpora checkpoints, cache, logs, recovery, projetos ou dados pessoais. Modelos mutáveis pertencem ao diretório local de dados do usuário, nunca à pasta do executável.
- Antes de remover dependências do runtime, execute smoke do worker e do executável; dependências transitivas de CTD/segmentação não podem ser removidas apenas por inspeção de tamanho.

