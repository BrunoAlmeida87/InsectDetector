# Insect Detector

Aplicativo desktop em português do Brasil para localizar movimentos pequenos em vídeos de vigilância, inclusive gravações noturnas infravermelhas. A revisão humana é indispensável. Aranhas, mosquitos, poeira, reflexos e artefatos podem parecer iguais quando ocupam poucos pixels. As categorias são hipóteses sobre o movimento. Esta versão usa visão computacional clássica e não inclui um modelo de IA treinado para a Tapo C100.

## Versão portátil para Windows 10/11 x64

O clone do repositório contém o código-fonte. Para gerar `InsectDetector.exe`, siga [a receita de compilação](portable/README.md). O executável não está incluído no Git.

Abra **InsectDetector.exe** com dois cliques. Ele já inclui o Python e as dependências e funciona sem internet. Na primeira abertura os componentes são extraídos para `%LOCALAPPDATA%\InsectDetector\runtime`; as aberturas seguintes reutilizam essa cópia e ficam bem mais rápidas. Uma versão nova do executável substitui a cópia anterior automaticamente. Reserve pelo menos 1 GB livre, além do espaço para os resultados. As análises ficam em `%LOCALAPPDATA%\InsectDetector`. Se a janela não aparecer, consulte `inicializacao.log` nessa pasta. O executável não tem assinatura digital.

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
6. Comece com um trecho curto no perfil **Equilibrado** e modo **Completo**. Clique em **Iniciar análise**. A janela permanece disponível para pausar, continuar e cancelar. Os parâmetros da sessão ficam fixos. CPU e GPU mostram o uso geral da máquina. A GPU aparece como traço quando nvidia-smi não fornece uma leitura.
7. Abra **Ocorrências**. Clique em uma marca laranja ou linha da tabela. O traço sobre a prévia indica o percurso. A ampliação usa vizinho mais próximo e não inventa detalhes. **Ver clipe** grava, na pasta da análise, um trecho de cerca de 10 segundos do vídeo original (5 s antes e 5 s depois da ocorrência) e o reproduz no próprio aplicativo, com pausa e busca; da segunda vez abre o clipe já gravado. No reprodutor, **Zoom no alvo (4×)** alterna entre o quadro inteiro e uma ampliação que acompanha a trajetória estimada, sem gravar outro vídeo. Perto das bordas ou de lacunas entre arquivos, a posição ampliada pode ser aproximada. Com a aba de ocorrências ativa, pressione **F** para marcar falso positivo, **V** para confirmar ou **R** para reabrir; o atalho avança para a próxima linha ou página. Os botões fazem a mesma marcação sem avançar. As setas **←** e **→** passam de uma ocorrência para a outra, mudando de página quando preciso. Para marcar várias de uma vez, selecione-as com Ctrl+clique, Shift+clique ou Ctrl+A (página inteira) e pressione V, F ou R; o programa pede confirmação. **Pontuação de … até …** mostra só a faixa escolhida da pontuação heurística, por exemplo de 90 a 100 para ver só as mais fortes. **Marcar lista inteira…** marca de uma vez todas as ocorrências do filtro atual, em todas as páginas. Marque em lote só o que você conferiu, porque uma ocorrência real marcada como falso positivo ensina o modelo a descartar insetos parecidos. Confirmar significa que a ocorrência interessa ao revisor. Use **Mostrar** para filtrar por situação e **Ordem** para ver primeiro as de maior probabilidade ou pontuação. A linha do tempo mostra a densidade de ocorrências da análise inteira, com a página atual em destaque; clique nela para abrir a ocorrência mais próxima. Essas marcações também ensinam o programa: veja *Triagem aprendida com as suas revisões*.
8. Clique em **Exportar CSV, JSON e HTML** após revisar. A exportação atualiza os três arquivos na pasta da sessão, mais `episodios.csv` com os episódios de movimento. Use **Pasta de resultados** para acessá-los. O CSV usa UTF-8 com BOM e ponto e vírgula. O HTML referencia as mídias por caminhos relativos. Mantenha a pasta junta e confira imagens e caminhos privados antes de compartilhar.

