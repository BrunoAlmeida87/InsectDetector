# Gerar o executável x64

No Windows, execute na raiz do projeto:

```powershell
powershell -ExecutionPolicy Bypass -File portable\build_windows.ps1
```

O script baixa o runtime Python 3.12, o Go 1.24.6 caso não esteja no PATH e as wheels Windows x64. Ele gera `InsectDetector.exe` na raiz, executa `--self-test` e mantém os arquivos intermediários em `.build`. É necessário ter Python com pip e acesso à internet na compilação. O executável final funciona sem instalação e sem internet. Ele não é versionado no Git devido ao tamanho; gere-o novamente após mudanças no código.

Em Linux, use uma pasta de compilação vazia fora do repositório, Python com pip e Go 1.24.6 no PATH. Ajuste o caminho do projeto se necessário:

```sh
curl -fsSL https://api.nuget.org/v3-flatcontainer/python/3.12.10/python.3.12.10.nupkg -o python.zip
python -m pip download --only-binary=:all: --platform win_amd64 --python-version 3.12 -d wheels numpy==2.4.6 opencv-python-headless==4.14.0.94 PySide6-Essentials==6.8.3 shiboken6==6.8.3 av==17.1.0 psutil==7.2.2
python /workspace/InsectDetector/portable/pack.py
```

O script compila launcher.go e anexa um ZIP contendo o aplicativo, testes e runtime local. Ele verifica a integridade do ZIP gerado. Para validar no Windows, abra InsectDetector.exe e rode também a opção --self-test. O launcher não instala componentes do sistema e não precisa de privilégios administrativos.
