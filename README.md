# questoes-de-concurso

Extrai questões de provas de concurso em PDF para JSON e Markdown, com gabarito
e figuras. Serve para CEBRASPE/CESPE e bancas que usam o mesmo formato de
caderno: certo/errado e múltipla escolha A-E.

Não usa OCR, não chama modelo de linguagem e não manda nada para fora. Lê a
camada de texto do PDF com PyMuPDF.

## Instalar

No prompt do Claude Code:

```
/plugin install questoes-de-concurso --marketplace talitadeoa/questoes-de-concurso
```

Responda `y` para adicionar o marketplace e escolha o escopo (user, se quiser em
todos os projetos).

Uma dependência:

```bash
python3 -m pip install pymupdf
```

## Usar

```
/questoes-de-concurso caminho/para/prova.pdf
```

Ou pelo script:

```bash
S=~/.claude/skills/questoes-de-concurso/scripts

python3 "$S/extract_questions.py" prova.pdf --check          # valida, não grava
python3 "$S/extract_questions.py" prova.pdf \
  --key gabarito.pdf \
  --title "PRF 2021 — Policial Rodoviário Federal" \
  --out prova-prf2021                                        # grava JSON + MD
```

Sai `<id>.json`, `<id>.md` e a pasta `figuras/`. O gabarito fica no fim do
Markdown, numa tabela, para não entregar a resposta junto do enunciado.

Sempre rode `--check` antes de gravar. Ele confere a numeração dos itens, se
algum ficou sem enunciado, se as alternativas fecham em A-E e se cada bloco tem
texto de apoio ou comando. Quando algo falha, o problema está no layout do
caderno, não no texto de saída.

## Formatos que reconhece

| Formato | Como identifica |
|---|---|
| Certo/errado | itens numerados com bloco de apoio e comando; gabarito C/E/X |
| Múltipla escolha | corrida A→E dentro de cada questão; gabarito por letra |

O formato é detectado sozinho. `Questão N` e `-- SEÇÃO --` viram marcador de
disciplina quando o caderno os traz.

## O que ainda não funciona

Cadernos CESPE de 2004 e 2008 (`prova2/5/6`, `abin08_002_6`) extraem só 5 a 22
itens de 120 a 150. Nesses cadernos o número do item vem em corpo 5,2pt na
margem e o ToUnicode da fonte está quebrado. Precisa de um motor separado.

PDF digitalizado, sem camada de texto, tem de passar por OCR antes:

```bash
ocrmypdf --force-ocr prova.pdf prova-ocr.pdf
```

Prova discursiva não é extraída, porque o parser procura itens numerados. As
justificativas oficiais dos cadernos com gabarito comentado são descartadas de
propósito: o gabarito vem do PDF oficial.

## Estrutura

```
skills/questoes-de-concurso/
├── SKILL.md                    instruções que o Claude segue
└── scripts/
    ├── extract_questions.py    certo/errado, gabarito, figuras, CLI
    └── choice_parser.py        múltipla escolha A-E, portado de um parser
                                validado nos cadernos da PC-PE 2016 e 2024
```

## Testes

```bash
python3 -m unittest discover -s tests -v
```

Cobrem as partes puras, sem precisar de PDF: normalização de texto, corrida de
alternativas, leitura de gabarito e validação de exame.

## Licença

MIT.
