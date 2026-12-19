<div align="center">

# LiveCamBR by P4ZZ

**Troca facial em tempo real pela webcam, direto no seu computador.**

![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6)
![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![GPU](https://img.shields.io/badge/GPU-DirectML-7c3aed)
![OBS](https://img.shields.io/badge/OBS-Virtual%20Camera-db2777)

[Recursos](#recursos) • [Instalação](#como-instalar) • [Como usar](#como-usar) • [Problemas](#solução-de-problemas) • [Uso responsável](#uso-responsável)

![Tela do LiveCamBR](docs/LiveCamBR.png)

</div>

---

O LiveCamBR é um aplicativo para Windows que aplica o rosto de uma foto de
referência sobre o rosto captado pela sua webcam. O resultado aparece na
pré-visualização e também pode ser enviado para a **OBS Virtual Camera**, para uso
em outros programas como se fosse uma webcam comum.

> [!IMPORTANT]
> Use somente rostos com autorização explícita da pessoa. O modelo de troca facial
> **não vem incluído** e precisa ser colocado na pasta `models`.

## Recursos

- Troca facial ao vivo, com contador de FPS
- Aceleração por placa de vídeo (DirectML, sem CUDA) ou uso pela CPU
- Saída para a OBS Virtual Camera
- Três perfis de qualidade: 640x480, 1280x720 e 1920x1080
- Temas escuro e claro
- Lembra a última foto, webcam e configurações

## Requisitos

- Windows 10 ou 11 (64 bits)
- Webcam
- Internet para a instalação e a primeira execução
- Python 3.11 x64 (o `instalar.bat` instala, se necessário)
- OBS Studio, somente para a câmera virtual
- Modelo `inswapper_128.onnx` (**não incluído** neste repositório)

## Como instalar

1. Baixe o projeto (**Code > Download ZIP**) e extraia em uma pasta.
2. Baixe o modelo e coloque em `models` (veja
   [Como obter o modelo](#como-obter-o-modelo)).
3. Execute `instalar.bat`. Ele instala o Python 3.11, o Visual C++, as bibliotecas
   e, se você aceitar, o OBS Studio. Se faltar o compilador C++, ele instala o
   Visual Studio Build Tools, que ocupa vários GB e pode demorar.
4. Atualize o driver da placa de vídeo.
5. Para usar a câmera virtual: abra o OBS, clique em **Iniciar câmera virtual**,
   pare a câmera e feche o OBS.

### Como obter o modelo

1. Baixe o `inswapper_128.onnx` pelo link do projeto oficial InsightFace:
   [download](https://github.com/deepinsight/insightface/releases/download/model-zoo/inswapper_128.onnx)
   ([instruções oficiais](https://github.com/deepinsight/insightface/tree/master/examples/in_swapper)).
2. Salve o arquivo na pasta `models` do LiveCamBR, sem mudar o nome. O caminho
   final deve ser `models/inswapper_128.onnx`.

> [!WARNING]
> Segundo o InsightFace, os modelos são disponibilizados **somente para pesquisa
> não comercial**. Para uso comercial ou dúvidas de licença do inswapper, contate
> `contact@insightface.ai`. O projeto oficial informa que este modelo não recebe
> mais manutenção.

## Como usar

1. Execute `LiveCamBR.bat`. Na primeira vez, os modelos de detecção são baixados.
2. Clique em **Selecionar foto** e escolha uma imagem nítida, bem iluminada e com
   um rosto de frente.
3. Escolha a webcam e a resolução.
4. Escolha a execução: **GPU (recomendado)** ou **CPU** (mais lento).
5. Escolha a saída: **Somente pré-visualização** ou **OBS Virtual Camera**.
6. Clique em **Iniciar câmera**. Para encerrar, clique em **Parar**.

Para usar em outro programa, selecione a saída **OBS Virtual Camera** no
LiveCamBR e depois escolha **OBS Virtual Camera** como webcam no outro programa.

### Trocar ou remover a foto

- **Trocar:** clique em cima da foto. Com a câmera ligada, pare e inicie de novo
  para aplicar.
- **Remover:** clique em **Remover foto** (com a câmera parada). O arquivo
  original não é apagado do computador.

## LiveCamBR Mobile (Android)

Transmite o vídeo já processado pelo Face Swap para um celular Android na mesma
rede Wi-Fi, por WebRTC (baixa latência).

1. No LiveCamBR, inicie a câmera e clique em **Ativar servidor** (card
   *LiveCamBR Mobile*). Permita o acesso no Firewall do Windows (rede privada).
2. Clique em **Mostrar QR Code**.
3. No celular, abra o app **LiveCamBR Mobile**, toque em **Ler QR Code** e depois
   em **Iniciar**. Nas próximas vezes, **Buscar PC** encontra o computador sozinho.
4. **Parar** no app interrompe a recepção; **Desativar servidor** encerra tudo.

Sem o app, também funciona abrindo no Chrome do celular o endereço mostrado na
janela do QR Code.

Para gerar o app, abra a pasta `android` no Android Studio e use
**Build > Build APK(s)**. A marca **P4zzDEV** também aparece no vídeo enviado.

## Desempenho

O app inicia em 1280x720. Para mais fluidez, escolha **Desempenho (640x480)**.
Para mais detalhe, **Qualidade (1920x1080)**, que exige mais processamento.
O FPS é limitado pela própria webcam.

## Solução de problemas

| Problema | O que fazer |
| --- | --- |
| Modelo ausente | Confira se existe `models/inswapper_128.onnx`. |
| Nenhum rosto na foto | Use imagem nítida, iluminada e com o rosto visível. |
| GPU indisponível | Atualize o driver e execute `reinstalar_gpu.bat`, ou escolha CPU. Para conferir, execute `diagnostico_gpu.bat`. |
| Câmera virtual não aparece | Instale o OBS Studio, inicie a câmera virtual uma vez e reinicie o app. |
| Webcam ocupada | Feche outros programas que estejam usando a câmera. |
| Desempenho baixo | Reduza para 640x480 e feche programas que usem a GPU. |

## Uso responsável

- Use somente imagens e rostos com **autorização explícita**.
- Não use para se passar por outra pessoa, enganar, fraudar ou difamar.
- A saída sempre recebe a marca visível **P4zzDEV**. Não há opção para removê-la.
- Os modelos do InsightFace têm termos e licenças próprios. Verifique-os antes do
  uso, principalmente para fins comerciais.

## Estrutura do projeto

- `app/main.py`: interface e integração
- `app/engine.py`: detecção e troca facial
- `models/`: modelo ONNX de troca facial (não incluído)
- `instalar.bat`: cria o ambiente virtual e instala as dependências
- `LiveCamBR.bat`: inicia o aplicativo
- `requirements.txt`: versões testadas das bibliotecas

## Tecnologias

Python, PySide6, OpenCV, InsightFace, ONNX Runtime e pyvirtualcam.

---

© 2027 P4zzDEV - Todos os Direitos Reservados