## Ajuste da detecção

Escolha um **Perfil** no painel de opções. Ele preenche todos os limiares; alterar qualquer valor muda o perfil para *Personalizado*. O perfil não altera análises já criadas.

| Perfil | Quando usar |
| --- | --- |
| Equilibrado (recomendado) | Ponto de partida. Filtra granulado, folhas, pixels quentes e ruído de compressão mantendo a maioria dos alvos. |
| Menos falsos alertas | Cenas muito ruidosas, chuva ou muita vegetação. Perde mais alvos fracos e curtos. |
| Alvos fracos (mais alertas) | Insetos distantes ou pouco contrastados. Gera mais alertas para revisar. |

| Modo | Comportamento |
| --- | --- |
| Rápido | Decodifica a sequência e analisa um em cada três quadros, sem fluxo óptico. Pode perder passagens curtas. |
| Completo | Analisa todos os quadros selecionados na resolução nativa. |
| Alta sensibilidade | Analisa todos os quadros, reduz o limiar de movimento e mantém o fundo por mais tempo. Pode gerar muitos alertas. |

O detector usa luminância, compensação da variação média de luz, diferença entre quadros e um fundo atualizado por média móvel. O contraste local e os componentes conexos delimitam candidatos. O fluxo óptico esparso de Lucas-Kanade auxilia a associação por proximidade e velocidade. A análise principal preserva os pixels da região selecionada.

### Como os falsos alertas são filtrados

Nas gravações noturnas a maior parte dos alertas falsos vem de regiões que oscilam sozinhas: folhas ao vento, granulado do sensor, blocos da compressão que mudam a cada quadro-chave e pixels quentes. Cada etapa abaixo descarta um desses padrões:

- **Limiar adaptativo ao ruído local.** O quadro é dividido em blocos de 8 × 8 pixels e o programa mede quanto cada bloco varia sozinho entre quadros. Onde a imagem oscila muito, como na vegetação, o contraste exigido sobe; nas paredes paradas continua baixo. A medida sobe rápido numa rajada de vento e desce devagar.
- **Áreas com movimento constante.** Células de 16 × 16 pixels que têm candidatos em mais de 30% dos quadros recentes não iniciam trajetórias. Assim pixels quentes, reflexos e folhas deixam de gerar ocorrências; algo que entra nessa área já sendo seguido continua sendo seguido.
- **Memória de movimento grande.** Quando algo com mais pixels em movimento que o maior inseto permitido (**Área máx.**) se mexe, como uma pessoa, uma criança no berço, uma mão, uma roupa ou um cobertor ao vento do ventilador, a área dele e uma margem de 16 pixels ficam marcadas por 1,5 s. Ali nenhuma trajetória nova começa, e uma trajetória que passe mais da metade do tempo a até 1,5 s de um movimento grande no mesmo lugar, antes ou depois, é descartada. Assim dedos e dobras de tecido que se mexem junto com o corpo não viram ocorrências. Para perceber movimentos lentos de borda suave, essa medida compara o quadro e o fundo suavizados, com limiar menor que o dos insetos. Onde o movimento grande é quase contínuo (vegetação, cortina sempre balançando: mais de 60% do tempo recente, numa média de cerca de 12 s; nos primeiros segundos de cada arquivo, a média de todo o tempo já visto), a memória deixa de valer, e quem cuida dessas áreas são os dois filtros anteriores; sem isso, um inseto que passasse na frente das folhas nunca seria detectado. O custo é que um inseto que passe exatamente onde e quando a pessoa se mexe também é ignorado. A opção **Ignorar movimento junto a objetos grandes** liga ou desliga a memória. Ela não reconhece pessoas: só mede o tamanho do que se move.

### Episódios de movimento

