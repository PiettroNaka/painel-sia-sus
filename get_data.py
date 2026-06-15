"""
get_data.py
===========
ROBÔ DE EXTRAÇÃO — Produção Ambulatorial (SIA/SUS), por local de atendimento.

Navega pelo formulário do TabNet/DATASUS com Selenium e baixa, para cada mês
do período e para cada conteúdo (Qtd. aprovada e Valor aprovado), um CSV
separado por ";" com:

    Linha   : Município
    Coluna  : Subgrupo proced.
    Linhas zeradas: exibidas

Arquivos brutos gravados em data/raw/:
    qtd_aprovada_AAAAMM.csv
    valor_aprovado_AAAAMM.csv

Inspirado em github.com/marleyabe/tabnet-web-scraping, porém selecionando
opções por TEXTO VISÍVEL (mais robusto que usar a posição fixa da <option>).

Pré-requisitos: pip install selenium pandas  +  Google Chrome instalado.
(Selenium 4 baixa o ChromeDriver automaticamente.)

Uso:
    python get_data.py                 # baixa tudo (25 meses x 2 conteúdos)
    python get_data.py --headless      # sem janela do navegador
    python get_data.py --teste 2       # só os 2 primeiros meses (debug)
"""

import os
import re
import time
import argparse
import unicodedata
import ssl
import urllib.request
import urllib.error

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait, Select
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException

import config

TIMEOUT = 60
MAX_RETRIES = 3


