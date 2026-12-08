#!/usr/bin/env python3
"""Parser de cadernos de concurso de MÚLTIPLA ESCOLHA (alternativas A–E).

Portado de um parser validado nos cadernos da PC-PE 2016 e 2024. O que o layout
impõe:

  * **alternativas em sequência.** A letra sozinha não basta: "A oração ...",
    "A tabela precedente ..." e "A −2." abrem frase e alternativa com a mesma
    marca. O que identifica as alternativas é a **corrida A→E** dentro de uma
    questão. O que sobra antes da corrida é enunciado.

  * **`Questão N`** pode ser rótulo pequeno (2016), título (2024) ou estar
    colado ao enunciado — por isso é reconhecido em qualquer corpo.

  * **tabelas e figuras** entram como imagem recortada: o texto solto de uma
    tabela não é legível fora da figura. Uma tabela é reconhecida pela **grade**
    (≥2 linhas verticais e ≥2 horizontais) — enfeite de cabeçalho não é.

  * **justificativas** ("||A|| - _INCORRETA. ...") não são enunciado: são a
    explicação oficial e ficam fora do texto do item.
"""
import os
import re

import fitz

MIN_SIZE = 6.0
HEADER = 0.05           # faixa de cabeçalho, fração da altura da página
FOOTER = 0.95           # faixa de rodapé
LINE_TOL = 2.8
MARGIN_TOL = 4.0        # tolerância do x da margem

QSTART_RE = re.compile(r'^QUEST[ÃA]O\s*(\d{1,3})\.?\s*$', re.I)
QSTART_INLINE_RE = re.compile(r'^QUEST[ÃA]O\s*(\d{1,3})\b', re.I)
SECTION_RE = re.compile(r'^--\s*(.+?)\s*--$')
LETTER_RE = re.compile(r'^([A-E])(?:\s+|$)')
LETTERS = 'ABCDE'

JUST_RE = re.compile(r'(\|\|JUSTIFICATIVAS\|\||^\|\|\s*[A-E]\s*\|\||_(?:IN|)CORRETA\b|\*/$)', re.I)
CTRL_RE = re.compile(r'[\x00-\x08\x0b-\x1f]')


def norm(s):
    return re.sub(r'\s+', ' ', (s or '')).strip()


def column_mid(page, default=None):
    """x da divisória entre as colunas, achada pelas linhas verticais desenhadas."""
    default = default or page.rect.width / 2
    xs = []
    for d in page.get_drawings():
        r = d['rect']
        if r.width < 3 and r.height > page.rect.height * 0.3:
            xs.append((r.x0 + r.x1) / 2)
    internas = [x for x in xs if page.rect.width * 0.32 <= x <= page.rect.width * 0.68]
    return min(internas, key=lambda x: abs(x - default)) if internas else default


# ---------------------------------------------------------------- linhas
def page_lines(page):
    """Linhas da página em ordem de leitura, com a coluna e o x da margem."""
    mid = column_mid(page)
    spans = []
    for block in page.get_text('dict')['blocks']:
        if block['type'] != 0:
            continue
        for line in block['lines']:
            for span in line['spans']:
                text = span['text']
                if not text.strip() or span['size'] < MIN_SIZE:
                    continue
                x0, y0, x1, y1 = span['bbox']
                spans.append(dict(x0=x0, y0=y0, x1=x1, y1=y1,
                                  text=text, size=round(span['size'], 1)))
    for sp in spans:
        sp['band'] = 'L' if sp['x0'] < mid else 'R'
    spans.sort(key=lambda s: (s['band'], s['y0'], s['x0']))

    rows = []
    for sp in spans:
        last = rows[-1] if rows else None
        if last and last['band'] == sp['band'] and abs(last['y0'] - sp['y0']) < LINE_TOL:
            last['spans'].append(sp)
        else:
            rows.append(dict(band=sp['band'], y0=sp['y0'], spans=[sp]))

    out = []
    for row in rows:
        sps = sorted(row['spans'], key=lambda s: s['x0'])
        text, prev = '', None
        for sp in sps:
            if prev is not None:
                text += (' ' if sp['x0'] - prev['x1'] > 0.6 else '') + sp['text']
            else:
                text += sp['text']
            prev = sp
        out.append(dict(band=row['band'], y0=min(s['y0'] for s in sps),
                        x0=sps[0]['x0'], x1=max(s['x1'] for s in sps),
                        text=norm(text), size=max(s['size'] for s in sps),
                        fsize=min(s['size'] for s in sps)))
    return out


