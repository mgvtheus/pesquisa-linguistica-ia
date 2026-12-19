# Plano: agentes de IA criando uma língua nova no Minecraft

Inspiração: *Generative Agents* (Smallville, Park et al. 2023) e *Project Sid* (Altera, 2024, agentes LLM no Minecraft).
Diferença central deste projeto: os agentes começam **sem língua compartilhada** e só podem falar em IPA, sem usar nenhuma língua existente. Depois inventam uma escrita própria.

---

## 1. O problema principal (e como contorná-lo)

Um LLM já sabe português, inglês etc. Se pedirmos só "invente uma língua", o resultado tende a ser **relexificação**: inglês com palavras trocadas, mesma gramática, e todos os agentes "entendem" porque o modelo é o mesmo por baixo.

Para a língua realmente *emergir*, o desenho precisa garantir três coisas:

1. **Mentes separadas.** Cada agente tem seu próprio dicionário privado ("acho que /ka.lu/ significa madeira"). Nenhum agente vê o dicionário do outro. Significado só se aprende pelo contexto: quem falou, o que estava olhando, o que entregou, o que fez depois.
2. **Canal público restrito.** No chat só passam caracteres IPA. O sistema rejeita qualquer mensagem fora disso e rejeita palavras parecidas demais com palavras de línguas reais.
3. **Pressão para se comunicar.** Tarefas que só se resolvem cooperando (recursos escassos, troca, construção conjunta, avisos de perigo). Sem necessidade, não surge língua.

O pensamento interno dos agentes (planejamento, reflexão) continua numa língua natural, porque é como o LLM raciocina. Isso fica só nos logs, nunca no chat, e é ótimo para pesquisa: dá para comparar o que o agente *quis dizer* com o que *disse* e com o que o outro *entendeu*.

---

## 2. Arquitetura

```
┌──────────────────────────── Servidor Minecraft Java (oficial, local, offline) ───┐
│  mundo pequeno e controlado  ·  plugin/resource pack da escrita  ·  você assiste      │
└───────────────▲──────────────────────────────────────────────────────────────────────┘
                │ protocolo do jogo
┌───────────────┴──────────── Ponte Node.js (Mineflayer) ─────────────────────────────┐
│  1 bot por agente  ·  conjunto FIXO de ações: andar, olhar/apontar, minerar,          │
│  craftar, colocar bloco, entregar item, falar (IPA), escrever placa/livro (glifos)   │
└───────────────▲──────────────────────────────────────────────────────────────────────┘
                │ WebSocket / JSON
┌───────────────┴──────────── Orquestrador Python ────────────────────────────────────┐
│  Loop de cada agente (estilo Smallville):                                             │
│    perceber → memória → recuperar → planejar → agir/falar → refletir                  │
│  Memória: fluxo de memórias com recência + importância + relevância (embeddings)      │
│  Léxico privado por agente: forma IPA ↔ hipótese de significado + confiança          │
│  Portão do chat: validador IPA + filtro anti-língua-existente                         │
│  Registro: SQLite com todo enunciado + contexto completo                              │
└───────────────▲──────────────────────────────────────────────────────────────────────┘
                │
        API do LLM (Claude ou modelo local)       Painel de análise (web)
```

Por que orquestrador próprio em vez de usar o **Mindcraft** direto: o Mindcraft é ótimo para bots que conversam em inglês, mas os prompts, comandos e chat dele assumem língua natural. Vamos reaproveitar ideias e talvez a biblioteca de habilidades dele, mas o controle do experimento (o que o agente vê, o que pode dizer) precisa ser nosso.

---

## 3. Regras do canal de fala

**Validação em camadas, em todo enunciado:**

1. **Caracteres:** só símbolos IPA da lista permitida (consoantes, vogais, diacríticos, marcas de tonicidade e sílaba, espaço). Nada de letras com acento do português, nada de números.
2. **Inventário fonológico (opcional):** cada mundo define um conjunto de sons possíveis (ex.: 20 consoantes e 6 vogais), como um "aparelho vocal" comum. Reduz o caos e torna a análise fonológica mais rica.
3. **Filtro anti-língua-existente:** convertemos listas grandes de palavras de várias línguas (pt, en, es, fr, de, it, ja, zh romanizado…) para IPA com `espeak-ng`/`epitran`, e rejeitamos palavras a uma distância fonética pequena demais de uma palavra real comum. Também barra nomes próprios e onomatopeias óbvias se quisermos.
4. **Juiz LLM (amostragem):** um modelo separado verifica de vez em quando se a frase é decalque palavra por palavra de uma língua conhecida.

Mensagem rejeitada não aparece no chat; o agente recebe só "som impossível" e tenta de novo.

**Canal não verbal (essencial para dar significado):** apontar/olhar para algo, entregar item, gesticular (pular, agachar), andar até um lugar. Sem isso não há como ancorar palavras.

---

## 4. Escrita própria

Fase posterior, quando houver vocabulário estável.

- Os agentes desenham **glifos** numa grade (ex.: 8×8 pixels) descrita em texto ou matriz.
- O sistema registra cada glifo e atribui um código Unicode da área de uso privado.
- Geramos automaticamente um **resource pack com fonte personalizada**, então os glifos aparecem de verdade em placas e livros dentro do jogo.
- Regra: texto escrito só pode usar glifos inventados (nada de IPA nem alfabeto latino).
- Pressão para escrever: deixar recados para quem não está presente, marcar baús/estoques, placas de caminho, registros de troca. Pode surgir pictografia, silabário ou alfabeto, e isso é o que queremos observar.

---

## 5. Medições e análise

