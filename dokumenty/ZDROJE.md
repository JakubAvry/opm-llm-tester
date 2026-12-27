# Vstupní dokumenty

22 anglických popisů procesů, ze kterých modely generují OPL. Obsah textů je beze změny proti zdroji.

## Zdroje a licence

| Co | Kde stáhnout | V repu | Licence |
|---|---|---|---|
| 17 textů PET | [PET na Hugging Face](https://huggingface.co/datasets/patriziobellan/PET), dokument podle čísla (`doc-7.1`), texty jsou tam rozdělené na slova | `case*_pet_*` | MIT (`licence/MIT-PET.txt`) |
| ruční anotace k nim | [PETbaselines](https://github.com/patriziobellan86/PETbaselines), soubor `petdatasetgoldstandardbaselines.json` | `reference/case*.json` (výtah) | MIT (`licence/MIT-PET.txt`) |
| 4 texty a jejich modely BPMN | [alignment_model_text](https://github.com/setzer22/alignment_model_text), v `datasets/` složky `Texts` a `Models` | `case*_bpmai-*`, `case*_fr-*`, `reference/case*.bpmn` | GPL-3.0 (`licence/GPL-3.0.txt`) |
| case6 | vlastní smyšlený popis likvidace pojistné události, bez reference | `case6_claim-handling.md` | |

- **PET:** Bellan, van der Aa, Dragoni, Ghidini, Ponzetto: PET: An Annotated Dataset for Process Extraction from Natural Language Text, 2022, [arXiv 2203.04860](https://arxiv.org/abs/2203.04860)
- **alignment_model_text:** case21 a case23 jsou ze složky `datasets/NewDataset` (páry z BPM Academic Initiative), case24 a case25 z `datasets/OriginalDataset`

## Dokumenty měření

| Soubor | Slov | Ve zdroji |
|---|---|---|
| `case19_pet_doc-7.1.md` | 57 | doc-7.1 |
| `case12_pet_doc-8.2.md` | 88 | doc-8.2 |
| `case24_fr-dispatch-of-goods.md` | 101 | Dispatch-of-goods |
| `case21_bpmai-378459006.md` | 102 | 378459006_rev4 |
| `case8_pet_doc-1.1.md` | 159 | doc-1.1 |
| `case25_fr-self-service-restaurant.md` | 196 | Self-service-restaurant |
| `case14_pet_doc-1.4.md` | 220 | doc-1.4 |
| `case23_bpmai-472026493.md` | 253 | 472026493_rev3 |
| `case16_pet_doc-6.1.md` | 424 | doc-6.1 |
| `case17_pet_doc-2.2.md` | 651 | doc-2.2 |
| `case18_pet_doc-4.1.md` | 668 | doc-4.1 |
| `case6_claim-handling.md` | 1 533 | |

## Neviděné dokumenty

Dokumenty PET, na kterých se prompty ani validátor nikdy neladily. Vybrané náhodně z těch, které mají aspoň 6 anotovaných činností: z každé z 8 sbírek PET jeden a 2 další ze zbytku.

| Soubor | Slov | Ve zdroji |
|---|---|---|
| `case28_pet_doc-3.3.md` | 71 | doc-3.3 |
| `case33_pet_doc-9.3.md` | 81 | doc-9.3 |
| `case30_pet_doc-5.1.md` | 83 | doc-5.1 |
| `case34_pet_doc-10.9.md` | 86 | doc-10.9 |
| `case32_pet_doc-8.3.md` | 87 | doc-8.3 |
| `case26_pet_doc-1.2.md` | 100 | doc-1.2 |
| `case29_pet_doc-3.6.md` | 103 | doc-3.6 |
| `case35_pet_doc-10.10.md` | 107 | doc-10.10 |
| `case31_pet_doc-6.3.md` | 156 | doc-6.3 |
| `case27_pet_doc-2.1.md` | 696 | doc-2.1 |

!Nesmí se přejmenovat, jméno je součástí promptu (`--- Attached file: case8_pet_doc-1.1.md ---`).