def columns(doc, pages):
    """Colunas de conteúdo na ordem de leitura: página a página, esquerda→direita."""
    out = []
    for pno in list(pages):
        page = doc[pno - 1]
        height = page.rect.height
        lines = page_lines(page)
        for band in ('L', 'R'):
            body = [ln for ln in lines
                    if ln['band'] == band
                    and HEADER * height < ln['y0'] < FOOTER * height]
            if body:
                out.append(dict(page=pno, band=band, lines=body,
                                width=page.rect.width, height=height))
    return out


def base_x(col):
    """Margem da coluna: o menor x que se repete (o recuo nunca é à esquerda)."""
    counts = {}
    for ln in col['lines']:
        if ln['size'] < 9.4:      # título de seção e rótulo de questão: fora
            continue
        counts[round(ln['x0'])] = counts.get(round(ln['x0']), 0) + 1
    if not counts:
        return col['lines'][0]['x0']
    limiar = max(3, len(col['lines']) * 0.03)
    candidatos = [x for x, n in counts.items() if n >= limiar]
    return min(candidatos) if candidatos else max(counts, key=counts.get)


# ---------------------------------------------------------------- figuras
def figure_boxes(page, min_w=60, min_h=18):
    """Caixas de figura: imagens embutidas e tabelas com grade desenhada."""
    boxes = []
    for info in page.get_image_info(xrefs=True):
        x0, y0, x1, y1 = info['bbox']
        w, h = x1 - x0, y1 - y0
        if w >= min_w and h >= min_h and w * h >= 3000:
            boxes.append([x0, y0, x1, y1])

    try:
        drawings = page.get_drawings()
    except Exception:
        drawings = []

    rules = []
    for d in drawings:
        r = d['rect']
        if r.width > page.rect.width * 0.85 or r.height > page.rect.height * 0.5:
            continue        # régua de página inteira ou fio entre colunas
        if r.height <= 2 and r.width >= page.rect.width * 0.36:
            continue        # régua sob "Questão N"
        if r.width <= 2.5:
            rules.append((r.x0, r.y0, r.x1, r.y1, 'v'))
        elif r.height <= 2.5:
            rules.append((r.x0, r.y0, r.x1, r.y1, 'h'))

    groups = []
    for rule in sorted(rules, key=lambda r: (r[1], r[0])):
        box = rule[:4]
        for g in groups:
            if _touches(g['box'], box, gap=3):
                g['box'] = [min(g['box'][0], box[0]), min(g['box'][1], box[1]),
                            max(g['box'][2], box[2]), max(g['box'][3], box[3])]
                g['rules'].append(rule)
                break
        else:
            groups.append(dict(box=list(box), rules=[rule]))

    changed = True
    while changed:
        changed = False
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                if _touches(groups[i]['box'], groups[j]['box'], gap=3):
                    a, b = groups[i], groups.pop(j)
                    a['box'] = [min(a['box'][0], b['box'][0]),
                                min(a['box'][1], b['box'][1]),
                                max(a['box'][2], b['box'][2]),
                                max(a['box'][3], b['box'][3])]
                    a['rules'].extend(b['rules'])
                    changed = True
                    break
            if changed:
                break

    for g in groups:
        verticais = sum(1 for r in g['rules'] if r[4] == 'v')
        horizontais = sum(1 for r in g['rules'] if r[4] == 'h')
        if verticais < 2 or horizontais < 2:
            continue        # enfeite/moldura não tem grade
        b = g['box']
        if b[2] - b[0] >= min_w and b[3] - b[1] >= min_h:
            boxes.append(b)
    return boxes


def _touches(a, b, gap=2.0):
    return not (b[2] < a[0] - gap or b[0] > a[2] + gap
                or b[3] < a[1] - gap or b[1] > a[3] + gap)


def _inside(line, box):
    cx = (line['x0'] + line['x1']) / 2
    return box[0] - 2 <= cx <= box[2] + 2 and box[1] - 3 <= line['y0'] <= box[3] + 3


def _caption(line, box):
    """Legenda curta logo abaixo da figura ("planilha 1", "Planilha 2")."""
    if line['y0'] < box[3] or line['y0'] > box[3] + 16:
        return False
    if len(line['text'].split()) > 4:
        return False
    cx = (line['x0'] + line['x1']) / 2
    return box[0] - 4 <= cx <= box[2] + 4


def crop(page, box, prefix, pno, out_dir, dpi=200):
    name = '%s_p%d_%d_%d.png' % (prefix, pno, int(box[0]), int(box[1]))
    pix = page.get_pixmap(clip=fitz.Rect(*box), dpi=dpi)
    pix.save(os.path.join(out_dir, name))
    return dict(src='figuras/' + name, w=pix.width, h=pix.height,
                x=round(box[0]), y=round(box[1]), page=pno,
                rect=tuple(round(v, 1) for v in box))


