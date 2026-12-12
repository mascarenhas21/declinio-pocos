import io, os, json, re
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from scipy.optimize import curve_fit
from preco_barril import PrecoBarril

# Streamlit Cloud: a chave do Gemini fica em Settings > Secrets (nunca no código)
try:
    if "GEMINI_API_KEY" in st.secrets:
        os.environ["GEMINI_API_KEY"] = st.secrets["GEMINI_API_KEY"]
except Exception:
    pass  # sem secrets: o app usa só o plano B (palavras-chave)

st.set_page_config(
    page_title="Declínio e Limite Econômico de Poços Marítimos - UFRJ",
    page_icon="🛢",
    layout="wide",
)


class Poco:
    """Guarda o histórico de produção a partir do pico."""

    def __init__(self, df, col_data, col_oleo, por_dia=True):
        d = pd.DataFrame({
            "data": pd.to_datetime(df[col_data], errors="coerce"),
            "q": pd.to_numeric(df[col_oleo], errors="coerce"),
        }).dropna().sort_values("data")
        if d.empty:
            raise ValueError("Não consegui ler datas e valores dessas colunas.")
        q = d["q"].values
        q_mes = q * d["data"].dt.days_in_month.values if por_dia else q
        q_mes = q_mes[q_mes > 0]  # tira meses parados
        if len(q_mes) < 6:
            raise ValueError("Poucos meses de produção para ajustar a curva.")
        i = q_mes.argmax()  # começa no pico
        self.q_obs = q_mes[i:]
        self.meses = np.arange(len(self.q_obs))
        self.data_pico = d["data"].iloc[i]  # guarda a data do pico
        self.data_fim = d["data"].iloc[-1]  # último mês dos dados (início da projeção)


class AjusteArps:
    """Ajusta a curva hiperbólica de Arps ao histórico."""
    DMIN = 0.005  # declínio mínimo mensal (~6% ao ano)

    def __init__(self, poco):
        self.poco = poco

    @staticmethod
    def curva(t, qi, Di, b):
        return qi / (1 + b * Di * t) ** (1 / b)

    def _definir_transicao(self):
        self.Dterm = min(self.DMIN, self.Di)
        self.t_troca = (self.Di / self.Dterm - 1) / (self.b * self.Di)
        self.q_troca = self.curva(self.t_troca, self.qi, self.Di, self.b)

    def ajustar(self):
        q, t = self.poco.q_obs, self.poco.meses
        p, _ = curve_fit(self.curva, t, q, p0=[q[0], 0.05, 0.5],
                         bounds=([0, 1e-4, 0.01], [2 * q.max(), 1, 0.8]))
        self.qi, self.Di, self.b = p
        self._definir_transicao()
        q_aj = self.prever(t)
        self.r2 = 1 - ((q - q_aj) ** 2).sum() / ((q - q.mean()) ** 2).sum()
        return self

    def prever(self, t):
        t = np.asarray(t, dtype=float)
        hip = self.curva(t, self.qi, self.Di, self.b)
        exp = self.q_troca * np.exp(-self.Dterm * (t - self.t_troca))
        return np.where(t <= self.t_troca, hip, exp)

    def mes_abandono(self, q_lim):
        if q_lim >= self.qi:
            return 0
        if q_lim >= self.q_troca:  # abandono ainda na fase hiperbólica
            return int(((self.qi / q_lim) ** self.b - 1) / (self.b * self.Di))
        return int(self.t_troca + np.log(self.q_troca / q_lim) / self.Dterm)