Um inseto pousado na pele não se move em relação a ela: a detecção de trajetórias não o vê, e a memória acima descarta os alertas do movimento da pessoa. Para não perder esses momentos, cada vez que algo grande se mexe fora das áreas de movimento contínuo o programa registra um **episódio de movimento**: por exemplo, "06:52:20 a 06:52:30, região da mão". Os quadros com movimento grande se juntam num episódio, que termina após 2 s sem movimento e é cortado em 60 s. Episódios com menos de 3 quadros de movimento são ignorados, assim como os primeiros 2 s de cada arquivo, enquanto o programa aprende o que se mexe sempre. Cada episódio guarda o intervalo, a área que se mexeu (contorno na prévia) e o quadro de maior movimento.

Na aba **Ocorrências**, escolha **Lista: Episódios de movimento**. A tabela mostra início, duração, centro e área de pico; a ordem pode ser cronológica, por duração ou por área. **Ver clipe** grava o episódio inteiro com 2 s de folga de cada lado (até 20 s de cada lado do quadro de maior movimento), e **Zoom no alvo** amplia o centro da área. Procure ali insetos pousados ou voando por perto. Marque **V** quando vir algo e **F** quando não houver nada; essas marcações ficam na lista de episódios e não entram no treino do modelo. A exportação grava também `episodios.csv`.

Num caso real de picada confirmada (câmera 1080p infravermelha, pessoa dormindo que mexe a mão), um trecho de 10 s gerava 112 ocorrências no Equilibrado sem a memória e nenhuma delas era o mosquito, pousado como um ponto escuro de 2 a 3 pixels. Com a memória, são 0 ocorrências e um único episódio, cujo clipe mostra o mosquito. Episódios dependem da memória de movimento grande: com a opção desligada, ou em análises criadas antes desta versão, a lista fica vazia.
- **Fundo seletivo.** O fundo não é atualizado onde há movimento. Um inseto lento não é absorvido enquanto anda, e um borrão parado é incorporado em segundos.
- **Picos de candidatos.** Num quadro com muito mais candidatos do que o normal da cena (quadro-chave, flash), as trajetórias existentes continuam, mas nenhuma nova começa. Uma troca dia/noite que dure mais de 30 quadros recomeça o fundo.
- **Associação pela velocidade da própria trajetória.** O ponto seguinte precisa estar perto da posição prevista, com folga proporcional à velocidade recente. Algo parado não salta dezenas de pixels. Falhas de até meio segundo não dividem a trajetória.
- **Validação da trajetória.** Para virar ocorrência, a trajetória precisa ter deslocamento líquido mínimo e coerência mínima (deslocamento sobre percurso em janelas de 8 observações, o que aceita voos curvos e rejeita tremores). O alvo precisa ter sido visto em ao menos 40% dos quadros, nenhum salto pode responder sozinho por mais da metade do percurso, e a trajetória não pode ficar parada a maior parte do tempo dando saltos entre posições fixas. Trajetórias paradas por 15 observações são encerradas.

Comparativo em quatro cenas noturnas sintéticas com gabarito (`python -m tests.benchmark`): textura de parede, folhas ao vento, granulado, compressão H.264, pixels quentes, relógio e mudança de exposição, com seis insetos de tipos diferentes em cada cena, um minuto por cena. A quarta cena, **berço**, acrescenta uma criança dormindo: braço e mão que se mexem em surtos, dedos que mexem sozinhos com a mão parada e um cobertor que tremula com o ventilador.

| Configuração | Falsos alertas (4 min) | Só na cena do berço | Insetos encontrados |
| --- | --- | --- | --- |
| Versão inicial | 9.695 | 2.423 | 16 de 24 |
| Equilibrado sem a memória de movimento grande | 6 | 5 | 22 de 24 |
| Equilibrado | 1 | 0 | 22 de 24 |
| Menos falsos alertas | 0 | 0 | 16 de 24 |
| Alvos fracos | 25 | 2 | 23 de 24 |

Nas três primeiras cenas os números do Equilibrado e do Menos falsos alertas não mudaram com a memória de movimento grande. Sem ela, o Alvos fracos tinha 37 falsos alertas (15 no berço) e os mesmos insetos encontrados. Em vídeo 2K a memória acrescenta cerca de 15% ao tempo de análise.

