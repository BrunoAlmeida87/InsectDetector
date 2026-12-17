# Gerar o executável x64

Use uma pasta de compilação vazia fora do repositório, Python 3.12 e Go 1.24.6 no PATH. Os comandos a seguir são para Linux. Ajuste o caminho do projeto se necessário.

```sh
curl -fsSL https://api.nuget.org/v3-flatcontainer/python/3.12.10/python.3.12.10.nupkg -o python.zip
python -m pip download --only-binary=:all: --platform win_amd64 --python-version 3.12 -d wheels numpy==2.4.6 opencv-python-headless==4.14.0.94 PySide6-Essentials==6.8.3 shiboken6==6.8.3 av==17.1.0 psutil==7.2.2
python /workspace/InsectDetector/portable/pack.py
```

O script compila launcher.go e anexa um ZIP contendo o aplicativo, testes e runtime local. Ele verifica a integridade do ZIP gerado. Para validar no Windows, abra InsectDetector.exe e rode também a opção --self-test. O launcher não instala componentes do sistema e não precisa de privilégios administrativos.