class AnaliseEconomica:
    """Limite econômico, reserva e VPL, com Brent real até o último mês disponível."""

    def __init__(self, ajuste, preco, custo, royalties, taxa_anual, brent=None):
        self.ajuste = ajuste
        self.preco, self.custo, self.royalties = preco, custo, royalties
        self.taxa_mensal = (1 + taxa_anual) ** (1 / 12) - 1
        self.brent = brent  # objeto PrecoBarril, ou None para preço fixo
        self.q_lim = custo / (preco * (1 - royalties))  # limite com o preço ajustado

    def calcular(self):
        p = self.ajuste.poco
        hoje = len(p.q_obs)
        LIMITE_MESES = 360  # no máximo 30 anos de projeção a partir do fim dos dados
        t_all = np.arange(hoje, hoje + LIMITE_MESES + 1)
        q_all = self.ajuste.prever(t_all)
        meses = pd.period_range(p.data_fim.to_period("M") + 1,
                                periods=len(t_all), freq="M")

        if self.brent is None:
            preco_all = np.full(len(t_all), self.preco)
            real_all = np.zeros(len(t_all), dtype=bool)
        else:
            preco_all, real_all = self.brent.precos_para(meses, self.preco)

        lucro_all = q_all * preco_all * (1 - self.royalties) - self.custo
        self.t_all = t_all
        self.q_lim_all = self.custo / (preco_all * (1 - self.royalties))

        # abandono: primeiro mês em que o lucro fica negativo
        neg = np.where(lucro_all < 0)[0]
        n_ok = int(neg[0]) if len(neg) else len(t_all)
        self.motivo = "lucro" if len(neg) else "horizonte"
        self.data_ultimo_dado = p.data_fim
        t, q, lucro = t_all[:n_ok], q_all[:n_ok], lucro_all[:n_ok]
        desc = lucro / (1 + self.taxa_mensal) ** (t - hoje)

        self.mes_fim = int(t[-1]) if n_ok else hoje - 1
        self.data_abandono = meses[n_ok - 1].to_timestamp() if n_ok else p.data_fim
        self.previsao = pd.DataFrame({
            "mes": t,
            "data": meses[:n_ok].to_timestamp(),
            "vazao_bbl_mes": q,
            "preco_usd": preco_all[:n_ok],
            "origem_preco": np.where(real_all[:n_ok], "real", "ajustado"),
            "lucro_US$": lucro,
            "lucro_descontado_US$": desc,
        })
        self.reserva = float(q.sum())
        self.vpl = float(desc.sum())
        return self

    def resumo(self):
        a = self.ajuste
        return pd.DataFrame({
            "parametro": ["qi", "Di", "b", "R2", "limite_economico_bbl_mes",
                          "mes_abandono", "data_abandono", "reserva_bbl", "VPL_US$"],
            "valor": [a.qi, a.Di, a.b, a.r2, self.q_lim,
                      self.mes_fim, self.data_abandono.strftime("%m/%Y"),
                      self.reserva, self.vpl]})


def normalizar_string(s):
    """Remove espaços, caracteres invisíveis, BOM e padroniza para minúsculas."""
    s = str(s).replace("\ufeff", "").strip()
    s = re.sub(r'\s+', ' ', s)
    return s.lower()


def identificar_colunas_automatico(cols):
    """Identifica de forma robusta as colunas do padrão ANP ou similar."""
    sug_data, sug_oleo, sug_unidade, sug_poco = cols[0], cols[0], "dia", cols[0]
    cleaned_cols = [normalizar_string(c) for c in cols]

    # Prioridades para Poço
    for c_orig, c_clean in zip(cols, cleaned_cols):
        if "nome poço" in c_clean or "nome poco" in c_clean or "poco" == c_clean or "poço" == c_clean:
            sug_poco = c_orig
            break
    else:
        for c_orig, c_clean in zip(cols, cleaned_cols):
            if any(term in c_clean for term in ["poço", "poco", "well", "identificator", "código", "codigo"]):
                sug_poco = c_orig
                break

    # Prioridades para Data
    for c_orig, c_clean in zip(cols, cleaned_cols):
        if "período" in c_clean or "periodo" in c_clean or "data" in c_clean or "date" in c_clean:
            sug_data = c_orig
            break

    # Prioridades para Produção de Óleo
    for c_orig, c_clean in zip(cols, cleaned_cols):
        if "óleo (bbl/dia)" in c_clean or "oleo (bbl/dia)" in c_clean or "petroleo (bbl/dia)" in c_clean:
            sug_oleo = c_orig
            sug_unidade = "dia"
            break
    else:
        for c_orig, c_clean in zip(cols, cleaned_cols):
            if any(term in c_clean for term in ["óleo", "oleo", "oil", "petróleo", "petroleo", "vazao", "vazão", "prod"]):
                sug_oleo = c_orig
                if "dia" in c_clean:
                    sug_unidade = "dia"
                elif "mes" in c_clean or "mês" in c_clean:
                    sug_unidade = "mes"
                break

    return {
        "coluna_data": sug_data,
        "coluna_oleo": sug_oleo,
        "coluna_poco": sug_poco,
        "unidade": sug_unidade
    }


