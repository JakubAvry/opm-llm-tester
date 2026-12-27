# OPM LLM tester

Měření schopnosti jazykových modelů v psaní OPL (Object-Process Language) podle ISO 19450:2024.

```
popis procesu -> prompt -> model -> OPL -> OPM validator -> hlášení chyb -> oprava (max. 5 volání)
```

- **Správně** = [OPM validator](https://github.com/JakubAvry/opm-validation) v OPL nenajde chybu E (profil `iso`).
- **Věrně** = OPL obsahuje to, co je v přiloženém dokumentu. Výstup LLM se porovnává s ruční anotací dokumentů.
- 22 dokumentů (12 pro měření, 10 neviděných), různé styly promptu, modely od 0,8B po GPT Sol 6.2, Gemini 4 Hydrogen a Claude Sonnet 5.5, celkem 2 054 běhů.

## Výsledky

![Všechny modely: správně do 5 volání proti času běhu](analyza/grafy/01_overview.png)

- **Existuje lokální model na úrovni flagship modelů:** Qwen4 35B s přemýšlením low je správně v 71 ze 72 běhů, flagship modely v 95 z 96 (celý metamodel a graph RAG). Stačí mu jedna karta s 24 GB a běh trvá v mediánu 1,7 minuty (testováno na Nvidia L4 24 GB).
- **Validátor je důležitý:** Když se u opravy modely dozví jen "není správně", skoro nic neopraví. S výstupem validátoru Qwen4 a flagship modely opraví 88/90 chybných běhů, bez validatoru 17/90.
- **Validátor nezajistí věrnost:** Qwen4 zachytí 60 % činností z textu, flagship modely 48-70 %. Opravy obsah skoro nemění.

Všechny grafy, tabulky a závěr jsou v [`analyza/grafy.ipynb`](analyza/grafy.ipynb).

Popis měření a hlavní výsledky: [`zprava/OPL_LLM_measurement.pdf`](zprava/OPL_LLM_measurement.pdf).

## Struktura

```
dokumenty/      popisy procesů, reference pro věrnost, zdroje a licence (ZDROJE.md)
prompty/        zmrazené prompty <styl>/<dokument>.txt - to co model dostal
sestaveni/      složení promptů ze znalostní báze OPL
konfigurace/    modely.yaml, experiment.yaml (co se měřilo), stroje.yaml
beh/            spuštění měření: smyčka model -> validátor -> oprava
vysledky/       uložené běhy, JSON s každým voláním (odpověď, OPL, hlášení, tokeny, čas, cena)
analyza/        vyhodnocení: tabulky (data/), notebook, obrázky (grafy/), log běhů
zprava/         zpráva o měření v PDF
```

## Styly promptu

Prompt = instrukce + znalosti dle stylu + dokument

| Styl | Co model dostane navíc |
|---|---|
| `bare` | nic |
| `examples` | tři ukázky OPL |
| `metamodel` | celý metamodel a tři ukázky |
| `fixed_extract` | pevný výtah z metamodelu |
| `text_rag` | části podobné dokumentu (embeddingy) |
| `graph_rag` | části podle rysů dokumentu, průchod grafem znalostí |
| `graph_rag_qwen4` | totéž, rysy vybral Qwen4 |

## Instalace

Python 3.10. Validátor (2.0.3 a novější 2.0.x) se hledá ve složce vedle repa, jinou cestu dá `OPM_VALIDATOR`.

```
git clone https://github.com/JakubAvry/opm-validation
git clone https://github.com/JakubAvry/opm-llm-tester
pip install -r opm-llm-tester/requirements.txt
```

## Vyhodnocení

Běží nad uloženými běhy

```
python analyza/vse.py --jen-grafy       # jen notebook z hotových tabulek (+- 1min)
python analyza/vse.py                   # tabulky, věrnost a notebook (poprvé +- 2h, pak +- 5min)
```

Běhy proběhly s validátorem 2.0 až 2.0.2, výsledky jsou přepočítané verzí 2.0.3.

## Spuštění měření

```
python beh/spust.py <část> --dry-run    # kolik běhů chybí, nic se nespustí
python beh/spust.py <část> [--max-usd X]
```

- Části jsou v `konfigurace/experiment.yaml`, modely a ceny v `konfigurace/modely.yaml`.
- Hotové běhy se přeskočí, útrata má strop 30 USD na spuštění.
- API klíče (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`) z prostředí nebo ze souboru `.env`.
- Lokální modely přes LM Studio (adresa `LOCAL_LLM_URL`), Qwen4 low a high přes llama.cpp (viz `beh/llama.py`).

Zdroje a licence dokumentů: [`dokumenty/ZDROJE.md`](dokumenty/ZDROJE.md).
