# Análise de Declínio e Limite Econômico de Poços Marítimos
 
App em Streamlit que recebe o histórico de produção de um poço (CSV), ajusta a curva de declínio hiperbólica de Arps e responde duas perguntas: **vale a pena continuar operando o poço?** e **até quando?**
 
**Autores:** Thiago Mascarenhas e Luana Solano, alunos de Engenharia de Petróleo da UFRJ
**App online:** `[COLE_AQUI_O_LINK_DO_STREAMLIT](https://declinio-pocos-9d4dz5ehujvj9y8nm6roq4.streamlit.app/)`
 
---
 
## O que o programa faz
 
1. Lê um ou mais CSVs de produção (inclusive os da ANP, com cabeçalho institucional).
2. Identifica sozinho qual coluna é o poço, a data e a produção de óleo (usando o **Gemini**, com plano B por palavras-chave).
3. Ajusta a curva de Arps (qi, Di, b) a partir do pico de produção.
4. Calcula o **limite econômico**: o mês em que o lucro mensal fica negativo, que é o mês de abandono.
5. Mostra reserva, VPL e gráfico, e exporta o resultado em Excel.
 
## Exemplos de uso
 
### Exemplo 1: variação do preço do barril
 
O mesmo poço, com a mesma curva de declínio, muda de destino conforme o preço do petróleo. Na barra lateral, altere **"Preço do óleo a partir de dez/2026"** e veja o mês de abandono e o VPL mudarem.
 
Teste com um poço sintético (declínio hiperbólico, custo operacional de US$ 50 mil/mês, royalties de 10%, desconto de 10% ao ano):
 
| Preço do barril | Mês de abandono | Abandono em | VPL (US$) |
|---|---|---|---|
| US$ 50 | 142 | 11/2016 | 0,61 milhão |
| US$ 70 | 175 | 08/2019 | 1,79 milhão |
| US$ 100 | 217 | 02/2023 | 3,99 milhões |
 
Quanto mais caro o barril, menor a vazão mínima que ainda dá lucro, então o poço produz por mais anos. A opção **"Usar Brent real mensal"** usa o preço histórico (série Brent do FRED, de 2000 a nov/2026) em vez de um preço fixo.
 
### Exemplo 2: Petrobras x Prio (mesmo poço, custos diferentes)
 
A Prio tem histórico de **custo operacional por barril menor** que o da Petrobras. Como o limite econômico é `q_lim = custo / (preço · (1 − royalties))`, um custo menor baixa a vazão mínima que ainda dá lucro, e o poço pode ser operado por mais tempo.
 
Para isolar esse efeito, analisamos **o mesmo poço** (mesma curva de Arps, mesmo preço do barril, mesmos royalties e mesma taxa de desconto) e mudamos só o **custo operacional** na barra lateral, como se cada operadora fosse operá-lo:
 
1. Carregue o CSV do poço e deixe as premissas fixas.
2. Rode com o custo operacional típico da Petrobras e anote mês de abandono, reserva e VPL.
3. Rode de novo com o custo típico da Prio e compare.
 
Exemplo com um poço sintético (preço do barril de US$ 70, royalties de 10%, desconto de 10% ao ano). Os custos abaixo são **hipotéticos**, só para ilustrar o efeito; troque pelos custos reais de cada operadora:
 
| | Petrobras (custo maior) | Prio (custo menor) |
|---|---|---|
| Custo operacional (US$/mês) | 70.000 | 40.000 |
| Limite econômico (bbl/mês) | 1.111 | 635 |
| Mês de abandono | 142 | 200 |
| Abandono em | 11/2016 | 09/2021 |
| Reserva (bbl) | 62.831 | 111.612 |
| VPL (US$) | 0,86 milhão | 2,42 milhões |
 
**Conclusão:** com o mesmo poço, o custo operacional menor adia o abandono em 58 meses (cerca de 5 anos) e aumenta a reserva recuperável. Isso mostra por que operadoras com estrutura de custo mais enxuta conseguem explorar campos maduros por mais tempo.
 
## Estrutura do código
 
O código é orientado a objetos, com quatro classes. Cada uma faz uma coisa só:
 
| Classe | Responsabilidade |
|---|---|
| `Poco` | Lê datas e vazões do DataFrame, converte para barris/mês, remove meses parados e guarda o histórico **a partir do pico**. |
| `AjusteArps` | Ajusta a curva hiperbólica `q(t) = qi / (1 + b·Di·t)^(1/b)` com `scipy.curve_fit`, calcula o R² e projeta a vazão futura. Quando o declínio fica abaixo de um mínimo (Dmin), muda para declínio exponencial. |
| `PrecoBarril` | Guarda o Brent mensal (FRED) e devolve o preço de cada mês. Depois do último mês com dado, usa o preço informado pelo usuário. |
| `AnaliseEconomica` | Combina a curva e os preços: calcula o lucro mensal, o mês de abandono (primeiro lucro negativo), a reserva e o VPL. |
 
