"""
Cadastro manual de notícias para enriquecer o RAG.

Uso:
    python cadastrar_noticia.py

Salva em data/noticias.json, no formato:
[
    {
        "id": "gare11_001",
        "ticker": "GARE11",
        "fonte": "InfoMoney",
        "data": "2026-06-20",
        "texto": "..."
    },
    ...
]

Esse arquivo deve ser enviado ao Colab pra indexar no vector store.
"""

import json
from pathlib import Path
from datetime import date

DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)
NOTICIAS_JSON = DATA_DIR / "noticias.json"


def carregar_noticias():
    if NOTICIAS_JSON.exists():
        with open(NOTICIAS_JSON, "r", encoding="utf-8") as f:
            return json.load(f)
    return []


def salvar_noticias(noticias):
    with open(NOTICIAS_JSON, "w", encoding="utf-8") as f:
        json.dump(noticias, f, ensure_ascii=False, indent=2)


def gerar_id(ticker, noticias):
    ticker = ticker.lower()
    existentes = [n for n in noticias if n["ticker"].lower() == ticker]
    proximo_numero = len(existentes) + 1
    return f"{ticker}_{proximo_numero:03d}"


def cadastrar_noticia_interativo():
    noticias = carregar_noticias()

    print("=== Cadastro de notícia ===")
    ticker = input("Ticker (ex: GARE11): ").strip().upper()
    fonte = input("Fonte (ex: InfoMoney, Valor, Status Invest): ").strip()
    data_str = input(f"Data da notícia (YYYY-MM-DD) [enter = hoje, {date.today()}]: ").strip()
    data_noticia = data_str if data_str else str(date.today())

    print("Cole o texto da notícia (finalize com uma linha vazia):")
    linhas = []
    while True:
        linha = input()
        if linha == "":
            break
        linhas.append(linha)
    texto = "\n".join(linhas).strip()

    if not texto:
        print("Texto vazio, notícia não foi salva.")
        return

    nova_noticia = {
        "id": gerar_id(ticker, noticias),
        "ticker": ticker,
        "fonte": fonte,
        "data": data_noticia,
        "texto": texto,
    }

    noticias.append(nova_noticia)
    salvar_noticias(noticias)

    print(f"\nNotícia salva: {nova_noticia['id']} ({len(noticias)} notícias no total em {NOTICIAS_JSON})")


def cadastrar_noticia_programatico(ticker, fonte, data_noticia, texto):
    """Versão sem input(), útil se quiser chamar de um script ou notebook."""
    noticias = carregar_noticias()

    nova_noticia = {
        "id": gerar_id(ticker, noticias),
        "ticker": ticker.upper(),
        "fonte": fonte,
        "data": data_noticia,
        "texto": texto.strip(),
    }

    noticias.append(nova_noticia)
    salvar_noticias(noticias)
    return nova_noticia


if __name__ == "__main__":
    while True:
        cadastrar_noticia_interativo()
        outra = input("\nCadastrar outra notícia? (s/n): ").strip().lower()
        if outra != "s":
            break

    print(f"\nTotal salvo em {NOTICIAS_JSON}.")