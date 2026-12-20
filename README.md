# Pesquisa linguística com IA

Agentes de IA vivem num mundo de Minecraft **sem nenhuma língua**. Só podem falar com sons escritos no Alfabeto Fonético Internacional (IPA) e precisam inventar a própria língua a partir do contexto: apontar, entregar coisas, gesticular. Mais tarde, podem inventar uma **escrita própria**, que aparece de verdade nas placas do jogo. Inspirado em *Generative Agents* (Smallville). O plano completo está em `PLANO.md`.

Código aberto (licença MIT). Tudo o que acontece fica registrado para que qualquer pessoa possa conferir, repetir e tentar refutar os resultados.

---

## Passo a passo (primeira vez)

### 1. Instale três programas (uma vez só)

| Programa | Para quê | Link |
|---|---|---|
| **Java 21** (Temurin 21 LTS) | rodar o servidor Minecraft | https://adoptium.net |
| **Node.js 22 LTS** | rodar os bots | https://nodejs.org |
| **Python 3.12** | rodar a mente dos agentes | https://python.org — marque **"Add python.exe to PATH"** |

### 2. Instale o projeto

Dê dois cliques em **`instalar.bat`**. Ele baixa o servidor oficial, instala as dependências e cria o arquivo `.env`. Leva alguns minutos.

### 3. Pegue chaves gratuitas de IA

Crie pelo menos duas. Quanto mais chaves, mais tempo de simulação por dia. Em geral, não pedem cartão.

| Provedor | Onde criar | Linha no `.env` |
|---|---|---|
| Google Gemini | https://aistudio.google.com/apikey | `GEMINI_API_KEY=` |
| Groq | https://console.groq.com/keys | `GROQ_API_KEY=` |
| Mistral | https://console.mistral.ai/api-keys (plano gratuito "Experiment") | `MISTRAL_API_KEY=` |
| Cerebras | https://cloud.cerebras.ai | `CEREBRAS_API_KEY=` |
| OpenRouter | https://openrouter.ai/keys | `OPENROUTER_API_KEY=` |

Abra o arquivo `.env` no Bloco de Notas e cole cada chave logo depois do `=`. Ele está na pasta do projeto. Se você ainda não tiver colado nenhuma, o `iniciar.bat` abre o arquivo para você. **Nunca mande essas chaves para ninguém.**

### 4. Diga quem você é

No `config.yaml`, troque `operador: ""` pelo **seu nome do Minecraft**, por exemplo `operador: "theus"`. Só você pode pausar pelo chat.

### 5. Rode