class Caderno:
    """Extração de um caderno de múltipla escolha (itens + figuras)."""

    def __init__(self, path, prefix, out_dir, doc=None):
        self.doc = doc or fitz.open(path)
        self.prefix = prefix
        self.out_dir = out_dir
        self.warnings = []
        self._crops = {}

    def parse(self, pages, subjects=None):
        """Questões de `pages` já com disciplina, figura e enunciado limpos."""
        found, order = {}, []
        for col in columns(self.doc, pages):
            for q in self._parse_column(col):
                if q['n'] not in found:
                    found[q['n']] = q
                    order.append(q['n'])
                    continue
                base = found[q['n']]
                if q['stem']:
                    base['stem'] = norm(base['stem'] + ' ' + q['stem'])
                for opt in q['options']:
                    match = next((o for o in base['options']
                                  if o['key'] == opt['key']), None)
                    if match:
                        match['text'] = norm(match['text'] + ' ' + opt['text'])
                    else:
                        base['options'].append(opt)
                base['images'].extend(q['images'])

        out = []
        for n in sorted(order):
            q = found[n]
            entry = dict(n=n, subject=_subject_for(subjects, n),
                         statement=q['stem'], options=q['options'])
            if q['images']:
                entry['images'] = q['images']
            out.append(entry)
        return out

    def _parse_column(self, col):
        lines = col['lines']
        margem = base_x(col)
        candidates = []
        for i, ln in enumerate(lines):
            letter = _label_letter(ln, margem)
            if letter:
                candidates.append((i, letter))

        starts = []
        for i, ln in enumerate(lines):
            m = QSTART_RE.match(ln['text'])
            if m:
                starts.append((i, int(m.group(1))))

        questions = []
        for idx, (start, n) in enumerate(starts):
            end = starts[idx + 1][0] if idx + 1 < len(starts) else len(lines)
            head = lines[start]['text']
            m = QSTART_INLINE_RE.match(head)
            inline = norm(head[m.end():]) if m else ''
            body = lines[start + 1:end]
            for j, ln in enumerate(body):
                if JUST_RE.search(ln['text']):
                    body = body[:j]
                    break
            opts = [(i - start - 1, letter) for i, letter in candidates
                    if start < i < end]
            questions.append(self._build(col, n, inline, body, opts))
        return questions

    def _build(self, col, n, inline, body, opts):
        """Monta a questão: a corrida A→E são as alternativas, o resto é enunciado."""
        run = _longest_run(opts)
        stem_parts = [inline] if inline else []
        if not run:
            self.warnings.append(f'item {n}: nenhuma alternativa A-E encontrada')
            texts, figs = self._consume_figures(col, [ln['text'] for ln in body], body)
            return dict(n=n, stem=_join(stem_parts + texts), options=[], images=figs)

        first = run[0][0]
        figures = []
        options = []
        stem_texts, figs = self._consume_figures(
            col, [ln['text'] for ln in body[:first]], body[:first])
        figures.extend(figs)
        stem_parts.extend(stem_texts)

        for idx, (pos, letter) in enumerate(run):
            nxt = run[idx + 1][0] if idx + 1 < len(run) else len(body)
            chunk = body[pos + 1:nxt]
            texts, figs = self._consume_figures(
                col, [ln['text'] for ln in chunk], chunk)
            figures.extend(figs)
            label = body[pos]['text']
            rest = norm(label[_label_len(label):])
            if rest:
                texts.insert(0, rest)
            options.append(dict(key=letter, text=_join(texts)))

        return dict(n=n, stem=_join(stem_parts), options=options, images=figures)

    def _consume_figures(self, col, texts, lines):
        """Troca texto de tabela/legenda pelo recorte da figura correspondente."""
        page = self.doc[col['page'] - 1]
        boxes = figure_boxes(page)
        if not boxes:
            return texts, []
        lines_of_page = page_lines(page)
        boxes = [b for b in boxes
                 if not any(_inside(ln, b) and QSTART_INLINE_RE.match(ln['text'])
                            for ln in lines_of_page)]
        if self.out_dir is None:
            # sem recorte (--no-images): só tira o texto da tabela do enunciado
            keep = [t for i, t in enumerate(texts)
                    if not any(_inside(ln, b) or _caption(ln, b)
                               for ln in [lines[i]] for b in boxes)]
            return keep, []
        eaten = set()
        images = []
        for i, ln in enumerate(lines):
            for box in boxes:
                if _inside(ln, box) or _caption(ln, box):
                    eaten.add(i)
                    key = (col['page'], tuple(round(v) for v in box))
                    if key not in self._crops:
                        self._crops[key] = crop(page, box, self.prefix, col['page'],
                                                self.out_dir)
                    images.append(self._crops[key])
                    break
        keep = [t for i, t in enumerate(texts) if i not in eaten]
        seen, uniq = set(), []
        for im in images:
            if im['src'] not in seen:
                seen.add(im['src'])
                uniq.append(im)
        return keep, uniq