Os números servem para comparar versões. Cenas reais têm outros ruídos: confirme com trechos revisados da sua câmera.

### Parâmetros

- **Sensibilidade**, **Contraste mín.** e **Ruído** controlam a diferença exigida, na escala de cinza de 0 a 255. O ruído define um piso para o limiar.
- **Área mín. e máx.** é a quantidade de pixels conectados na máscara. Área 1 aceita alvos de um pixel, mas também muito mais granulado.
- **Vel. máx.** limita a associação entre observações. **Persistência** é o número mínimo de observações.
- **Deslocamento mín.** é a distância líquida percorrida, em pixels. **Coerência mín.** é a continuidade do movimento, de 0 a 100%.
- Deixe diferença e subtração de fundo ligadas. Desligar o fluxo óptico economiza processamento. **Ignorar relógio** exclui os primeiros 40% da largura e 8% da altura; **Ignorar margens** exclui 5% de cada borda.
- A pontuação de 0 a 100 combina observações, deslocamento, contraste e coerência. Não é probabilidade. A categoria usa velocidade, área, contraste e irregularidade; o limite entre voo e caminhada é relativo à largura do quadro. Movimentos grandes são filtrados pela memória de movimento grande, sem identificação de pessoas.

Para limitar o custo, há limites de 300 candidatos por quadro e 400 trajetórias simultâneas. Trajetórias são encerradas no limite de 1.800 observações e na troca de arquivo. A câmera deve permanecer fixa.

## Triagem aprendida com as suas revisões

As marcações **Confirmar (V)** e **Falso positivo (F)** ensinam o programa a reconhecer o que você considera falso na sua câmera.

1. Revise ao menos 10 ocorrências de cada tipo; mais é melhor, de noites e análises diferentes.
2. Na aba **Ocorrências**, clique em **Treinar modelo**. O treino usa as marcações de todas as análises salvas e mostra, por validação cruzada, quanto o corte sugerido mantém das confirmadas e quanto remove dos falsos. O corte sugerido é o maior que manteve 95% das confirmadas.
3. Novas análises calculam a **probabilidade** de cada ocorrência (coluna *Prob. modelo*). Com **Corte do modelo** acima de zero, as ocorrências abaixo do corte ficam como **Filtradas**: continuam salvas e visíveis em *Mostrar → Filtradas pelo modelo*, mas não aparecem na lista principal e não geram imagens nem clipes, o que também economiza tempo e disco.
4. **Reavaliar com modelo** aplica o modelo atual e o corte a uma análise já feita. Marcações feitas por você nunca mudam.

O modelo é uma regressão logística sobre medidas da trajetória: duração, deslocamento, coerência, paradas, regularidade dos passos, curvas, velocidade, área, contraste, erro de previsão e proximidade de movimento grande (quanto da trajetória ficou junto a um movimento grande e com que frequência aquele lugar tem movimento grande, como o berço). Um modelo treinado antes dessas duas medidas continua funcionando sem elas; treine de novo para aproveitá-las. Ele fica em `modelo.json` na pasta do aplicativo, e cada análise guarda a cópia com que foi criada. Treine de novo depois de revisar mais ocorrências.

## Armazenamento e retomada

Cada análise ganha uma pasta datada em `%LOCALAPPDATA%\InsectDetector` no Windows ou `~/InsectDetector` no Linux. O arquivo insect.log com rotação registra erros e avisos. Os bancos SQLite contêm parâmetros, caminhos, relógios, progresso e revisões. Abra apenas sessões de origem confiável.