```mermaid
classDiagram
    class Poco {
        +q_obs
        +meses
        +data_pico
        +data_fim
    }
    class AjusteArps {
        +qi
        +Di
        +b
        +r2
        +ajustar()
        +prever(t)
        +mes_abandono(q_lim)
    }
    class PrecoBarril {
        +tabela
        +precos_para(meses, preco_futuro)
    }
    class AnaliseEconomica {
        +preco
        +custo
        +royalties
        +mes_fim
        +reserva
        +vpl
        +calcular()
        +resumo()
    }
    AjusteArps --> Poco : usa o histórico
    AnaliseEconomica --> AjusteArps : usa a curva
    AnaliseEconomica --> PrecoBarril : Brent real (opcional)
```
 
Fluxo completo do app:
 
```mermaid
flowchart TD
    A[Upload do CSV] --> B[ler_csv]
    B --> C{Gemini disponível?}
    C -- sim --> D[identificar_colunas_llm]
    C -- não ou erro --> E[identificar_colunas_automatico]
    D --> F[Colunas: poço, data, óleo, unidade]
    E --> F
    F --> G[Usuário escolhe o poço]
    G --> H[Poco]
    H --> I[AjusteArps]
    I --> J[AnaliseEconomica]
    K[PrecoBarril] --> J
    J --> L[Métricas, gráfico e Excel]
```
 
## Como o Gemini é usado
 
### O problema
 
Cada CSV vem de um jeito: nomes de colunas diferentes, em português ou inglês, em outra ordem. O programa precisa saber qual coluna é o **poço**, qual é a **data** e qual é a **produção de óleo** (e se está em barris por dia ou por mês).
 
### O que o Gemini faz (e só isso)
 
A função `identificar_colunas_llm` envia ao modelo `gemini-2.5-flash` os nomes das colunas e as 4 primeiras linhas do CSV, e pede **apenas um JSON**:
 
```python
resp = client.models.generate_content(
    model="gemini-2.5-flash",
    contents=prompt,   # colunas + amostra + instrução de responder só JSON
    config={"response_mime_type": "application/json"},
)
r = json.loads(resp.text)
# ex.: {"coluna_poco": "Poço", "coluna_data": "Período",
#       "coluna_oleo": "Qo (bbl/mes)", "unidade": "mes"}
```
 
O código **valida** a resposta antes de usar: cada coluna indicada precisa existir de fato no CSV e a unidade precisa ser `dia` ou `mes`. Se algo falhar (resposta inválida, sem internet, sem chave), o programa cai no **plano B**, a função `identificar_colunas_automatico`, que procura palavras-chave nos nomes das colunas. Os cálculos de engenharia (Arps, limite econômico, VPL) **não usam IA**: são determinísticos, então o resultado é reproduzível.
 
### Por que o Gemini em vez de só regras fixas?
 
Regras fixas (`if "oleo" in coluna`) só funcionam para os nomes que o programador previu. O Gemini entende o **significado** da coluna e também olha os **valores** da amostra.
 
**Exemplo:** um CSV com as colunas `Poço, Data, Produção de Gás (Mm3/dia), Qo (bbl/mes)`.
 
| Método | Resultado |
|---|---|
| Palavras-chave | Escolhe `Produção de Gás`, porque o nome contém "prod" e aparece antes. A análise rodaria com o **gás** no lugar do óleo, sem aviso de erro. |
| Gemini | Escolhe `Qo (bbl/mes)`: reconhece "Qo" como vazão de óleo e "bbl" como barris, e indica a unidade `mes`. |
 
Outro caso: se nenhuma coluna tiver palavra-chave conhecida (como `Qo` sozinho), o plano B não acha nada e assume a primeira coluna do arquivo.
 
Por isso o desenho é **híbrido**: o Gemini dá flexibilidade para arquivos novos, e as regras fixas garantem que o app continue funcionando mesmo quando a IA falha. Além disso, o usuário pode conferir e corrigir as colunas no painel "Colunas detectadas automaticamente".
 
## Como rodar localmente
 
```bash
pip install -r requirements.txt
export GEMINI_API_KEY="sua_chave"     # opcional; sem ela o app usa o plano B
streamlit run app.py
```
 
## Fontes
 
- Preço do Brent: FRED, Federal Reserve Bank of St. Louis, série `MCOILBRENTEU`.
- Modelo de declínio: J. J. Arps (1945), curvas de declínio hiperbólico.
 
