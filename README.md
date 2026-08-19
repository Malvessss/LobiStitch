# LobiStitch

Ferramenta desktop da **Lobizone Scan** para organização, junção e divisão inteligente de imagens de mangás, manhwas e webtoons.

> **BETA — 0.7.0 Beta 1.** Resultados automáticos ainda devem ser revisados. Um corte marcado como seguro que atravesse texto ou balão é um bug crítico e deve ser reportado.

O LobiStitch monta o capítulo virtualmente, divide em alturas configuráveis, tenta evitar texto e balões, oferece correção visual e exporta PNG, JPG ou WEBP sem modificar as imagens de origem.

## Guia rápido

```text
Importar → Analisar → Revisar → Corrigir → Configurar produção → Exportar
```

1. Importe as páginas na ordem do capítulo.
2. Escolha um perfil e analise.
3. Revise cortes pendentes e de risco alto; ajuste a linha diretamente no editor quando necessário.
4. Configure largura, formato e watermark.
5. Salve o projeto `.smartstitch` e exporte.

Perfis:

- **Econômico:** menor uso de CPU e semântica mais localizada.
- **Equilibrado:** configuração recomendada para uso normal.
- **Preciso:** análise mais ampla e maior custo computacional.

Estados de corte:

- **Seguro:** a análise não encontrou conflito relevante; ainda merece revisão no Beta.
- **Revisar:** não houve evidência suficiente para aceitar automaticamente.
- **Manual:** a posição foi definida pelo usuário e prevalece sobre a sugestão automática.

Projetos preservam fontes, ordem, cortes, revisões, produção e watermark. O autosave de recuperação fica separado do arquivo principal.

## Beta portátil para Windows

1. Baixe `LobiStitch-0.7.0-beta.1-windows-x64.zip` em [Releases](https://github.com/Malvessss/LobiStitch/releases).
2. Extraia o ZIP inteiro para uma pasta com permissão de escrita.
3. Execute `LobiStitch.cmd`.
4. Na primeira execução, autorize o download local dos modelos semânticos se desejar proteção por CTD e segmentação de balões.

O runtime Python já acompanha o pacote. Os checkpoints são baixados das fontes originais e verificados por SHA-256; eles não são incorporados no ZIP desta primeira Beta por cautela de redistribuição.

## Executar pelo código-fonte

Requer Python 3.11+:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python main.py
```

A análise semântica pesada usa um ambiente externo isolado. Consulte [SEMANTIC_SETUP.md](SEMANTIC_SETUP.md). A interface e as heurísticas continuam operando com fallback visual se esses modelos não estiverem configurados.

## Privacidade e segurança

- O processamento é local.
- Não há telemetria, analytics ou upload automático de imagens e logs.
- Logs ficam em `%LOCALAPPDATA%\SmartStitch\logs` para manter compatibilidade com instalações anteriores.
- O envio de Issues e anexos só ocorre por ação do usuário.
- Não anexe capítulos, raws ou projetos que você não possa compartilhar publicamente.

## Feedback Beta

Use os [formulários de Issues](https://github.com/Malvessss/LobiStitch/issues/new/choose) para bug, feedback ou sugestão. Inclua a versão, perfil, quantidade de imagens e passos de reprodução. Para bugs críticos de corte, envie apenas material sintético/próprio ou um recorte que você tenha direito de publicar.

## Compatibilidade

O nome público mudou de **Smart Stitch** para **LobiStitch**, mas os identificadores internos `smart_stitch`, `.smartstitch`, `QSettings("SmartStitch", "SmartStitch")` e `%LOCALAPPDATA%\SmartStitch` foram mantidos nesta Beta. Projetos e preferências existentes continuam compatíveis.

## Desenvolvimento

- Leia [AGENTS.md](AGENTS.md) antes de alterar o pipeline.
- Estado comprovado e limitações: [CURRENT_STATE.md](CURRENT_STATE.md).
- Contribuições: [CONTRIBUTING.md](CONTRIBUTING.md).
- Dependências e redistribuição: [docs/LICENSE_AUDIT.md](docs/LICENSE_AUDIT.md) e [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Licença

O código próprio do LobiStitch é licenciado sob **GNU Affero General Public License v3.0 only (AGPL-3.0-only)**. Componentes de terceiros continuam sob suas próprias licenças e avisos; consulte [LICENSE](LICENSE), [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) e [docs/LICENSE_AUDIT.md](docs/LICENSE_AUDIT.md).
