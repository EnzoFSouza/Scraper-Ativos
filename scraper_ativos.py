"""
Scraper de ativos (ações e FIIs) via StatusInvest.
Responsabilidade deste script: SOMENTE coleta + persistência local + análise via Gemini + Telegram.
A parte de RAG (notícias + busca semântica) fica no Colab — ver notebook rag_colab.ipynb.
"""

from bs4 import BeautifulSoup
import requests
import pandas as pd
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from google import genai
from dotenv import load_dotenv
import os

load_dotenv()

api_key = os.getenv("GEMINI_API_KEY")
token = os.getenv("TOKEN")
chat_id = os.getenv("CHAT_ID")

# ==================================================
# CONFIG DE PASTAS / ARQUIVOS
# ==================================================

DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)

ATIVOS_LATEST_CSV = DATA_DIR / "ativos_latest.csv"          # snapshot mais recente (1 linha por ticker)
ATIVOS_HISTORICO_CSV = DATA_DIR / "ativos_historico.csv"     # acumula todas as coletas, com data_coleta
PROVENTOS_CSV = DATA_DIR / "historico_proventos.csv"         # histórico de proventos (já é histórico por natureza)


def send_telegram(message):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = {"chat_id": chat_id, "text": message}
    requests.post(url, data=data)


# O SDK busca automaticamente a variável de ambiente GEMINI_API_KEY
client = genai.Client()

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "Accept-Language": "pt-BR,pt;q=0.9",
}

INDICADORES = {
    "preco_atual": "Valor atual do ativo",
    "min_52_semanas": "Valor mínimo das últimas 52 semanas",
    "max_52_semanas": "Valor máximo das últimas 52 semanas",
    "dividend_yield": "Dividend Yield com base nos últimos 12 meses",
    "valorizacao_12m": "Valorização no preço do ativo com base nos últimos 12 meses",
}


def limpar_numero(valor):
    if valor is None:
        return None

    valor = valor.strip()
    valor = valor.replace("%", "")
    valor = valor.replace("R$", "")
    valor = valor.strip()
    valor = valor.replace(".", "").replace(",", ".")

    try:
        return float(valor)
    except ValueError:
        return None


def obter_indicador(soup, titulo):
    div = soup.find("div", {"title": titulo})
    if not div:
        return None

    strong = div.find("strong", class_="value")
    if not strong:
        return None

    return limpar_numero(strong.text)


def obter_ultimo_dividendo(soup):
    dados_dividendo = {}
    blocos = soup.find_all("div", class_="info")
    bloco_dividendo = None

    for bloco in blocos:
        texto = bloco.get_text(" ", strip=True).lower()
        if "data pagamento" in texto and "data base" in texto:
            bloco_dividendo = bloco
            break

    if not bloco_dividendo:
        return dados_dividendo

    topo = bloco_dividendo.find("div", class_="d-flex align-items-center")
    if topo:
        strong = topo.find("strong")
        if strong:
            dados_dividendo["ultimo_dividendo"] = limpar_numero(strong.text)

    sub_infos = bloco_dividendo.find_all("div", class_="sub-info")
    for sub in sub_infos:
        titulo = sub.find("small")
        valor = sub.find("b")
        if not titulo or not valor:
            continue

        titulo = titulo.text.strip().lower()
        valor = valor.text.strip()

        if "rendimento" in titulo:
            dados_dividendo["rendimento_dividendo"] = limpar_numero(valor)
        elif "cotação base" in titulo:
            dados_dividendo["cotacao_base_dividendo"] = limpar_numero(valor)
        elif "data base" in titulo:
            dados_dividendo["data_base"] = valor
        elif "data pagamento" in titulo:
            dados_dividendo["data_pagamento"] = valor

    return dados_dividendo


def obter_resumo_dividendos_acoes(soup):
    dados = {}

    div_ano_passado = soup.find(
        "div", {"title": "Soma dos proventos distribuídos ano passado"}
    )
    if div_ano_passado:
        valor = div_ano_passado.find("strong", class_="value")
        if valor:
            dados["dividendos_ano_passado"] = limpar_numero(valor.text)

    div_ano_atual = soup.find(
        "div", {"title": "Soma dos proventos distribuídos este ano"}
    )
    if div_ano_atual:
        valor = div_ano_atual.find("strong", class_="value")
        if valor:
            dados["dividendos_ano_atual"] = limpar_numero(valor.text)

    return dados


def obter_historico_proventos(soup, ticker):
    historico = []
    tbody = soup.find("tbody")
    if not tbody:
        return historico

    linhas = tbody.find_all("tr")
    for linha in linhas:
        colunas = linha.find_all("td")
        if len(colunas) < 4:
            continue

        tipo = colunas[0].text.strip()
        data_com = colunas[1].text.strip()
        data_pagamento = colunas[2].text.strip()
        valor = limpar_numero(colunas[3].text.strip())

        historico.append(
            {
                "ticker": ticker.upper(),
                "tipo_provento": tipo,
                "data_com": data_com,
                "data_pagamento": data_pagamento,
                "valor": valor,
            }
        )

    return historico


def montar_url(ativo):
    return f"https://statusinvest.com.br/{ativo['tipo']}/{ativo['ticker']}"


