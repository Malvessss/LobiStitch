# Contribuindo com o LobiStitch

Obrigado por ajudar a validar o Beta.

1. Abra uma Issue antes de mudanças amplas.
2. Não inclua capítulos, raws, credenciais, caches, modelos ou logs privados.
3. Preserve compatibilidade com projetos `.smartstitch` e `%LOCALAPPDATA%\SmartStitch`.
4. Não modifique originais nem remova escrita atômica/cancelamento.
5. Execute `python -m compileall -q smart_stitch` e `python -m pytest -q`.
6. Para regressões visuais, prefira fixtures sintéticas e determinísticas.

Pull requests devem explicar o problema, a alteração mínima, os testes e qualquer item ainda não verificado visualmente.