Dê dois cliques em **`iniciar.bat`**. Ele liga o servidor, a ponte dos bots e os agentes, e abre o **painel** no navegador (http://127.0.0.1:8770).

Para entrar no mundo, abra o Minecraft Java **1.21.11** → Multijogador → Adicionar servidor → endereço **`localhost`**.

---

## Uso no dia a dia

**Painel (navegador):**
- **⏸ Pausar / ▶ Continuar:** congela o mundo e os agentes, e retoma.
- **✍ Liberar escrita:** os agentes passam a poder inventar glifos e escrever em placas. Libere quando já houver algum vocabulário falado.
- **⬇ Exportar dados:** gera CSVs e métricas em `dados\export_...`.
- **Abas:** falas (com o que cada agente *quis dizer*), léxicos (o que cada um *acha* que cada som significa), escrita (os glifos), **diários dos agentes**, **diário de campo**, **experimento** (testes de compreensão, desafios e todas as métricas) e uso das cotas.

**Diário de cada agente:** `dados\<rodada>\agentes\<nome>.md`, um arquivo de texto por agente com hora, onde estava, o que ouviu, o que pensou, o que disse e quis dizer, o que fez e o resultado, o léxico do momento, reflexões e conclusões, descobertas, mortes e saída do mundo. Também aparece no painel, na aba "Diários dos agentes".

**Diário de campo (seu):** escreva na aba "Diário de campo" do painel ou no chat do jogo com `!nota texto`. Fica com data e hora no banco da rodada e vai junto nas exportações.

**No chat do jogo:** `!pausar`, `!continuar`, `!escrita`, `!nota texto`. O resto que você escrever só é "ouvido" pelos agentes que estiverem a até 24 blocos (`raio_audicao`), e só se for IPA válido e não for uma língua existente. Português digitado não existe para eles. Depois de cada fala sua aparece uma linha cinza, só para você, dizendo quem ouviu ou por que ninguém entendeu. Letras simples (`ga na`, `ku ti`) já são IPA. Para símbolos especiais, copie de https://ipa.typeit.org/full/.

**Para ver os glifos dentro do jogo:** em Opções → Pacotes de recursos, ative **escrita_agentes**. O arquivo é colocado lá sozinho. Depois de cada glifo novo, aperte **F3+T** para recarregar.

**No celular, de qualquer lugar:** quando os agentes ligam, a janela deles mostra um link `https://….trycloudflare.com` (também fica em `dados\<rodada>\link_celular.txt` e na aba "Sistema" do painel). Abra no celular e entre com usuário `pesquisa` e a senha do arquivo `senha_painel.txt` (criada sozinha na primeira vez; troque se quiser). Usa o Cloudflare Tunnel (cloudflared, open-source e grátis, sem conta), baixado sozinho na primeira vez para a pasta `ferramentas`. O link muda a cada vez que os agentes são ligados. Para desligar: `acesso_celular: false` no `config.yaml`.

**Para parar:** botão "Encerrar agentes" no painel. Depois digite `stop` na janela do servidor.

---

## Método: rodadas, condições e comparação

Uma rodada só não prova nada: pode ter sido sorte. Por isso o projeto já vem preparado para várias rodadas.

- **Duas condições.** `experimental` é o normal (filtro contra línguas existentes e léxico privado). `controle` é igual, mas sem os dois: as falas que pareceriam língua existente passam (e são só contadas) e os agentes não têm um léxico anotado. Se a língua surgir igual nas duas, o filtro e o léxico não eram o que fazia diferença.
- **Sementes.** Cada rodada tem uma semente que fixa o mapa do Minecraft e os sorteios (quem sabe o quê, descobertas). Faça de 3 a 5 rodadas por condição, com sementes diferentes, e use as **mesmas sementes nas duas condições**.
- **Como fazer uma rodada:** feche tudo (agentes, ponte e servidor), abra **`nova_rodada.bat`**, escolha a condição e a semente, e depois abra o `iniciar.bat`. Cada rodada tem um mundo novo e uma pasta própria em `dados\<condição>_s<semente>`. Para continuar uma rodada parada, é só abrir o `iniciar.bat` de novo. Apague o arquivo `rodada_atual.yaml` para voltar ao `config.yaml` puro.
- **Confiança calculada pelo mundo:** o agente propõe o que acha que um som significa, mas quem dá a nota é o programa. Palavra nova começa em 0,3. Sobe quando quem ouviu reage de forma compatível: entrega algo a quem falou, vai até ele, age sobre o que foi apontado ou repete o som. Cai quando ouviu e fez outra coisa. Não passa de 0,6 enquanto nenhum outro agente usou a forma. Cada reação fica na tabela `reacoes` (também na condição controle, como medida de comunicação), e o agente vê o que os outros fizeram depois das falas dele.
- **Jogo de nomeação completo:** quando um som dá certo, as outras formas do mesmo agente para o mesmo significado enfraquecem (inibição lateral). Quem entende pelo contexto guarda a forma de quem falou. O ouvinte pode acenar "entendi" ou fazer cara de "não entendi" (sem gastar a ação), e isso também conta. Cada agente vê os sons mais usados pelo próprio grupo. A escrita é liberada sozinha quando todos de um grupo têm 5 sons em comum com confiança 0,6 ou mais (`escrita_automatica`). Base e referências: veja a avaliação da rodada 1 no projeto.
- **Grupo junto:** cada civilização nasce e renasce no mesmo ponto. Cada agente sente para que lado estão os outros, e quem se afasta mais que `distancia_max_grupo` volta.
- **Cota:** quando todas as cotas gratuitas acabam, o mundo pausa sozinho e continua quando elas renovam (`retomar_quando_cota_voltar`). Chaves da mesma conta dividem a cota (`uma_conta: true`).
- **Teste de compreensão** (a cada `teste_compreensao_minutos`): pega uma fala recente com intenção concreta (árvore, perigo, comida…). Outro agente ouve só o som e escolhe entre 5 significados. O acaso daria 20%. Ele é feito com alguém da mesma civilização e com alguém de outra (que deveria ficar perto do acaso).
- **Desafios de comunicação** (`desafios`): de tempos em tempos, um agente recebe itens e outro do mesmo grupo passa a precisar de uma **quantidade exata** deles. Só resolve pedindo com sons e gestos, o que pressiona a língua a ter números e combinações. Ambos ganham pão se der certo. Fica registrado se a quantidade foi exata.
- **Gerações** (`geracoes`, desligado por padrão): a cada N minutos o agente mais velho de cada civilização sai e entra um novato que só sabe o básico e aprende ouvindo. Mostra se a língua sobrevive à troca de falantes. Ligue em rodadas de várias horas.
- **Comparar:** **`comparar_rodadas.bat`** junta todas as rodadas em `dados\comparacao.csv`, uma linha por rodada, com:
  - compreensão na mesma civilização e entre civilizações;
  - quanto as falas parecem língua existente;
  - vocabulário compartilhado;
  - desafios cumpridos (e com a quantidade exata);
  - descobertas, aprendizados entre agentes, novatos e mortes.

  Também mostra as médias por condição.

---

## Quanto dá para rodar de graça

Cada agente decide no máximo a cada 15 s e, em média, a cada 20 a 45 s. A cada 12 decisões, ele faz uma reflexão. Com 6 agentes, isso dá algo como 600 a 1.000 chamadas de IA por hora. Somando as cotas gratuitas, dá para algumas horas por dia. Com 25 agentes, a conta fica perto de 1 hora por dia. A aba "Sistema" do painel mostra o uso. Se uma cota acaba, o roteador passa para o próximo provedor. Quando todas acabam, os agentes esperam.

Para esticar a cota, aumente `intervalo_minimo_segundos` no `config.yaml`. As decisões do dia a dia usam primeiro modelos menores (`groq_rapido`, `gemini_lite`), que nos planos gratuitos têm cota separada dos maiores. Os maiores ficam para as reflexões. Se um nome de modelo deixar de existir, rode `python -m linguagem modelos` e troque no `config.yaml`.

---

## Como reproduzir e conferir (falseabilidade)

- **Cada execução** fica registrada na tabela `execucoes` do banco `dados/mundo.sqlite`, com a configuração completa (sem senhas) e uma impressão digital (hash) do código usado.
- **Tudo é gravado:** cada fala (aceita ou barrada, com o motivo), quem ouviu e a que distância, a resposta bruta da IA em cada decisão (pensamento privado incluído), cada ação e seu resultado, memórias, reflexões, léxicos privados e glifos.
- **`exportar_dados.bat`** gera CSVs abertos e um `metricas.json` com:
  - taxa de rejeição;
  - vocabulário e frequências por civilização;
  - **convergência**: quanto os léxicos privados de agentes da mesma civilização concordam;
  - **sobreposição entre civilizações isoladas**: deveria ficar perto de zero;
  - glifos parecidos com letras latinas.
- **Limitações conhecidas:**
  - Os modelos de IA não são deterministas, então duas execuções nunca são idênticas. Por isso guardamos tudo.
  - O filtro contra línguas existentes é heurístico e leve, por decisão do projeto: palavras soltas parecidas passam, frases não. Ele tem cerca de 2% de falsos positivos.
  - A semelhança de glifos com letras é só medida, não bloqueada.
- **Testes:** `.venv\Scripts\python -m pytest tests`

---

## Comandos (opcional, no terminal)

```
.venv\Scripts\python -m linguagem testar-llm           # testa cada chave de IA
.venv\Scripts\python -m linguagem modelos              # lista modelos (se algum nome no config.yaml mudou)
.venv\Scripts\python -m linguagem ipa "ʃa tikɛ ǃqʼo"   # essa fala passaria no filtro?
.venv\Scripts\python -m linguagem lexico               # léxico privado de cada agente
.venv\Scripts\python -m linguagem uso                  # cotas usadas hoje
.venv\Scripts\python -m linguagem rodar --minutos 60   # roda por 60 minutos e para
.venv\Scripts\python -m linguagem nova-rodada --condicao controle --semente 3
.venv\Scripts\python -m linguagem comparar             # junta as rodadas em dados\comparacao.csv
.venv\Scripts\python -m linguagem nota "texto"         # anota no diário de campo
```

## Configuração (`config.yaml`)

- `civilizacoes`: quantas, onde nascem (`spawn`) e quais agentes. Começa com 2 × 3, separadas por ~850 blocos. Para 25 agentes, adicione nomes ou civilizações.
- `raio_audicao`: distância máxima em que um som é ouvido.
- `reflexao_a_cada_turnos`, `intervalo_segundos`, `intervalo_minimo_segundos`: ritmo e custo.
- `provedores`: limites e modelos de cada API gratuita. A ordem conta: os primeiros são tentados antes. `niveis: [rapida]` reserva um modelo para as decisões rotineiras.
- `condicao`, `semente`, `teste_compreensao_minutos`, `desafios`, `geracoes`: desenho experimental (veja "Método").

## Estrutura

```
iniciar.bat            liga tudo e abre o painel
instalar.bat           instala tudo (primeira vez)
exportar_dados.bat     exporta os dados
bridge/ponte.js        bots Mineflayer + WebSocket (ações e percepção)
linguagem/ipa.py       validação de IPA
linguagem/filtro.py    filtro leve contra frases de línguas existentes
linguagem/llm.py       roteador de APIs gratuitas com rodízio e controle de cota
linguagem/agente.py    perceber → lembrar → decidir → falar/agir → refletir
linguagem/escrita.py   glifos inventados + fonte (resource pack) para o jogo
linguagem/mundo.py     orquestra tudo, pausa, chat humano
linguagem/painel.*     painel web
linguagem/analise.py   métricas e exportação
linguagem/registro.py  banco SQLite
tests/                 testes
```
