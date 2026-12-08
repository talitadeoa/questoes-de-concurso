# questoes-de-concurso

Skill do Claude Code que extrai questões de provas de concurso em PDF
(CEBRASPE/CESPE e bancas similares) para **JSON estruturado** e **Markdown de
revisão**, com gabarito e figuras.

Sem OCR, sem LLM e sem serviço externo: lê a camada de texto do PDF com PyMuPDF
e reconhece a estrutura do caderno.

## Instalar

No prompt do Claude Code:

```
/plugin install questoes-de-concurso --marketplace talitadeoa/questoes-de-concurso
```

Responda `y` para adicionar o marketplace e escolha o escopo (user, para valer em
todos os projetos).

Dependência única:

```bash
python3 -m pip install pymupdf
```

## Usar

```
/questoes-de-concurso caminho/para/prova.pdf
```

Ou direto pelo script:

```bash
S=~/.claude/skills/questoes-de-concurso/scripts

python3 "$S/extract_questions.py" prova.pdf --check          # valida, não grava
python3 "$S/extract_questions.py" prova.pdf \
  --key gabarito.pdf \
  --title "PRF 2021 — Policial Rodoviário Federal" \
  --out prova-prf2021                                        # grava JSON + MD
```

## O que sai

- `<id>.json` — blocos (texto de apoio + comando), itens, gabarito, figuras.
- `<id>.md` — prova legível para revisão, com o gabarito em tabela no fim.
- `figuras/*.png` — tabelas e imagens recortadas do caderno.

## Formatos suportados

| Formato | Como o parser reconhece |
|---|---|
| **Certo/errado** (CEBRASPE clássico) | itens numerados + bloco de apoio/comando; gabarito C/E/X |
| **Múltipla escolha A–E** | corrida A→E dentro de cada questão; gabarito por letra |

O formato é detectado sozinho. `Questão N`/`-- SEÇÃO --` vira marcador de
disciplina quando o caderno os traz.

## Limitações conhecidas

- **CESPE 2004/2008** (`prova2/5/6`, `abin08`): número do item em corpo 5,2pt e
  ToUnicode quebrado. Extrai poucos itens; precisa de motor separado.
- **PDF digitalizado** (sem camada de texto): rode `ocrmypdf --force-ocr` antes.
- **Prova discursiva** não é extraída.
- **Gabarito comentado**: as justificativas oficiais são descartadas de
  propósito; o gabarito vem do PDF oficial.

## Estrutura

```
skills/questoes-de-concurso/
├── SKILL.md              instruções que o Claude segue
└── scripts/
    ├── extract_questions.py   motor certo/errado, gabarito, figuras, CLI
    └── choice_parser.py       motor de múltipla escolha A–E (portado de um
                               parser validado nos cadernos da PC-PE 2016/2024)
```

## Testes

```bash
python3 -m unittest discover -s tests -v
```

Os testes cobrem as partes puras (normalização de texto, corrida de
alternativas, leitura de gabarito, validação de exame) e rodam sem PDF.

## Licença

MIT.
