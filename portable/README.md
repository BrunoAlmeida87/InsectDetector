# Gerar o executável x64

No Windows, execute na raiz do projeto:

```powershell
powershell -ExecutionPolicy Bypass -File portable\build_windows.ps1
```

O script baixa o runtime Python 3.12, o Go 1.24.6 caso não esteja no PATH e as wheels Windows x64. Cada download é conferido por hash SHA-256 antes do uso: o Python e o Go têm o hash fixado no script, e as wheels em `requirements-windows.txt` (pip com `--require-hashes`). Um arquivo diferente interrompe a compilação. O script gera `InsectDetector.exe` na raiz, executa `--self-test` e mantém os arquivos intermediários em `.build`. É necessário ter Python com pip e acesso à internet na compilação. O executável final funciona sem instalação e sem internet. Ele não é versionado no Git devido ao tamanho; gere-o novamente após mudanças no código.

Em Linux, use uma pasta de compilação vazia fora do repositório, Python com pip e Go 1.24.6 no PATH. Ajuste o caminho do projeto se necessário:

```sh
curl -fsSL https://api.nuget.org/v3-flatcontainer/python/3.12.10/python.3.12.10.nupkg -o python.zip
echo "0eb85c2dfccccf1b17352de4c397f69194035b7d37149eacc16f1147d93de3b8  python.zip" | sha256sum -c
python -m pip download --only-binary=:all: --no-deps --require-hashes --platform win_amd64 --python-version 3.12 --implementation cp --abi cp312 -d wheels -r /workspace/InsectDetector/portable/requirements-windows.txt
python /workspace/InsectDetector/portable/pack.py
```

O script compila launcher.go e anexa um ZIP contendo o aplicativo, testes e runtime local. Na primeira abertura o launcher extrai esse conteúdo para `%LOCALAPPDATA%\InsectDetector\runtime\<id>` e o reutiliza nas aberturas seguintes; uma versão nova substitui a anterior automaticamente. Ele verifica a integridade do ZIP gerado. Para validar no Windows, abra InsectDetector.exe e rode também a opção --self-test. O launcher não instala componentes do sistema e não precisa de privilégios administrativos.

## Licenças de terceiros

O executável inclui bibliotecas de terceiros com licenças próprias, cujos textos vêm nas pastas `*.dist-info` dentro do pacote: Python (PSF), Qt via PySide6 (LGPL v3), OpenCV (Apache 2.0), NumPy (BSD) e FFmpeg via PyAV (LGPL v3). A wheel do PyAV traz também a `libx264` (GPL v2 ou posterior), usada para gravar os clipes em H.264. Para uso pessoal isso não exige nada. Antes de distribuir o executável a outras pessoas, confira as obrigações dessas licenças, como incluir os avisos e oferecer o código-fonte correspondente.