def identificar_colunas_llm(df, cols):
    """Pede ao Gemini para identificar as colunas; se falhar, usa as palavras-chave."""
    try:
        from google import genai
        client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        amostra = df.head(4).to_csv(index=False)
        prompt = (
            "Abaixo está o início de um CSV de produção de petróleo "
            "(as colunas podem estar em qualquer ordem).\n"
            f"Colunas: {cols}\n\nAmostra:\n{amostra}\n\n"
            "Responda APENAS com um JSON com as chaves: "
            "coluna_poco (identificador do poço), coluna_data (data ou período), "
            "coluna_oleo (produção de óleo), unidade ('dia' ou 'mes'). "
            "Os valores das colunas devem ser EXATAMENTE um dos nomes listados acima."
        )
        resp = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
            config={"response_mime_type": "application/json"},
        )
        r = json.loads(resp.text)
        if (all(r.get(k) in cols for k in ["coluna_poco", "coluna_data", "coluna_oleo"])
                and r.get("unidade") in ("dia", "mes")):
            return r
    except Exception:
        pass
    return identificar_colunas_automatico(cols)  # plano B


def grafico(ajuste, analise):
    p = ajuste.poco
    t = np.arange(0, max(analise.mes_fim, len(p.meses)) + 1)
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=p.meses, y=p.q_obs, mode="markers", name="Histórico"))
    fig.add_trace(go.Scatter(x=t, y=ajuste.prever(t), mode="lines",
                             name="Curva ajustada", line=dict(dash="dash")))
    # limite econômico: agora é uma curva, porque muda com o preço de cada mês
    mask = analise.t_all <= t.max()
    fig.add_trace(go.Scatter(x=analise.t_all[mask], y=analise.q_lim_all[mask],
                             mode="lines", name="limite econômico",
                             line=dict(dash="dot")))
    fig.update_layout(xaxis_title="mês desde o pico", yaxis_title="vazão (barris/mês)")
    return fig


def aviso_temporario(texto, segundos=5):
    """Mostra um aviso no canto superior direito que some sozinho após alguns segundos."""
    st.markdown(f"""
    <style>
    @keyframes some {{
        0%, 86% {{ opacity: 1; }}
        100% {{ opacity: 0; visibility: hidden; }}
    }}
    .aviso-temp {{
        position: fixed; top: 70px; right: 20px; z-index: 999999;
        background: #e8f1fb; color: #0b3d6e;
        border: 1px solid #b6d4f2; border-radius: 8px;
        padding: 10px 16px; font-size: 14px;
        box-shadow: 0 2px 8px rgba(0,0,0,.15);
        pointer-events: none;
        animation: some {segundos + 0.5}s forwards;
    }}
    </style>
    <div class="aviso-temp">ℹ {texto}</div>
    """, unsafe_allow_html=True)