- **Vídeos em paralelo** analisa vários arquivos ao mesmo tempo, um por processo. *Automático* usa metade dos núcleos, até 4. O resultado é idêntico ao da análise sequencial, porque as trajetórias já são encerradas na troca de arquivo. Cada processo usa memória própria.
- **Pausar** mantém a tarefa em memória. **Cancelar** interrompe e preserva o progresso da análise. Aguarde a interrupção antes de fechar. Depois use **Abrir análise**, escolha sessao.db e pressione **Retomar análise salva**. Para mudar opções, inicie outra análise.
- A aba **Ocorrências** mostra os registros em páginas de 200, inclusive após cancelar. A imagem e o zoom são lidos do vídeo original ao selecionar uma linha. **Ver clipe** gera o clipe e as imagens da ocorrência escolhida sob demanda e o reproduz dentro do aplicativo. A análise não gera clipes automaticamente para todos os alertas. Os vídeos originais devem continuar no mesmo caminho.
- O detector grava estado, trajetórias e ocorrências juntos a cada 30 segundos, ao cancelar e no fim de cada arquivo, em transações curtas. O banco usa o modo WAL, que permite consultar as ocorrências enquanto a análise grava. Após uma queda pode repetir até 30 segundos de trabalho por arquivo. A retomada relê o início do arquivo em curso para manter a numeração exata e pula a detecção já salva. Não mova, altere ou renomeie os originais.
- Análises criadas por versões anteriores são atualizadas ao abrir e retomam com os filtros e parâmetros com que foram criadas.
- A barra mostra o progresso da análise dos vídeos. O tempo restante é aproximado. A contagem durante o processamento reflete eventos já gravados. Falhas de leitura são registradas e o programa segue para os próximos arquivos. Consulte o log e inicie outra sessão após corrigir uma falha.
- Para cada evento o quadro representativo é o de maior contraste da trajetória. A posição parte do canto superior esquerdo e a numeração começa em zero. Ao clicar em **Ver clipe**, são gravados PNG original, recorte ampliado 5× e MP4 sem áudio de até cinco segundos de cada lado. O clipe pode incluir contexto fora do filtro, usando arquivos adjacentes da sessão. Lacunas são omitidas. O clipe usa a taxa nominal do vídeo de origem, portanto taxas variáveis ou diferentes entre segmentos podem alterar a duração de reprodução. Relatórios exportados incluem links de mídia apenas para ocorrências cujos clipes foram gerados.
- Reserve espaço em disco para os clipes solicitados. A opção CUDA tenta decodificação NVIDIA via FFmpeg quando suportada pelo pacote, driver e codec. O detector OpenCV roda na CPU. A falta de CUDA não impede a análise.

## Desenvolvimento e validação

No Windows, após instalar, execute no terminal da pasta do projeto

```bat
.venv\Scripts\python -m tests.synthetic
.venv\Scripts\python -m unittest discover -v
.venv\Scripts\python -m tests.long_run
```

O primeiro comando cria uma gravação em `.amostras` com pontos, voo irregular, rastejamento, poeira, ruído, iluminação variável e um retângulo grande. O segundo executa os testes automatizados, inclusive a janela Qt em modo offscreen. O segundo inclui processamento paralelo, retomada de análises antigas, modelo de triagem e uma cena noturna com falsos alertas. O último é opcional e gera um vídeo estático temporário de 12 h a 15 FPS, 64 × 48. Verifica ordem e contagem dos 648 mil quadros e ausência de eventos.

Para comparar configurações de detecção, execute `.venv\Scripts\python -m tests.benchmark`. O script gera quatro cenas noturnas com gabarito e imprime falsos alertas e insetos encontrados de cada perfil; passe parte do nome para rodar só alguns, por exemplo `-m tests.benchmark Equilibrado`.

Em Linux com Python 3.12, use `python -m venv .venv`, `.venv/bin/python -m pip install -r requirements.txt` e `.venv/bin/python -m unittest discover -v`. Em uma sessão gráfica, execute `.venv/bin/python main.py`.

O pacote insect separa leitura e horários (video), movimento e associação (detection), persistência e processamento paralelo (session), triagem aprendida (learning), evidências e exportação (report), processamento assíncrono (worker) e interface (ui e widgets).

**Limites de validação.** Os testes sintéticos em Linux não garantem eficácia em cenas reais, velocidade em Full HD nem compatibilidade específica com Windows, RTX 2060 ou firmware da Tapo. Antes de confiar na triagem, compare trechos reais anotados manualmente com os resultados e registre movimentos perdidos e falsos alertas por hora.