Tudo vai para um banco SQLite: enunciado IPA, falante, ouvintes próximos, posição, entidades à vista, inventário, ação seguinte de cada ouvinte, e o pensamento privado do falante e dos ouvintes.

Métricas:
- **Sucesso comunicativo:** o ouvinte fez o que o falante pretendia?
- **Convergência do léxico:** quanto os dicionários privados concordam entre agentes, ao longo do tempo.
- **Estrutura:** inventário de sons usado, lei de Zipf, composicionalidade (similaridade topográfica), ordem de palavras, morfologia emergente.
- **Escrita:** número de glifos, relação glifo↔som↔significado, tipo de sistema.
- **Pureza:** taxa de rejeição pelo filtro, palavras próximas de línguas reais.

Painel web com timeline das conversas, glossário estimado por agente e gráficos.

---

## 6. Fases

| Fase | O que entrega | Critério de pronto |
|---|---|---|
| 0. Infra | Servidor oficial local, 1 bot Mineflayer controlado pelo Python, portão IPA funcionando | bot anda, minera e só consegue falar IPA válido |
| 1. Um agente | Memória, recuperação, plano, reflexão | agente vive um "dia" coerente sozinho |
| 2. Jogo de nomeação | 2–3 agentes num cercado com poucos objetos, tarefas de "me dá X" | taxa de sucesso sobe acima do acaso |
| 3. Vila aberta | 4–6 agentes, rotina diária, tarefas cooperativas, troca | vocabulário compartilhado estável para dezenas de conceitos |
| 4. Escrita | Glifos, resource pack, placas e livros | agentes usam escrita para algo que a fala não resolve |
| 5. Gerações | Agentes novos entram e só aprendem com os mais velhos | medir se a língua fica mais regular (aprendizado iterado) |

---

## 7. Custo e máquina

- Cada agente chama o LLM a cada poucos segundos quando ativo. 5 agentes podem gerar milhares de chamadas por hora. Usar um modelo rápido e barato para o dia a dia e um modelo melhor só para reflexão e criação de palavras.
- Dá para rodar com tempo "pausado": o mundo só avança quando todos os agentes decidiram (mais barato e reproduzível) ou em tempo real (mais natural).
- Máquina local precisa de: Java 21 (servidor), Node.js 20+, Python 3.11+. Para assistir, uma conta do Minecraft Java Edition.

---

## 8. Escolhas em aberto (versão inicial, ver seção 9)

1. **LLM:** API da Claude (rápido para dia a dia, mais forte para reflexão), modelo local via Ollama (grátis, mais fraco), ou misto.
2. **Quantos agentes** começar (sugestão: 3 na fase 2, 5 na fase 3).
3. **Língua do pensamento interno:** português (mais fácil de você ler) ou inglês (modelos raciocinam um pouco melhor).
4. **Inventário de sons:** livre (todo IPA) ou fixo e pequeno por mundo.
5. **Rigor do filtro anti-língua-existente:** quais línguas e qual distância.
6. **Tempo:** pausado por turnos ou tempo real.
7. **Você tem Minecraft Java Edition** para entrar e assistir?

---

## 9. Decisões do usuário (19/12/2026) e ajustes

- **Custo zero.** Motor principal: modelo local via Ollama no PC do usuário. APIs gratuitas (Gemini, Groq) só para chamadas raras e pesadas: reflexão, criação de palavras, glifos. O Claude Pro não sustenta 25 agentes (os limites de uso do plano são pequenos para isso), então fica para o desenvolvimento.
- **Escala:** meta de ~25 agentes em **civilizações separadas e rivais**, cada uma com sua língua. Começar com 2 civilizações × 3 agentes e crescer conforme o hardware aguentar.
- **Agentes econômicos em chamadas:** rotinas (andar, minerar, plantar, dormir) são scripts sem LLM. O LLM só é chamado em eventos: ouviu fala, viu algo novo, terminou tarefa, conflito, e reflexão periódica. Fila central limita chamadas por minuto.
- **Pensamento interno:** inglês.
- **Sons:** inventário livre, todo o IPA (incluindo cliques, ejetivas, tons).
- **Filtro:** leve. Bloqueia só frases/sequências que sejam claramente uma língua existente (ex.: 2+ palavras seguidas reconhecíveis de uma mesma língua, ou proporção alta de palavras reais). Palavras soltas parecidas, como "wood", são permitidas.
- **Tempo real**, com comandos do usuário no jogo para pausar/continuar (`/tick freeze` + pausa do orquestrador).
- **Usuário participa** com Minecraft Java. Por padrão, o chat dele também passa pelo filtro IPA, para não "contaminar" as línguas.

## 10. Hardware do usuário e ajuste do motor (19/12/2026)

- PC: notebook com Intel Xe integrada, 8 ou 16 GB de RAM. **Modelo local não é viável** (só modelos minúsculos, lentos e fracos demais para inventar língua).
- **Motor: rodízio de APIs gratuitas** atrás de um roteador próprio, com limite de chamadas por provedor e troca automática quando um esgota: Mistral (free, ~2 req/min mas muitos tokens), Gemini (free, ~1.000 req/dia), Groq (free), Cerebras e OpenRouter (free) como reserva.
- Simulação em **sessões** (ex.: 1–2 h) em vez de 24/7, com pausar/continuar.
- Orçamento de chamadas calculado por sessão; o número de agentes cresce até onde o orçamento diário deixar.
- Se a RAM for 8 GB: servidor + jogo + bots fica apertado. Alternativa gratuita: hospedar servidor, bots e orquestrador na Oracle Cloud Always Free (ARM, 24 GB RAM; pede cartão só para verificação) e usar o PC só para jogar.
- Chat do usuário também passa pelo filtro IPA (confirmado).