def ler_csv(conteudo_bytes, pular_configurado, decimal, milhar):
    """Lê um CSV (inclusive os da ANP com cabeçalho institucional) e devolve um DataFrame."""
    pular = pular_configurado
    try:
        linhas_teste = conteudo_bytes.decode("utf-8-sig", errors="ignore").splitlines()[:5]
        for idx, linha in enumerate(linhas_teste):
            if "estado" in linha.lower() and "bacia" in linha.lower():
                pular = idx
                aviso_temporario(f"Cabeçalho institucional detectado! Pulando {pular} linhas automaticamente.")
                break
    except Exception:
        pass

    for separador in [";", ","]:
        try:
            df_temp = pd.read_csv(
                io.BytesIO(conteudo_bytes), sep=separador, decimal=decimal,
                thousands=milhar, encoding="utf-8-sig", skiprows=pular
            )
            df_temp = df_temp.loc[:, ~df_temp.columns.str.contains('^Unnamed|^\\s*$')]
            if df_temp.shape[1] > 1:
                return df_temp
        except Exception:
            continue

    try:
        df_temp = pd.read_csv(
            io.BytesIO(conteudo_bytes), sep=None, engine="python", decimal=decimal,
            thousands=milhar, encoding="utf-8-sig", skiprows=pular
        )
        return df_temp.loc[:, ~df_temp.columns.str.contains('^Unnamed|^\\s*$')]
    except Exception:
        return None


@st.cache_data(show_spinner=False)
def meses_apos_pico(df, col_poco, col_data, col_oleo, por_dia):
    """Meses de cada poço a partir do pico (o trecho que realmente entra no ajuste)."""
    resultados = {}
    for nome, g in df.groupby(col_poco):
        try:
            resultados[nome] = len(Poco(g, col_data, col_oleo, por_dia=por_dia).q_obs)
        except Exception:
            resultados[nome] = 0
    return pd.Series(resultados, dtype=int)


@st.cache_data(show_spinner=False)
def ranking_r2(df, col_poco, col_data, col_oleo, por_dia, min_meses=24):
    """Ajusta Arps em cada poço e devolve o R² de cada um, do melhor para o pior."""
    resultados = {}
    for nome, g in df.groupby(col_poco):
        try:
            p = Poco(g, col_data, col_oleo, por_dia=por_dia)
            if len(p.q_obs) < min_meses:
                continue
            resultados[nome] = AjusteArps(p).ajustar().r2
        except Exception:
            continue
    return pd.Series(resultados, dtype=float).sort_values(ascending=False)


# ---------------- interface ----------------
st.title("Análise de declínio e limite econômico de poço")

st.sidebar.header("Premissas econômicas")
preco = st.sidebar.number_input("Preço do óleo a partir de dez/2026 (US$/bbl)",
                                value=70.0, min_value=1.0)
usar_brent = st.sidebar.checkbox("Usar Brent real mensal até nov/2026", value=True)
custo = st.sidebar.number_input("Custo operacional (US$/mês)", value=1_000_000.0,
                                min_value=1.0, step=50_000.0)
royalties = st.sidebar.number_input("Royalties (fração)", value=0.10,
                                    min_value=0.0, max_value=0.99)
taxa = st.sidebar.number_input("Taxa de desconto (ao ano)", value=0.10, min_value=0.0)

st.sidebar.header("Formato do arquivo")
formato = st.sidebar.radio("Números", ["Brasileiro (3.289,35)", "Internacional (3,289.35)"])
pular_configurado = st.sidebar.number_input("Linhas de título a pular (ajuste manual se necessário)",
                                            min_value=0, max_value=50, value=0)
decimal, milhar = (",", ".") if formato.startswith("Brasileiro") else (".", ",")

st.sidebar.markdown("---")
st.sidebar.info(
    "**Desenvolvido por:**\n\n"
    "**Thiago Mascarenhas**\n\n"
    "**Luana Solano**\n\n"
    "Alunos de Engenharia de Petróleo\n\n"
    "*Universidade Federal do Rio de Janeiro - UFRJ*"
)

arquivos = st.file_uploader("Faça o upload de um ou mais CSVs (ex.: um por ano)",
                            type=["csv"], accept_multiple_files=True)