def obter_dados_ativo(session, ativo, timestamp_coleta):
    url = montar_url(ativo)
    response = session.get(url, headers=HEADERS)

    if response.status_code != 200:
        print(f"Erro ao acessar {url}")
        return None, []

    soup = BeautifulSoup(response.text, "html.parser")

    # Metadados da coleta — pensando já no que o RAG vai precisar pra filtrar/cruzar depois
    dados = {
        "ticker": ativo["ticker"].upper(),
        "tipo": ativo["tipo"],
        "setor": ativo.get("setor"),          # opcional, pode preencher no ativos.json
        "data_coleta": timestamp_coleta,
        "fonte": "statusinvest",
    }

    for chave, titulo in INDICADORES.items():
        dados[chave] = obter_indicador(soup, titulo)

    if ativo["tipo"] == "acoes":
        dados_dividendos = obter_resumo_dividendos_acoes(soup)
    else:
        dados_dividendos = obter_ultimo_dividendo(soup)

    dados.update(dados_dividendos)

    historico_proventos = obter_historico_proventos(soup, ativo["ticker"])

    return dados, historico_proventos


def gerar_prompt(dados, historico_proventos):
    tipo = dados["tipo"]

    prompt = f"""Você é um analista financeiro brasileiro.
    IMPORTANTE:
    Utilize apenas os dados fornecidos.
    Não invente informações.

    Ativo: {dados['ticker']}
    Tipo: {tipo}
    Dados atuais (coletados em {dados.get('data_coleta')}):
    Preço atual: R$ {dados.get('preco_atual')}
    Mínima 52 semanas: R$ {dados.get('min_52_semanas')}
    Máxima 52 semanas: R$ {dados.get('max_52_semanas')}
    Dividend Yield: {dados.get('dividend_yield')}%
    Valorização 12 meses: {dados.get('valorizacao_12m')}%"""

    if tipo == "acoes":
        prompt += f"""\nDividendos distribuídos:
        Ano passado: R$ {dados.get('dividendos_ano_passado')}
        Ano atual: R$ {dados.get('dividendos_ano_atual')}"""
    else:
        prompt += "\nÚltimos dividendos:\n"
        ultimos = historico_proventos[:5]
        for prov in ultimos:
            prompt += f"""Tipo:{prov['tipo_provento']}
            Data COM: {prov['data_com']}
            Pagamento: {prov['data_pagamento']}
            Valor: R$ {prov['valor']}"""

    prompt += """\n
    Faça uma análise resumida contendo:
    - visão geral
    - pontos positivos
    - riscos
    - conclusão

    Caso não tenha informação suficiente, deixe isso explícito."""

    return prompt


def analisar_ativo_llm(dados, historico_proventos):
    prompt = gerar_prompt(dados, historico_proventos)
    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
    )
    return response.text


def salvar_dados(todos_dados, todos_proventos):
    """
    Salva:
    - snapshot mais recente (sobrescreve) -> fácil de subir pro Colab sempre com o estado atual
    - histórico acumulado (append) -> permite análise de série temporal depois, e cruzar com notícias por data
    - proventos (append, evitando duplicatas exatas)
    """
    df_novo = pd.DataFrame(todos_dados)

    # Snapshot mais recente
    df_novo.to_csv(ATIVOS_LATEST_CSV, index=False)

    # Histórico acumulado
    if ATIVOS_HISTORICO_CSV.exists():
        df_historico = pd.read_csv(ATIVOS_HISTORICO_CSV)
        df_historico = pd.concat([df_historico, df_novo], ignore_index=True)
    else:
        df_historico = df_novo

    df_historico.to_csv(ATIVOS_HISTORICO_CSV, index=False)

    # Proventos: concatena e remove duplicatas exatas
    df_prov_novo = pd.DataFrame(todos_proventos)
    if PROVENTOS_CSV.exists():
        df_prov_antigo = pd.read_csv(PROVENTOS_CSV)
        df_prov = pd.concat([df_prov_antigo, df_prov_novo], ignore_index=True)
        df_prov = df_prov.drop_duplicates()
    else:
        df_prov = df_prov_novo

    df_prov.to_csv(PROVENTOS_CSV, index=False)

    print(f"\nSalvo: {ATIVOS_LATEST_CSV}, {ATIVOS_HISTORICO_CSV}, {PROVENTOS_CSV}")


def main():
    with open("ativos.json", "r", encoding="utf-8") as f:
        ativos = json.load(f)

    todos_dados = []
    todos_proventos = []

    session = requests.Session()
    timestamp_coleta = datetime.now(timezone.utc).isoformat(timespec="seconds")

    ultimo_dado = None
    ultimo_historico = []

    for ativo in ativos:
        ticker = ativo["ticker"].upper()
        print(f"Coletando {ticker}...")

        try:
            dados, historico = obter_dados_ativo(session, ativo, timestamp_coleta)
            if dados:
                todos_dados.append(dados)
                todos_proventos.extend(historico)
                ultimo_dado = dados
                ultimo_historico = historico
        except Exception as e:
            print(f"Erro em {ticker}: {e}")

        time.sleep(2)  # evita bloqueio/rate limit

    salvar_dados(todos_dados, todos_proventos)

    if ultimo_dado:
        analise = analisar_ativo_llm(ultimo_dado, ultimo_historico)
        send_telegram(analise)
        print(analise)


if __name__ == "__main__":
    main()