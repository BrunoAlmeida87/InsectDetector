# Insect Detector

Aplicativo desktop em português do Brasil para localizar movimentos pequenos em vídeos de vigilância, inclusive gravações noturnas infravermelhas. A revisão humana é indispensável. Aranhas, mosquitos, poeira, reflexos e artefatos podem parecer iguais quando ocupam poucos pixels. As categorias são hipóteses sobre o movimento. Esta versão usa visão computacional clássica e não inclui um modelo de IA treinado para a Tapo C100.

## Versão portátil para Windows 10/11 x64

O clone do repositório contém o código-fonte. Para gerar `InsectDetector.exe`, siga [a receita de compilação](portable/README.md). O executável não está incluído no Git.

Abra **InsectDetector.exe** com dois cliques. Ele já inclui o Python e as dependências e funciona sem internet. Aguarde a extração temporária a cada abertura e reserve pelo menos 1 GB livre, além do espaço para os resultados. Ao fechar, os componentes temporários são removidos e as análises permanecem em `%LOCALAPPDATA%\InsectDetector`. Se a janela não aparecer, consulte `inicializacao.log` nessa pasta. O executável não tem assinatura digital.

Para testar o pacote, execute `InsectDetector.exe --self-test` no prompt e confira o resultado em inicializacao.log. Consulte [a receita de compilação](portable/README.md) para gerar o executável a partir do código.

## Alternativa para executar o código-fonte no Windows 10/11 x64