def _ssl_context():
    """Contexto TLS com verificação ativa, usando o CA bundle do certifi
    quando disponível (o do sistema Windows às vezes não valida o DATASUS)."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def _norm(txt: str) -> str:
    txt = unicodedata.normalize("NFKD", txt or "")
    txt = "".join(c for c in txt if not unicodedata.combining(c))
    return txt.strip().lower()


def slug(texto: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", _norm(texto)).strip("_")


def _alnum(txt: str) -> str:
    """Normaliza e remove tudo que não for alfanumérico (ignora '.', espaço, etc.)."""
    return re.sub(r"[^a-z0-9]", "", _norm(txt))


def selecionar_por_texto(select_el, alvo: str) -> bool:
    sel = Select(select_el)
    alvo_n, alvo_a = _norm(alvo), _alnum(alvo)
    for opt in sel.options:                      # casamento exato
        if _norm(opt.text) == alvo_n:
            sel.select_by_visible_text(opt.text)
            return True
    for opt in sel.options:                      # exato ignorando pontuação/espaço
        if _alnum(opt.text) == alvo_a:
            sel.select_by_visible_text(opt.text)
            return True
    for opt in sel.options:                      # casamento parcial (alfanumérico)
        if alvo_a in _alnum(opt.text):
            sel.select_by_visible_text(opt.text)
            return True
    return False


def selecionar_periodo(select_el, ano: int, mes: int) -> bool:
    sel = Select(select_el)
    mes_pt, ano_s = _norm(config.MESES_PT[mes]), str(ano)
    for opt in sel.options:
        t = _norm(opt.text)
        if ano_s in t and mes_pt in t:
            sel.select_by_visible_text(opt.text)
            return True
    return False


def criar_driver(headless: bool):
    options = Options()
    if headless:
        options.add_argument("--headless=new")
    for arg in ("--window-size=1400,1000", "--disable-gpu",
                "--no-sandbox", "--disable-dev-shm-usage"):
        options.add_argument(arg)
    options.add_experimental_option("excludeSwitches", ["enable-logging"])
    return webdriver.Chrome(options=options)


def extrair_um(driver, conteudo: str, ano: int, mes: int) -> str:
    """Configura o formulário e devolve o texto do <pre> (CSV ';')."""
    driver.get(config.TABNET["url"])
    WebDriverWait(driver, TIMEOUT).until(
        EC.presence_of_element_located((By.NAME, "Linha")))

    if not selecionar_por_texto(driver.find_element(By.NAME, "Linha"),
                                config.TABNET["linha"]):
        raise RuntimeError(f"Linha '{config.TABNET['linha']}' não encontrada")

    if not selecionar_por_texto(driver.find_element(By.NAME, "Coluna"),
                                config.TABNET["coluna"]):
        raise RuntimeError(f"Coluna '{config.TABNET['coluna']}' não encontrada")

    # Conteúdo (Incremento) é um <select multiple> e já vem com "Qtd.aprovada"
    # marcado. Sem limpar a seleção, pedir Valor resulta em dois conteúdos e o
    # TabNet recusa ("Múltiplos conteúdos exigem coluna não ativa.").
    incremento = driver.find_element(By.NAME, "Incremento")
    try:
        Select(incremento).deselect_all()
    except Exception:
        pass
    if not selecionar_por_texto(incremento, conteudo):
        raise RuntimeError(f"Conteúdo '{conteudo}' não encontrado")

    periodos = driver.find_element(By.NAME, "Arquivos")
    try:
        Select(periodos).deselect_all()
    except Exception:
        pass
    if not selecionar_periodo(periodos, ano, mes):
        raise RuntimeError(f"Período {ano}/{mes:02d} indisponível")

    # Exibir linhas zeradas (checkbox 'zeradas' ou id 'Z')
    if config.TABNET["exibir_linhas_zeradas"]:
        for by, val in [(By.NAME, "zeradas"), (By.ID, "Z")]:
            try:
                chk = driver.find_element(by, val)
                if chk.get_attribute("type") == "checkbox" and not chk.is_selected():
                    chk.click()
                break
            except NoSuchElementException:
                continue

    janelas_antes = set(driver.window_handles)
    for sel in ("input[type='submit'][value*='Mostra']",
                "input[name='mostre']", "input[type='submit']"):
        try:
            driver.find_element(By.CSS_SELECTOR, sel).click()
            break
        except NoSuchElementException:
            continue
    else:
        raise RuntimeError("Botão de envio não encontrado")

    # O resultado abre em nova aba como tabela HTML, com um link
    # "Copia como .CSV" que aponta para o arquivo gerado pelo TabNet.
    WebDriverWait(driver, TIMEOUT).until(
        lambda d: len(d.window_handles) > len(janelas_antes))
    nova = (set(driver.window_handles) - janelas_antes).pop()
    driver.switch_to.window(nova)

    WebDriverWait(driver, 120).until(
        EC.presence_of_element_located((By.TAG_NAME, "table")))
    link = WebDriverWait(driver, 30).until(
        lambda d: next((a for a in d.find_elements(By.TAG_NAME, "a")
                        if "csv" in (a.text or "").lower()), None))
    href = link.get_attribute("href")
    if not href:
        raise RuntimeError("Link 'Copia como .CSV' não encontrado")

    # Baixa o CSV gerado (vem em latin-1) e devolve já em texto Unicode.
    # O servidor de CSV às vezes não responde de primeira (WinError 10060);
    # por isso tentamos algumas vezes antes de desistir.
    bruto = None
    ultimo_erro = None
    for tentativa in range(1, 4):
        try:
            req = urllib.request.Request(
                href, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(
                    req, timeout=120, context=_ssl_context()) as resp:
                bruto = resp.read()
            break
        except urllib.error.URLError as e:
            ultimo_erro = e
            time.sleep(3 * tentativa)
    if bruto is None:
        raise RuntimeError(f"Falha ao baixar CSV: {ultimo_erro}")
    texto = bruto.decode("latin-1")

    driver.close()
    driver.switch_to.window(driver.window_handles[0])
    return texto


def get_data(headless: bool = False, limite_meses=None):
    os.makedirs(config.TABNET["pasta_saida"], exist_ok=True)
    competencias = config.gerar_lista_competencias()
    if limite_meses:
        competencias = competencias[:limite_meses]

    driver = criar_driver(headless)
    baixados, falhas = 0, []
    try:
        for conteudo in config.TABNET["conteudos"]:
            prefixo = slug(conteudo)
            for (ano, mes) in competencias:
                destino = os.path.join(config.TABNET["pasta_saida"],
                                       f"{prefixo}_{ano}{mes:02d}.csv")
                if os.path.exists(destino):
                    print(f"[skip] já existe: {os.path.basename(destino)}")
                    baixados += 1
                    continue
                for tentativa in range(1, MAX_RETRIES + 1):
                    try:
                        print(f"[get ] {conteudo} {ano}/{mes:02d} "
                              f"(tentativa {tentativa})")
                        texto = extrair_um(driver, conteudo, ano, mes)
                        with open(destino, "w", encoding="utf-8") as f:
                            f.write(texto)
                        baixados += 1
                        print(f"[ ok ] {os.path.basename(destino)}")
                        break
                    except (TimeoutException, RuntimeError,
                            urllib.error.URLError) as e:
                        print(f"[warn] {e}")
                        try:
                            while len(driver.window_handles) > 1:
                                driver.switch_to.window(driver.window_handles[-1])
                                driver.close()
                            driver.switch_to.window(driver.window_handles[0])
                        except Exception:
                            pass
                        if tentativa == MAX_RETRIES:
                            falhas.append((conteudo, ano, mes))
    finally:
        driver.quit()

    print(f"\nConcluído. OK: {baixados} | Falhas: {len(falhas)}")
    if falhas:
        print("Falharam:", falhas)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Robô de extração TabNet (SIA/SUS)")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--teste", type=int, default=None)
    args = ap.parse_args()
    get_data(headless=args.headless, limite_meses=args.teste)
