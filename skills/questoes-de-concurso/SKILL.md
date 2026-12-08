---
name: questoes-de-concurso
description: Extrai questões de provas de concurso em PDF (CEBRASPE/CESPE e bancas similares) para JSON estruturado e Markdown de revisão. Use quando houver um caderno de prova em PDF para virar questões — certo/errado ou múltipla escolha A-E — com gabarito e figuras.
---

# Extrair questões de provas de concurso (PDF)

Converte um caderno de prova em PDF em questões estruturadas, sem OCR e sem LLM:
lê a camada de texto do PDF, reconhece blocos (apoio + comando + itens), o
gabarito e as figuras.

## Regra de ouro

**Sempre rode `--check` antes de gravar.** O relatório de validação é o que diz
se a extração é confiável. Item sem enunciado, numeração com buraco ou
alternativas fora de A–E significa que o layout não bateu — e aí o ajuste é na
configuração, não no texto de saída.

## Passo a passo

### 1. Confirme que o PDF tem camada de texto

```bash
python3 -c "import fitz,sys; print(len(fitz.open(sys.argv[1])[0].get_text()))" prova.pdf
```

- Número alto (centenas de caracteres) → tem texto, siga.
- `0` ou quase → é digitalização. Rode OCR antes e não pule esta etapa:

```bash
ocrmypdf --force-ocr prova.pdf prova-ocr.pdf
```

O script aborta com mensagem clara nos dois casos, mas conferir antes evita
esperar uma extração que não tem como dar certo.

### 2. Instale a dependência

```bash
python3 -m pip install pymupdf
```

PyMuPDF é a única dependência. Não use `pdftotext` nem bibliotecas de layout:
eles perdem a coluna, a margem e a ordem de leitura que o parser usa.

### 3. Rode a validação

```bash
S=~/.claude/skills/questoes-de-concurso/scripts   # ajuste ao caminho da skill

python3 "$S/extract_questions.py" prova.pdf --check
```

Saída esperada: uma linha por prova com `itens=`, `blocos=`, `gabaritos=`,
`anulados=`, `formato=` e `disciplinas=`, seguida de `ok (sem escrever)`.

- `itens=` abaixo do total da prova → a numeração não foi reconhecida. Veja
  **Quando o layout não bate**.
- `ERRO: item N sem enunciado` → o texto do item foi parar no bloco de apoio.
- `aviso: página X sem camada de texto` → aquela página é digitalizada; rode OCR.

### 4. Grave

```bash
python3 "$S/extract_questions.py" prova.pdf \
  --key gabarito.pdf \
  --title "PRF 2021 — Policial Rodoviário Federal" \
  --year 2021 \
  --cargo "Policial Rodoviário Federal" \
  --out prova-prf2021
```

Gera `prova-prf2021/<id>.json`, `<id>.md` e `prova-prf2021/figuras/*.png`.

Opções que importam:

| Opção | Use quando |
|---|---|
| `--key gabarito.pdf` | há um PDF de gabarito separado |
| `--pages 2-10` | o caderno tem capa, instruções ou prova discursiva nas pontas |
| `--format json` / `md` | só um dos dois formatos |
| `--subjects faixas.json` | as disciplinas não vêm no caderno |
| `--no-images` | só quer o texto (não recorta figuras) |
| `--debug` | precisa ver como cada linha foi classificada |

### 5. Confira a saída

Abra o `.md` e leia 3 ou 4 questões. O que vale checar:

- o enunciado começa no texto do item, não no título de seção;
- as alternativas (A–E) estão completas, sem linha cortada;
- o texto de apoio está no bloco certo, não grudado na questão anterior;
- figuras aparecem onde o caderno as imprime.

O gabarito fica no fim do Markdown, em tabela, para não entregar a resposta
junto do enunciado.

## Formato de saída

```jsonc
{
  "id": "prf2019", "format": "ce",        // "ce" (certo/errado) ou "choice" (A-E)
  "itemCount": 120, "hasKey": true,
  "subjectRanges": [[1, 50, "Língua Portuguesa"]],
  "blocks": [                              // apoio + comando, compartilhados por itens
    { "id": "b1", "fromN": 1, "toN": 9,
      "support": "Texto de apoio…",
      "command": "Julgue os itens a seguir.",
      "images": [{ "src": "figuras/…png", "x": 31, "y": 284, "w": 258, "h": 210 }] }
  ],
  "questions": [
    { "n": 1, "subject": "Língua Portuguesa", "blockId": "b1",
      "statement": "…", "answer": "C" },            // answer, annulled ou nenhum
    { "n": 24, "blockId": "b4", "statement": "", "figureOnly": true },
    { "n": 21, "blockId": "b5", "statement": "…",   // múltipla escolha
      "options": [{ "key": "A", "text": "…" }], "answer": "D" }
  ]
}
```

`annulled: true` é item anulado no gabarito (`X` ou `+`). Item cuja assertiva é
a própria figura vem com `figureOnly`.

## Quando o layout não bate

Na ordem, do mais barato ao mais caro:

1. **Restrinja as páginas.** Capa, folha de instruções e prova discursiva
   confundem o parser. `--pages 2-10` costuma resolver.

2. **Leia o `--debug`.** Ele imprime cada linha com o tipo atribuído
   (`num`, `text`, `heading`, `just`, `qstart`). A linha que deveria ser item e
   aparece como `text` mostra qual regra falhou.

3. **Passe as disciplinas à mão.** Se o caderno não traz os títulos de seção:

   ```json
   [[1, 20, "Língua Portuguesa"], [21, 40, "Raciocínio Lógico"]]
   ```

   ```bash
   python3 "$S/extract_questions.py" prova.pdf --subjects faixas.json
   ```

4. **Relate a limitação em vez de remendar o texto.** Se o parser não dá conta
   do caderno, dizer isso é mais útil do que entregar JSON com questão cortada.

## Limitações conhecidas

- **Cadernos CESPE 2004/2008** (`prova2/5/6`, `abin08_002_6`): o número do item
  vem em corpo 5,2pt na margem e o ToUnicode da fonte está quebrado. Extraem
  poucos itens. Precisam de um motor separado (decodificação de fonte + reanexo
  de números da margem).
- **Sem OCR.** PDF digitalizado tem de ser passado por `ocrmypdf` antes.
- **Prova discursiva** não é extraída: o parser procura itens numerados.
- **Gabarito comentado**: as justificativas oficiais (`||A|| - _INCORRETA…`)
  são descartadas de propósito. O gabarito vem do PDF oficial, não do caderno.

## O que não fazer

- Não editar o JSON à mão para "consertar" um item: o próximo `--check` mostra
  o problema de novo e a correção se perde.
- Não usar `--no-images` e depois procurar as tabelas no Markdown: o texto
  dentro de tabela é removido de propósito, porque fora da figura ele não é
  legível.
- Não confiar no `itens=` sem olhar as questões. Numeração certa com enunciados
  trocados de bloco ainda é extração errada.