if arquivos:
    dfs = []
    for arq in arquivos:
        d = ler_csv(arq.getvalue(), pular_configurado, decimal, milhar)
        if d is None:
            st.warning(f"Não consegui ler o arquivo {arq.name}; ele foi ignorado.")
            continue
        d.columns = [str(c).replace("\ufeff", "").strip() for c in d.columns]
        dfs.append(d)

    if not dfs:
        st.error("Nenhum dos arquivos pôde ser lido.")
        st.stop()

    df_completo = pd.concat(dfs, ignore_index=True).drop_duplicates()
    st.success(f"{len(dfs)} arquivo(s) carregado(s): {len(df_completo)} linhas no total.")

    if df_completo is not None and df_completo.shape[1] > 1:
        cols = [str(c).replace("\ufeff", "").strip() for c in df_completo.columns]
        df_completo.columns = cols

        # Identificação inicial sugerida
        sug = identificar_colunas_llm(df_completo, cols)
        i_poco = cols.index(sug["coluna_poco"]) if sug["coluna_poco"] in cols else 0
        i_data = cols.index(sug["coluna_data"]) if sug["coluna_data"] in cols else 0
        i_oleo = cols.index(sug["coluna_oleo"]) if sug["coluna_oleo"] in cols else 0

        with st.expander("⚙️ Colunas detectadas automaticamente (clique para ajustar)"):
            col_1, col_2, col_3 = st.columns(3)
            col_poco = col_1.selectbox("Coluna identificadora do Poço", cols, index=i_poco)
            col_data = col_2.selectbox("Coluna de data/período", cols, index=i_data)
            col_oleo = col_3.selectbox("Coluna de volume de óleo", cols, index=i_oleo)
            unidade = st.radio("Unidade da produção", ["dia", "mes"],
                               index=(1 if sug.get("unidade") == "mes" else 0), horizontal=True)
        st.caption(f"Colunas detectadas: poço = {col_poco} | data = {col_data} | óleo = {col_oleo} | unidade = {unidade}")

        # Limpa também as linhas na coluna do nome do poço e remove registros de cabeçalhos de tabela repetidos
        df_completo[col_poco] = df_completo[col_poco].astype(str).str.replace("\ufeff", "").str.strip()
        df_completo = df_completo[~df_completo[col_poco].isin(["ANP", "Nome Poço", ""])]

        st.subheader("Seleção do Poço para Análise")
        f1, f2 = st.columns(2)
        with f1:
            ordem = st.selectbox("Ordenar poços por", [
                "Mais meses após o pico (histórico mais longo)",
                "Menos meses após o pico",
                "Maior produção total de óleo",
                "Melhor ajuste (maior R²)",
                "Nome (A–Z)",
            ])
        with f2:
            min_meses = st.number_input("Mínimo de meses após o pico", min_value=1, value=1, step=1)

        oleo_num = pd.to_numeric(df_completo[col_oleo], errors="coerce")
        resumo_pocos = pd.DataFrame({
            "meses": meses_apos_pico(df_completo, col_poco, col_data, col_oleo, unidade == "dia"),
            "oleo": oleo_num.groupby(df_completo[col_poco]).sum(),
        })
        resumo_pocos = resumo_pocos[resumo_pocos["meses"] >= min_meses]
        if resumo_pocos.empty:
            st.warning("Nenhum poço atende ao mínimo de meses escolhido. Reduza o valor do filtro.")
            st.stop()

        if ordem.startswith("Mais"):
            resumo_pocos = resumo_pocos.sort_values(["meses", "oleo"], ascending=[False, False])
        elif ordem.startswith("Menos"):
            resumo_pocos = resumo_pocos.sort_values(["meses", "oleo"], ascending=[True, False])
        elif ordem.startswith("Maior"):
            resumo_pocos = resumo_pocos.sort_values("oleo", ascending=False)
        elif ordem.startswith("Melhor"):
            with st.spinner("Ajustando a curva de cada poço..."):
                r2s = ranking_r2(df_completo, col_poco, col_data, col_oleo, unidade == "dia")
            resumo_pocos = resumo_pocos.loc[resumo_pocos.index.isin(r2s.index)].copy()
            if resumo_pocos.empty:
                st.warning("Nenhum poço tem meses suficientes após o pico para ranquear.")
                st.stop()
            resumo_pocos["r2"] = r2s
            resumo_pocos = resumo_pocos.sort_values("r2", ascending=False)
        else:
            resumo_pocos = resumo_pocos.sort_index()

        poco_selecionado = st.selectbox(
            "Selecione qual poço deseja analisar:",
            resumo_pocos.index.tolist(),
            format_func=lambda p: f"{p} ({int(resumo_pocos.loc[p, 'meses'])} meses após o pico"
                                  + (f", R² {resumo_pocos.loc[p, 'r2']:.2f}" if "r2" in resumo_pocos else "") + ")",
        )

        # Filtra os dados apenas para o poço escolhido
        df = df_completo[df_completo[col_poco] == poco_selecionado].copy()
        st.write(f"Visualizando amostra dos dados para o poço selecionado: **{poco_selecionado}** ({len(df)} registros)")
        st.dataframe(df.head())

        try:
            poco = Poco(df, col_data, col_oleo, por_dia=(unidade == "dia"))
            ajuste = AjusteArps(poco).ajustar()
            brent = PrecoBarril() if usar_brent else None
            analise = AnaliseEconomica(ajuste, preco, custo, royalties, taxa, brent).calcular()
        except Exception as e:
            st.error(f"Não consegui analisar este poço com as colunas selecionadas: {e}")
            st.stop()

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Mês de abandono", f"{analise.mes_fim} ({analise.data_abandono.strftime('%m/%Y')})")
        c2.metric("Último mês com dados", analise.data_ultimo_dado.strftime('%m/%Y'))
        c3.metric("Reserva (bbl)", f"{analise.reserva:,.0f}")
        c4.metric("VPL (US$)", f"{analise.vpl:,.0f}")

        motivo_txt = ("o lucro mensal fica negativo" if analise.motivo == "lucro"
                      else "foi atingido o horizonte máximo de 30 anos (o poço ainda daria lucro)")
        st.caption(f"Motivo do abandono: {motivo_txt}.")
        if analise.data_abandono < pd.Timestamp.today():
            st.info(f"Esse mês de abandono já passou. É uma simulação feita a partir do último "
                    f"dado do poço ({analise.data_ultimo_dado.strftime('%m/%Y')}): considerando só "
                    f"o que se sabia até lá, o poço teria sido abandonado em "
                    f"{analise.data_abandono.strftime('%m/%Y')}.")

        origem = analise.previsao["origem_preco"].value_counts()
        st.caption(f"Preço na projeção: {origem.get('real', 0)} meses com Brent real "
                   f"e {origem.get('ajustado', 0)} meses com o preço ajustado.")

        st.write(f"qi = {ajuste.qi:,.0f} | Di = {ajuste.Di:.4f} | "
                 f"b = {ajuste.b:.3f} | R² = {ajuste.r2:.3f}")

        if len(poco.q_obs) < 24:
            st.warning("Poucos meses de histórico: a projeção é pouco confiável.")
        if ajuste.r2 < 0.7:
            st.warning(f"Ajuste fraco (R² = {ajuste.r2:.2f}): a curva de Arps não representa bem este poço.")
        if ajuste.b > 0.75:
            st.warning("b próximo do limite: a cauda da curva pode superestimar reservas e VPL.")

        if analise.vpl > 0:
            st.success(f"Vale a pena operar até o mês {analise.mes_fim} ({analise.data_abandono.strftime('%m/%Y')}).")
        else:
            st.warning("Não vale a pena continuar operando.")

        st.plotly_chart(grafico(ajuste, analise))

        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as xw:
            analise.resumo().to_excel(xw, sheet_name="Resumo", index=False)
            analise.previsao.to_excel(xw, sheet_name="Previsão", index=False)
        st.download_button(f"Baixar resultado de {poco_selecionado} (Excel)", buf.getvalue(),
                           file_name=f"analise_{poco_selecionado}.xlsx")
    else:
        st.warning("O arquivo CSV carregado não possui dados compatíveis no formato selecionado.")

st.markdown("---")
st.caption("Thiago Mascarenhas e Luana Solano • Alunos de Engenharia de Petróleo • UFRJ")
