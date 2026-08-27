# Avisos de terceiros

Este arquivo descreve a candidata local `LobiStitch 0.9 Beta 3`.
Ele é um inventário técnico, não substitui os textos de licença que acompanham
os componentes nem uma revisão jurídica independente antes de publicação.

## A. Componentes distribuídos no ZIP Windows

O ZIP contém a interface LobiStitch e um Python privado CPU-only usado pelos
bridges semânticos. Os textos de licença instalados pelos pacotes permanecem
nos respectivos diretórios `*.dist-info/licenses` do runtime quando fornecidos
pelo pacote. O arquivo `LICENSE` contém a licença do LobiStitch e
`LICENSE-AGPL-3.0.txt` acompanha o runtime por causa do Ultralytics.

| Componente | Versão/pin distribuído | Licença declarada pelo projeto/pacote |
| --- | --- | --- |
| LobiStitch | 0.9 Beta 3 Candidate | AGPL-3.0-only |
| Python | 3.11.9 worker runtime | PSF License |
| PyInstaller bootloader | 6.18.0 build pipeline | GPL-2.0-or-later com exceção de compilação do PyInstaller |
| PySide6 / Qt | runtime da interface | LGPL-3.0 / GPL-3.0 ou licença comercial; avisos Qt do runtime são preservados |
| Pillow | 10.4.0 | HPND |
| NumPy | 1.26.4 | BSD-3-Clause |
| OpenCV | 4.10.0.84 | Apache-2.0 |
| PyTorch / torchvision | 2.5.1+cpu / 0.20.1+cpu | BSD-3-Clause |
| Ultralytics | 8.3.253 | AGPL-3.0 ou licença empresarial; texto AGPL incluído |
| comic-text-detector | commit `440b978563c71b758e31aaa315d100faba1efa2f` | GPL-3.0; código do bridge/repositório acompanha o worker |

O runtime também contém dependências transitivas exigidas pelos componentes
acima. Seus metadados e textos de licença que acompanham os pacotes não foram
removidos pelo pipeline de build.

## B. Componentes e modelos baixados somente no primeiro uso

Estes artefatos **não** entram no ZIP. São baixados por HTTPS para
`%LOCALAPPDATA%\LobiStitch`, verificados por tamanho e SHA-256, gravados em
`.part` e promovidos atomicamente após validação.

| Componente | Pin/identificação | Situação de licença/uso |
| --- | --- | --- |
| CTD checkpoint | `comictextdetector.pt.onnx`, 94.669.756 bytes, SHA-256 `1a86ace74961413cbd650002e7bb4dcec4980ffa21b2f19b86933372071d718f` | obtido da release pinada de Manga Image Translator; não redistribuído no ZIP. O uso do peso continua sujeito aos termos upstream. |
| Modelo de balões | `best.pt`, revisão `f9a4108c4955136a810e5e92207972f3fb3a65fd`, 12.003.405 bytes, SHA-256 `4028152940f7c910f40192f46ede3b3f6c7129e5c76849c324d3564f8ac50198` | o card upstream declara Apache-2.0; não redistribuído no ZIP. |
| Suwayomi Server | `v2.3.2243`, JAR `Suwayomi-Server-v2.3.2243.jar`, SHA-256 `821141b32e170d4a02d3cbdfed577ed8f07bd22383ff5f4132ebb5ae40e98dd5` | MPL-2.0; processo separado consumido apenas por GraphQL localhost, sem fork/incorporação de código no LobiStitch. |
| Eclipse Temurin JRE | 21.0.12.1+1 Windows x64, SHA-256 `d35f31e712f0fcf6ac5a093edc90204fbff22f720ba3950bd09d331d5e621636` | binário OpenJDK/Temurin com avisos próprios; o projeto Temurin declara, entre outros, GPL-2.0 com Classpath Exception. Os notices do arquivo baixado devem acompanhá-lo. |

## C. Serviços e fontes externos

- **Keiyoushi** é um Extension Store remoto configurado como
  `https://github.com/keiyoushi/extensions/raw/repo/index.pb`; o índice, as
  extensões e suas licenças não fazem parte do ZIP. Cada extensão pode ter
  termos próprios.
- **MangaDex** é somente a fonte inicialmente homologada no fluxo opcional. O
  LobiStitch não fornece conteúdo, não faz login, não implementa bypass de
  DRM/paywall/Cloudflare e não assume responsabilidade pelo conteúdo acessível
  por extensões de terceiros.
- O Online Engine é opt-in: Suwayomi e a JRE são baixados para os dados locais
  apenas após confirmação do usuário. Remover o engine preserva pins e
  metadados locais por padrão.

## D. Limites de distribuição

A candidata não é assinada. Windows SmartScreen pode advertir sobre software
não assinado; não há tentativa de contornar essa proteção. Antes de publicação,
a distribuição deve preservar os textos de licença aplicáveis e obter revisão
jurídica independente para qualquer alteração de licenças, de modelos ou da
composição do runtime.