# ---------------------------------------------------------------- utilitários
def _label_letter(line, margem):
    """Letra de alternativa se a linha começa por A-E na margem; senão None."""
    if abs(line['x0'] - margem) > MARGIN_TOL:
        return None
    m = LETTER_RE.match(line['text'])
    return m.group(1) if m else None


def _label_len(text):
    m = LETTER_RE.match(text)
    return m.end() if m else 0


def _longest_run(candidates):
    """Maior sequência A,B,C,D,E de marcadores, na ordem em que aparecem."""
    best = []
    for start in range(len(candidates)):
        run = []
        expected = 0
        for pos, letter in candidates[start:]:
            if expected < len(LETTERS) and letter == LETTERS[expected]:
                run.append((pos, letter))
                expected += 1
            elif expected and letter == LETTERS[0]:
                break       # recomeçou: melhor tentar daqui
        if len(run) > len(best):
            best = run
        if len(best) == len(LETTERS):
            break
    # Um "A" sozinho não é prova de múltipla escolha.
    return best if len(best) >= 2 else []


def _join(parts):
    out = ''
    for part in parts:
        part = norm(CTRL_RE.sub(' ', part))
        if not part:
            continue
        if out.endswith('-') and part[:1].islower():
            out = out[:-1] + part
        else:
            out = (out + ' ' + part) if out else part
    return out


def _subject_for(subjects, n):
    for a, b, name in subjects or []:
        if a <= n <= b:
            return name
    return 'Geral'


def _mark(block):
    m = re.search(r'_(IN)?CORRETA\b', block)
    if not m:
        return None
    return 'INCORRETA' if m.group(1) else 'CORRETA'


# ---------------------------------------------------------------- gabarito
def read_choice_key(path):
    """Gabarito oficial de múltipla escolha -> ({n: 'A'..'E'}, {anulados}).

    A tabela vem em duas linhas pareadas por x (a letra fica sob o número) e
    `X` marca item anulado.
    """
    doc = fitz.open(path)
    key, annulled = {}, set()
    try:
        for page in doc:
            rows = {}
            for word in page.get_text('words'):
                x0, y0, _x1, _y1, text = word[:5]
                if text.strip():
                    rows.setdefault(round(y0), []).append((x0, text))
            ordered = [rows[y] for y in sorted(rows)]
            i = 0
            while i < len(ordered):
                labels = [w for w in ordered[i] if w[1] == 'Questão']
                if not labels:
                    i += 1
                    continue
                columns_ = [w for w in ordered[i] if w[1].isdigit()]
                for j in range(i + 1, min(i + 3, len(ordered))):
                    letters = [w for w in ordered[j]
                               if w[1] == 'Gabarito'
                               or w[1] in ('A', 'B', 'C', 'D', 'E', 'X')]
                    if not any(w[1] == 'Gabarito' for w in letters):
                        continue
                    letters = [w for w in letters if w[1] != 'Gabarito']
                    for (_cx, raw), (_lx, letter) in zip(columns_, letters):
                        n = int(raw)
                        if letter == 'X':
                            annulled.add(n)
                        else:
                            key[n] = letter
                    i = j
                    break
                i += 1
    finally:
        doc.close()
    return key, annulled


def read_justification_key(path, pages=None):
    """Gabarito lido das marcações _CORRETA (conferência, não fonte da verdade)."""
    doc = fitz.open(path)
    try:
        pages = pages or range(1, len(doc) + 1)
        text = '\n'.join(doc[pno - 1].get_text() for pno in pages)
    finally:
        doc.close()
    out = {}
    parts = re.split(r'(?m)^Quest[ãa]o\s+(\d{1,3})\s*$', text)
    for i in range(1, len(parts) - 1, 2):
        n, body = int(parts[i]), parts[i + 1]
        body = body.split('||JUSTIFICATIVAS||', 1)[-1]
        body = re.split(r'(?m)^Quest[ãa]o\s+\d{1,3}\s*$', body)[0]
        marks = re.findall(r'\|\|\s*([A-E])\s*\|\|(.*?)(?=\|\|\s*[A-E]\s*\|\||\Z)',
                           body, re.S)
        corretas = [letter for letter, blk in marks if _mark(blk) == 'CORRETA']
        if len(corretas) == 1:
            out[n] = corretas[0]
    return out