1. Instale o [Python 3.12 de 64 bits](https://www.python.org/downloads/windows/) com o launcher `py` e o pip. Para usar o comando `python`, marque a opção de adicionar ao PATH.
2. Extraia a pasta completa em um local gravável, por exemplo `C:\InsectDetector`. Execute **instalar.bat**. Ele cria o ambiente isolado `.venv`, instala os pacotes binários do requirements.txt, verifica dependências e testa as importações. É preciso acesso ao PyPI na primeira instalação, salvo se você preparar os pacotes abaixo.
3. Execute **iniciar.bat**. Se houver erro, leia a mensagem na janela do terminal. Caso faltem bibliotecas do sistema, confira o Microsoft Visual C++ Redistributable x64 e, nas edições Windows N, o Media Feature Pack.

O PyAV fornece as bibliotecas FFmpeg. O PySide6-Essentials fornece os componentes Qt usados pela janela. Não é preciso instalar o executável FFmpeg, um servidor ou o CUDA Toolkit. O processamento é local. Mantenha os vídeos em disco local e use uma câmera por análise.

### Preparar uma instalação sem conexão

Em outro Windows x64 com a mesma versão do Python, abra o terminal na pasta do projeto e execute

```bat
py -3.12 -m pip download --only-binary=:all: -r requirements.txt -d wheels
```

Copie o projeto com a pasta `wheels` e o instalador offline do Python para o computador de destino. Quando encontra pacotes em `wheels`, o instalador usa apenas essa pasta. Ao atualizar versões, renove o conjunto completo de pacotes. Não copie uma pasta .venv entre máquinas.

## Primeira análise

1. Copie as gravações do microSD para um disco local, mantendo a estrutura das pastas. Abra **+ Pasta** para procurar recursivamente ou **+ Arquivos** para selecionar vários itens. São aceitos MP4, MKV, AVI, MOV e TS. Os originais são lidos sem edição. Evite importar a própria pasta de resultados.
2. Confira a lista ordenada e os avisos. A leitura inicial verifica tamanho, preenchimento uniforme com zeros ou 0xFF, presença de vídeo, FPS e decodificação inicial. Reservas são inferidas. Danos internos podem aparecer só durante a leitura sequencial. Conteúdo criptografado ou proprietário precisa ser exportado em formato legível.
3. Confira o relógio. O aplicativo procura data e hora no nome (como 20260101_235955.mp4) ou na combinação pasta/data e nome/hora, depois consulta metadados de criação e por fim usa a última modificação como estimativa. Metadados com fuso são convertidos para a hora local do computador. Ajuste o fuso do Windows e use **Corrigir horário** para definir o início do arquivo selecionado. Isso não regrava o vídeo. Diferenças acima de meio segundo são sinalizadas como lacunas ou sobreposições. Cada arquivo sobreposto é analisado separadamente.
4. Escolha **Início** e **Fim** após importar e corrigir horários. **Todos os vídeos** ajusta os campos à lista inteira; **Vídeo selecionado** usa só a gravação destacada. Para apontar um instante no vídeo, navegue pela prévia e clique em **Início ← prévia** ou **Fim ← prévia**. Os botões **30 min** e **1 h** definem o fim a partir do início. O resumo mostra quantos vídeos e quanto tempo de gravação entram na análise, além de avisar se parte do período está fora dos arquivos. O início está incluído e o fim fica de fora; para passar da meia-noite, avance a data final em um dia. Exemplo: 01/01/2026 22h até 02/01/2026 06h.
5. Selecione uma linha, navegue pelo controle sob a prévia e arraste um retângulo na imagem. **Área inteira** restaura o quadro completo. A área é proporcional e vale para todos os vídeos da análise. Excluir relógios sobrepostos, vegetação e reflexos pode ajudar.
6. Comece com um trecho curto em **Completo**. Clique em **Iniciar análise**. A janela permanece disponível para pausar, continuar e cancelar. Os parâmetros da sessão ficam fixos. CPU e GPU mostram o uso geral da máquina. A GPU aparece como traço quando nvidia-smi não fornece uma leitura.
7. Abra **Ocorrências**. Clique em uma marca laranja ou linha da tabela. O traço sobre a prévia indica o percurso. A ampliação usa vizinho mais próximo e não inventa detalhes. **Ver clipe** reproduz o vídeo no próprio aplicativo, com pausa e busca. Com a aba de ocorrências ativa, pressione **F** para marcar falso positivo, **V** para confirmar ou **R** para reabrir; o atalho avança para a próxima linha ou página. Os botões fazem a mesma marcação sem avançar. Confirmar significa que a ocorrência interessa ao revisor.
8. Clique em **Exportar CSV, JSON e HTML** após revisar. A exportação atualiza os três arquivos na pasta da sessão. Use **Pasta de resultados** para acessá-los. O CSV usa UTF-8 com BOM e ponto e vírgula. O HTML referencia as mídias por caminhos relativos. Mantenha a pasta junta e confira imagens e caminhos privados antes de compartilhar.

## Ajuste da detecção

| Modo | Comportamento |
| --- | --- |
| Rápido | Decodifica a sequência e analisa um em cada três quadros, sem fluxo óptico. Pode perder passagens curtas. |
| Completo | Analisa todos os quadros selecionados na resolução nativa. |
| Alta sensibilidade | Analisa todos os quadros, reduz o limiar de movimento e aceita deslocamento de um pixel. Mantém o fundo por mais tempo. Pode gerar muitos alertas. |

O detector usa luminância, compensação da variação média de luz, diferença entre quadros e um fundo atualizado por média móvel. O contraste local e os componentes conexos delimitam candidatos. O fluxo óptico esparso de Lucas-Kanade auxilia a associação por proximidade e velocidade. A persistência mínima e a rejeição de grandes contornos reduzem alertas de compressão e bordas. A prévia pode ser escalada. A análise principal preserva os pixels da região selecionada.

- Aumente a sensibilidade ou reduza contraste e ruído para buscar alvos fracos. Esses dois últimos limiares são medidos na escala de cinza de 0 a 255. O ruído define um piso para o limiar de diferença.
- A área mínima e máxima é a quantidade de pixels conectados na máscara. Use mínimo 1 para alvos minúsculos. A área observada pode ser só parte do objeto.
- A velocidade máxima em pixels por segundo limita a associação entre observações. Um limite baixo pode separar voos rápidos. A persistência é o número mínimo de observações de uma trajetória. Aumente-a se aparecerem muitos pontos isolados.
- Deixe diferença e subtração de fundo ligadas no primeiro teste. Para comparar, desative uma por vez. Desligar fluxo óptico economiza processamento.
- **Menos falsos alertas** aumenta os limiares de ruído, área e persistência e reduz a velocidade máxima de associação. Faça uma nova análise curta para avaliar a troca entre menos alertas e possíveis movimentos pequenos perdidos. O preset não altera sessões já criadas.
- Nas novas análises iniciadas pela interface, os valores iniciais são conservadores. **Ignorar relógio no canto superior esquerdo** exclui os primeiros 40% da largura e 8% da altura do quadro; **Ignorar margens externas (5%)** exclui as bordas onde podem surgir artefatos de compressão. Desmarque essas opções se houver algo relevante nessas regiões. Sessões antigas preservam as opções com que foram criadas.
- A pontuação de 0 a 100 combina observações, deslocamento e contraste. Não representa probabilidade. A categoria usa velocidade, área, contraste e irregularidade. Um movimento lento pode ser de um inseto voando longe. Movimentos grandes são filtrados, sem identificação específica de pessoas.
- As marcações de revisão ficam salvas na sessão e aparecem na exportação. O detector não se ajusta automaticamente a elas; análises futuras usam os parâmetros escolhidos no início da sessão. Treinamento com exemplos confirmados e falsos positivos exigiria uma etapa específica de coleta e validação.

Para limitar o custo em cenas muito ruidosas, há limites de 300 candidatos por quadro e 400 trajetórias simultâneas. Máscaras excessivamente densas podem ser ignoradas. Há tolerância a perdas breves. Trajetórias são encerradas no limite de 1.800 observações e na troca de arquivo. Um mesmo objeto pode gerar mais de uma ocorrência. A câmera deve permanecer fixa.

## Armazenamento e retomada

Cada análise ganha uma pasta datada em `%LOCALAPPDATA%\InsectDetector` no Windows ou `~/InsectDetector` no Linux. O arquivo insect.log com rotação registra erros e avisos. Os bancos SQLite contêm parâmetros, caminhos, relógios, progresso e revisões. Abra apenas sessões de origem confiável.

- **Pausar** mantém a tarefa em memória. **Cancelar** interrompe e preserva o progresso da análise. Aguarde a interrupção antes de fechar. Depois use **Abrir análise**, escolha sessao.db e pressione **Retomar análise salva**. Para mudar opções, inicie outra análise.
- Após cancelar durante a detecção, a aba **Ocorrências** mostra os registros em páginas de 200. A imagem e o zoom são lidos do vídeo original ao selecionar uma linha. **Ver clipe** gera o clipe da ocorrência escolhida sob demanda e o reproduz dentro do aplicativo, sem esperar a etapa final de evidências. Os vídeos originais devem continuar no mesmo caminho.
- O detector grava estado e trajetórias a cada 600 quadros, ao cancelar e no fim de cada arquivo. Após uma queda pode repetir trabalho desde a última gravação. A retomada relê o início do arquivo em curso para manter a numeração exata e pula a detecção já salva. Não mova, altere ou renomeie os originais.
- A barra reserva 85% para análise e 15% para evidências. O tempo restante é aproximado. A contagem durante o processamento reflete eventos já gravados. Falhas de leitura são registradas e o programa segue para os próximos arquivos. Consulte o log e inicie outra sessão após corrigir uma falha.
- Para cada evento o quadro representativo é o de maior contraste da trajetória. A posição parte do canto superior esquerdo e a numeração começa em zero. São gravados PNG original, recorte ampliado 5× e MP4 sem áudio de até cinco segundos de cada lado. O clipe pode incluir contexto fora do filtro, usando arquivos adjacentes da sessão. Lacunas são omitidas. O clipe usa a taxa nominal do vídeo de origem, portanto taxas variáveis ou diferentes entre segmentos podem alterar a duração de reprodução.
- Reserve espaço em disco. Milhares de eventos com imagens Full HD e clipes podem ocupar dezenas de GB. Faça um teste curto antes da noite inteira. A opção CUDA tenta decodificação NVIDIA via FFmpeg quando suportada pelo pacote, driver e codec. O detector OpenCV roda na CPU. A falta de CUDA não impede a análise.

## Desenvolvimento e validação

No Windows, após instalar, execute no terminal da pasta do projeto

```bat
.venv\Scripts\python -m tests.synthetic
.venv\Scripts\python -m unittest discover -v
.venv\Scripts\python -m tests.long_run
```

O primeiro comando cria uma gravação em `.amostras` com pontos, voo irregular, rastejamento, poeira, ruído, iluminação variável e um retângulo grande. O segundo executa os testes automatizados, inclusive a janela Qt em modo offscreen. O último é opcional e gera um vídeo estático temporário de 12 h a 15 FPS, 64 × 48. Verifica ordem e contagem dos 648 mil quadros e ausência de eventos.

Em Linux com Python 3.12, use `python -m venv .venv`, `.venv/bin/python -m pip install -r requirements.txt` e `.venv/bin/python -m unittest discover -v`. Em uma sessão gráfica, execute `.venv/bin/python main.py`.

O pacote insect separa leitura e horários (video), movimento e associação (detection), persistência (session), evidências e exportação (report), processamento assíncrono (worker) e interface (ui e widgets). O método Detector.events é o ponto de partida para acrescentar classificação complementar após validar um modelo em gravações reais rotuladas.

**Limites de validação.** Os testes sintéticos em Linux não garantem eficácia em cenas reais, velocidade em Full HD nem compatibilidade específica com Windows, RTX 2060 ou firmware da Tapo. Antes de confiar na triagem, compare trechos reais anotados manualmente com os resultados e registre movimentos perdidos e falsos alertas por hora.
