#!/usr/bin/env python3
"""Extrai questões de provas de concurso em PDF (CEBRASPE/CESPE e afins).

Lê o caderno da camada de texto do PDF (sem OCR, sem LLM), reconhece blocos
(texto de apoio + comando + itens), o gabarito opcional e grava JSON
estruturado e/ou Markdown de revisão.

Uso:
    python3 extract_questions.py prova.pdf
    python3 extract_questions.py prova.pdf --key gabarito.pdf --format both
    python3 extract_questions.py prova.pdf --pages 2-10 --out saida/
    python3 extract_questions.py prova.pdf --check
    python3 extract_questions.py prova.pdf --debug   # mostra as linhas classificadas

Requer apenas PyMuPDF:  python3 -m pip install pymupdf
"""
import argparse
import json
import os
import re
import sys
import unicodedata

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover
    sys.exit('PyMuPDF não encontrado. Instale com: python3 -m pip install pymupdf')

VERSION = '0.2.0'

# ---------------------------------------------------------------- padrões
CTRL_DIGITS = re.compile(r'^[\x01-\x0a]+$')

JUNK_RE = re.compile(
    r'(pcimarkpci|pciconcursos\.com|\|\|\s*\d+_[A-Z0-9_]+\s*\|\||^Espaço livre$|'
    r'^RASCUNHO$|^FOLHA DE RESPOSTA$|^--\s*PROVA OBJETIVA\s*--$|^MINISTÉRIO DA JUSTIÇA$|'
    r'^CONCURSO PÚBLICO PARA|^EDITAL CONCURSO|^GABARITOS OFICIAIS$)', re.I)

# "BLOCO I"/"CONHECIMENTOS GERAIS" é divisão do caderno, não disciplina.
SECAO_RE = re.compile(
    r'^(CONHECIMENTOS (GERAIS|ESPEC[ÍI]FICOS|B[ÁA]SICOS)|BLOCO\s+[IVX]+|'
    r'PARTE\s+[IVX\d]+)\.?$', re.I)

# Título de seção/disciplina. Delimita os blocos e dá as faixas de disciplina.
HEADING_RE = re.compile(
    r'^(CONHECIMENTOS (GERAIS|ESPEC[ÍI]FICOS|B[ÁA]SICOS)|BLOCO\s+[IVX]+|'
    r'L[ÍI]NGUA (PORTUGUESA|INGLESA|ESPANHOLA|ESPANHOL|FRANCESA)|'
    r'(NO[CÇ][ÕO]ES|ELEMENTOS|FUNDAMENTOS) DE [A-ZÁÉÍÓÚÂÊÔÃÕÇ ]+|'
    r'(DIREITO|RACIOC[ÍI]NIO|INFORM[ÁA]TICA|MATEM[ÁA]TICA|F[ÍI]SICA|QU[ÍI]MICA|'
    r'BIOLOGIA|HIST[ÓO]RIA|GEOGRAFIA|ESTAT[ÍI]STICA|CONTABILIDADE|ECONOMIA|'
    r'ADMINISTRA[ÇC][ÃA]O|LEGISLA[ÇC][ÃA]O|ATUALIDADES|ÉTICA|PORTUGU[ÊE]S|INGL[ÊE]S|'
    r'ESPANHOL|ARQUIVOLOGIA|BIBLIOTECONOMIA|AUDITORIA|ENFERMAGEM|MEDICINA)[A-ZÁÉÍÓÚÂÊÔÃÕÇ ]*)\.?$',
    re.I)

# Comando de bloco ("julgue os itens a seguir").
CMD_RE = re.compile(
    r'(julgue|julgar|avalie|assinale|assinalar|marque|judge|juzgue|juzgar|'
    r'considerando|com rela[çc][ãa]o|com refer[êe]ncia|acerca d[aeo]|a respeito d[aeo]|'
    r'no que (se refere|diz respeito|toca|concerne)|em rela[çc][ãa]o|'
    r'relativamente|a partir d[aeo]|tendo em vista|com base n[oa]|'
    r'de acordo com o texto|segundo o texto|com os dados)', re.I)

CMD_START = re.compile(
    r'(Com relação|Com referência|Acerca d|A respeito d|Considerando|'
    r'No que (se refere|concerne|diz respeito|toca)|Julgue|Ainda|Em relação|'
    r'Quanto|Relativamente|Avalie|A partir d|Tendo|Segundo o texto|'
    r'De acordo com o texto|Assinale|Com base|Com os dados|En relación|Juzgue)', re.I)

# Restos da instrução geral do caderno (nunca são assertiva nem apoio).
PREAMBLE_RE = re.compile(
    r'(se refira, marque|folha de respostas|campo designado com o c[óo]digo|'
    r'ser[ãa]o apenadas|documento v[áa]lido para a corre[çc][ãa]o|'
    r'para cada item: o campo|aus[êe]ncia de marca[çc][ãa]o|'
    r'caso julgue (o item )?ERRADO|teclar corresponde|devidas marca[çc][õo]es|'
    r'receber[ãa]o pontua[çc][ãa]o|mouse est[áa] configurado|'
    r'situa[çc][ãa]o hipot[ée]tica\s*:\s*\.\.\.|item\(ns\) constitu[íi]do|'
    r'^--+$|^--\s*[A-ZÁÉÍÓÚÂÊÔÃÕÇ].*--$|^\.\.\.\s*$|'
    r'assertiva\s*:\s*\.\.\.|\.\.\.\s*seguida de|'
    r'^\|\|\s*JUSTIFICATIVAS\s*\|\|$)', re.I)

BULLET_RE = re.compile(r'^(?:•|·|▪)\s')

# Linhas de tabela/quadro: não são prosa.
TABLE_LINE_RE = re.compile(r'^(\d{1,2}(\s+[VF])+|\d(\s+\d)+)$')
VF_ROW_RE = re.compile(r'^(?:\S+\s+){0,8}\S*(?:\s+[VF]){3,}$')

# Item numerado: "12 texto", "12. texto", "12 - texto", "12) texto".
NUMBER_RE = re.compile(r'^(\d{1,3})\s*(?:[.)\-–—]\s*|\s+)(.*)$')
NUM_ONLY_RE = re.compile(r'^\d{1,3}$')
# Múltipla escolha.
QSTART_RE = re.compile(r'^QUEST[ÃA]O\s*(\d{1,3})\b[.:\-–—]?\s*(.*)$', re.I)
LETTER_RE = re.compile(r'^\(?([A-E])\)?\s*[.)\-–—]?\s+(\S.*)$')
JUST_RE = re.compile(r'(\|\|JUSTIFICATIVAS\|\||^\|\|\s*[A-E]\s*\|\||_(?:IN|)CORRETA\b)')
# Fim do bloco de justificativas do caderno ("...*/" ou nova questão).
JUST_FIM_RE = re.compile(r'\*/\s*$|QUEST[ÃA]O\s+\d')

ANULADO = ('X', '+')
LETRAS_GABARITO = ('A', 'B', 'C', 'D', 'E', 'C', 'E', 'X', '+')

# Pronomes/artigos que abrem prosa de verdade (filtram números de tabela).
PROSE_START = re.compile(r'^[A-Za-zÁÉÍÓÚÂÊÔÃÕÇÜáéíóúâêôãõçü¿¡“"(\[]')
# "111 a 120, a seguir, são avaliados conhecimentos em língua inglesa"
FAIXA_RE = re.compile(r'^[aàe]\s+\d', re.I)

MIN_SPAN = 7.0      # corpo mínimo para formar linha; abaixo disso é script
SCRIPT_MIN = 5.0
SCRIPT_GAP = 2.0
SUP = str.maketrans('0123456789', '⁰¹²³⁴⁵⁶⁷⁸⁹')
SUB = str.maketrans('0123456789', '₀₁₂₃₄₅₆₇₈₉')


# ---------------------------------------------------------------- utilidades
def norm(s):
    """Colapsa espaços, normaliza ligaduras e decodifica dígitos de fonte quebrada."""
    if not s:
        return ''
    s = ''.join('0' if c == '\n' else str(ord(c))
                for c in s if ord(c) >= 1) if CTRL_DIGITS.match(s) else s
    s = unicodedata.normalize('NFKC', s)
    return re.sub(r'\s+', ' ', s).strip()


def titulo_secao(s):
    """'NOÇÕES DE DIREITO' -> 'Noções de Direito' (não 'Noções De Direito')."""
    minusculas = {'de', 'da', 'do', 'das', 'dos', 'e', 'em', 'a', 'o', 'para', 'com'}
    palavras = (s or '').strip().title().split()
    return ' '.join(w.lower() if i and w.lower() in minusculas else w
                    for i, w in enumerate(palavras))


def slugify(s):
    s = unicodedata.normalize('NFKD', s or '')
    s = ''.join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r'[^a-zA-Z0-9]+', '-', s).strip('-').lower()
    return s or 'prova'


def join_parts(parts):
    """Junta linhas de um enunciado, desfazendo hifenização de fim de linha."""
    out = ''
    for p in parts:
        p = norm(p)
        if not p:
            continue
        if out.endswith('-') and p[:1].islower():
            out = out[:-1] + p
        else:
            out = (out + ' ' + p) if out else p
    return out


def chave_linha(texto):
    return re.sub(r'#+', '#', re.sub(r'\d+', '#', texto.lower()))


def is_command(text):
    t = (text or '').strip()
    return bool(t) and len(t) <= 900 and bool(CMD_RE.search(t))


def split_command(text):
    """Separa 'texto de apoio + comando' que vieram no mesmo parágrafo."""
    ultimo = None
    for m in CMD_START.finditer(text or ''):
        i = m.start()
        j = i - 1
        while j >= 0 and text[j] == ' ':
            j -= 1
        if j < 0 or text[j] in '.?!:':
            ultimo = m
    if ultimo and ultimo.start() > 0:
        cabeca = text[:ultimo.start()].strip()
        cauda = text[ultimo.start():].strip()
        if len(cauda) > 15 and len(cabeca) > 20:
            return cabeca, cauda
    return '', text


def parse_pages(spec, page_count):
    """'1-20,25,30-32' -> [1..20, 25, 30..32] (1-based). Vazio -> todas."""
    if not spec:
        return list(range(1, page_count + 1))
    out = []
    for chunk in spec.split(','):
        chunk = chunk.strip()
        if not chunk:
            continue
        if '-' in chunk:
            a, b = chunk.split('-', 1)
            out.extend(range(int(a), int(b) + 1))
        else:
            out.append(int(chunk))
    return [p for p in out if 1 <= p <= page_count]


# ---------------------------------------------------------------- linhas
class Linha:
    __slots__ = ('text', 'x0', 'y0', 'x1', 'y1', 'page', 'band', 'size', 'base',
                 'letter')

    def __init__(self, text, x0, y0, x1, y1, page, band, size, base=0.0,
                 letter=False):
        self.text, self.x0, self.y0, self.x1, self.y1 = text, x0, y0, x1, y1
        self.page, self.band, self.size = page, band, size
        self.base = base
        # letra de alternativa vinda em span próprio ("A" | "texto"): a frase
        # "A partir dessa situação..." não é alternativa, mas tem a mesma forma.
        self.letter = letter

    @property
    def recuo(self):
        """A linha começa depois da margem da coluna (= continuação de item)."""
        return self.x0 > self.base + 6

    def __repr__(self):
        return f'<L p{self.page}{self.band} y{self.y0:.0f} {self.text[:40]!r}>'


def column_mid(page, default=None):
    """x da divisória entre colunas, achada pelas linhas verticais desenhadas."""
    default = default or page.rect.width / 2
    xs = []
    for d in page.get_drawings():
        r = d['rect']
        if r.width < 3 and r.height > page.rect.height * 0.3:
            xs.append((r.x0 + r.x1) / 2)
    internas = [x for x in xs if page.rect.width * 0.32 <= x <= page.rect.width * 0.68]
    return min(internas, key=lambda x: abs(x - default)) if internas else default


def page_lines(page, pno):
    """Linhas da página em ordem de leitura, com banda (coluna) e margem base."""
    spans, small = [], []
    for b in page.get_text('dict')['blocks']:
        if b['type'] != 0:
            continue
        for l in b['lines']:
            for s in l['spans']:
                txt = norm(s['text'])
                if not txt:
                    continue
                sp = dict(x0=s['bbox'][0], y0=s['bbox'][1],
                          x1=s['bbox'][2], y1=s['bbox'][3],
                          text=txt, size=round(s['size'], 1))
                if s['size'] >= MIN_SPAN:
                    spans.append(sp)
                elif s['size'] >= SCRIPT_MIN:
                    small.append(sp)
    if not spans:
        return []
    mid = column_mid(page)
    for sp in spans:
        sp['band'] = 'L' if sp['x0'] < mid else 'R'
    spans.sort(key=lambda s: (s['band'], s['y0'], s['x0']))

    # sub/sobrescritos: spans pequenos colados horizontalmente a um span de corpo
    for sp in small:
        melhor = None
        for sp2 in spans:
            gap = (sp['x0'] - sp2['x1']) if sp['x0'] >= sp2['x1'] else (sp2['x0'] - sp['x1'])
            if gap > SCRIPT_GAP or gap < -1.5:
                continue
            dv = abs((sp['y0'] + sp['y1']) / 2 - (sp2['y0'] + sp2['y1']) / 2)
            if dv > sp.get('size', 6) * 1.6:
                continue
            chave = (dv, abs(gap))
            if melhor is None or chave < melhor[0]:
                melhor = (chave, sp2)
        if melhor:
            sp['script'] = 'sup' if (sp['y0'] + sp['y1']) < (melhor[1]['y0'] + melhor[1]['y1']) else 'sub'
            sp['ancora'] = id(melhor[1])

    # linhas: spans de corpo agrupados por coluna e faixa vertical
    linhas = []
    for sp in spans:
        if linhas and linhas[-1]['band'] == sp['band'] and abs(linhas[-1]['y0'] - sp['y0']) < 2.8:
            linhas[-1]['spans'].append(sp)
        else:
            linhas.append(dict(band=sp['band'], y0=sp['y0'], spans=[sp]))
    # anexa scripts ao span ancora
    por_id = {id(sp): ln for ln in linhas for sp in ln['spans']}
    for sp in small:
        alvo = sp.get('ancora')
        if alvo and alvo in por_id:
            por_id[alvo]['spans'].append(sp)

    out = []
    for ln in linhas:
        sps = sorted(ln['spans'], key=lambda s: s['x0'])
        # A letra de alternativa vem num span próprio, na margem, e o texto no
        # span seguinte ("A" | "em menos de 45 dias."). Fundir os dois evita
        # perder a marca, que é o que separa enunciado de alternativa.
        juntos, marcada = [], False
        for sp in sps:
            anterior = juntos[-1] if juntos else None
            if (anterior is not None
                    and not sp.get('script') and not anterior.get('script')
                    and 0 <= sp['x0'] - anterior['x1'] < 4
                    and not marcada and len(juntos) == 1
                    and anterior['text'].strip() in tuple('ABCDE')):
                # é a letra da alternativa ("A" | " " | "I e III."): junta as
                # três partes para a linha virar "A I e III."
                marcada = True
                juntos[-1] = dict(anterior, x1=sp['x1'],
                                  text=anterior['text'].strip() + ' ' + sp['text'].strip())
                continue
            if not sp['text'].strip():
                continue                    # espaço entre spans não forma linha
            juntos.append(sp)
        txt, prev = '', None
        for sp in juntos:
            pedaco = sp['text']
            if sp.get('script') == 'sup':
                pedaco = pedaco.translate(SUP)
            elif sp.get('script') == 'sub':
                pedaco = pedaco.translate(SUB)
            if prev is None:
                txt += pedaco
            else:
                # Os offsets dos spans vêm sem o espaço entre palavras quando a
                # fonte muda no meio da linha ("substituída por" + "existisse").
                # Só junta direto quando os spans se sobrepõem de fato — e nunca
                # antes de pontuação ("germina" + ", sem prejuízo").
                gap = sp['x0'] - prev['x1']
                cola = gap < -2.0 or pedaco[:1] in ',.;:!?)»”’%'
                txt += ('' if cola else ' ') + pedaco
            prev = sp
        corpo_sps = [s for s in juntos if not s.get('script')] or juntos
        out.append(Linha(norm(txt), min(s['x0'] for s in juntos),
                         min(s['y0'] for s in juntos),
                         max(s['x1'] for s in juntos), max(s['y1'] for s in juntos),
                         pno, ln['band'], max(s['size'] for s in corpo_sps),
                         letter=marcada))

    out = _join_across_columns(out, mid)
    return out


def _join_across_columns(linhas, mid):
    """Rejunta linha de largura total que a divisória partiu em dois pedaços."""
    out, usados = [], set()
    for i, ln in enumerate(linhas):
        if i in usados:
            continue
        atual = ln
        while atual.x1 > mid + 2:
            achou = False
            for j, nxt in enumerate(linhas):
                if j in usados or nxt is atual or nxt.band == atual.band:
                    continue
                if abs(nxt.y0 - atual.y0) > 2.8 or abs(nxt.x0 - atual.x1) > 2:
                    continue
                atual = Linha(norm(atual.text + ' ' + nxt.text), atual.x0, atual.y0,
                              nxt.x1, max(atual.y1, nxt.y1), atual.page, atual.band,
                              atual.size, atual.base)
                usados.add(j)
                achou = True
                break
            if not achou:
                break
        out.append(atual)
    # restaura a ordem de leitura (a junção pode ter deixado pedaços soltos)
    ordem = {'L': 0, 'F': 1, 'R': 2}
    return sorted(out, key=lambda l: (l.page, ordem.get(l.band, 1), l.y0, l.x0))


def header_footer_set(doc, paginas):
    """Linhas de cabeçalho/rodapé, reconhecidas por repetição entre páginas."""
    vistos = {}
    for pno in paginas:
        page = doc[pno - 1]
        h = page.rect.height
        for l in page_lines(page, pno):
            if 0.055 * h < l.y0 < 0.94 * h or len(l.text) > 120:
                continue
            vistos.setdefault(chave_linha(l.text), set()).add(pno)
    limite = max(2, len(paginas) * 0.5)
    return {k for k, v in vistos.items() if len(v) >= limite}


def limpar_linhas(linhas, cabecalhos, debug=False):
    out = []
    for l in linhas:
        t = l.text
        if JUNK_RE.search(t) or PREAMBLE_RE.search(t) or BULLET_RE.match(t):
            if debug:
                print(f'   - descartada (instrução): {t[:70]}')
            continue
        if chave_linha(t) in cabecalhos:
            continue
        if len(t) < 2:
            continue
        out.append(l)
    return out


# ---------------------------------------------------------------- estrutura
def margens(linhas):
    """x da margem de cada coluna, no documento inteiro.

    O mínimo por documento, não por página: uma página em que a coluna começa
    depois de uma figura não deve virar a margem nova (era assim que "20
    litros." virava o item 20).
    """
    out = {}
    for l in linhas:
        if len(l.text) > 3:
            out[l.band] = min(out.get(l.band, l.x0), l.x0)
    return out


def classificar(l, margem):
    """Tipo da linha: qstart | num | heading | text | just."""
    t = l.text
    if JUST_RE.search(t):
        return 'just'
    if QSTART_RE.match(t):
        return 'qstart'
    if HEADING_RE.match(t) and len(t) < 60 and not FAIXA_RE.search(t):
        return 'heading'
    na_margem = l.x0 <= margem + 6
    if NUM_ONLY_RE.match(t) and na_margem and l.size <= 12:
        return 'num'          # item cuja assertiva é só figura
    m = NUMBER_RE.match(t)
    if m and 1 <= int(m.group(1)) <= 400:
        resto = m.group(2).strip()
        if FAIXA_RE.match(resto) or (resto and re.match(r'^[\d\sVF]+$', resto)):
            return 'text'
        if resto and not PROSE_START.match(resto[:1]):
            return 'text'
        if not resto:
            return 'num' if na_margem else 'text'
        # número em corpo menor que o texto = rótulo de item CEBRASPE
        if na_margem and l.size < 9.5:
            return 'num'
        if na_margem and not l.recuo:
            return 'num'
    return 'text'


def detectar_estilo(texto):
    if re.search(r'(?m)^Quest[ãa]o\s+\d+', texto, re.I):
        return 'choice'
    if re.search(r'(assinale a (alternativa|op[çc][ãa]o)|marcar a [úu]nica|'
                 r'[úu]nica (alternativa|op[çc][ãa]o))', texto, re.I):
        return 'choice'
    return 'ce'


def ler_questoes(linhas, estilo, debug=False):
    """Percorre as linhas montando prosa pendente e itens.

    Devolve (stream, avisos). O stream alterna ('prose', obj) e ('item', obj);
    os blocos são montados depois, em `agrupar_blocos`.
    """
    stream, avisos = [], []
    item, para = None, None
    secao = None
    justificando = False
    ultimo_n = None
    margem = margens(linhas)
    for l in linhas:
        l.base = margem.get(l.band, l.x0)

    def flush_para():
        nonlocal para
        if para and para['linhas']:
            para['texto'] = join_parts(para['linhas'])
            stream.append(('prose', para))
        para = None

    for l in linhas:
        tipo = classificar(l, margem.get(l.band, l.x0))
        if debug:
            print(f'   [{tipo:7}] p{l.page}{l.band} x={l.x0:6.1f} :: {l.text[:80]}')

        if tipo == 'heading':
            flush_para()
            item = None
            secao = norm(l.text).rstrip('.').title()
            stream.append(('section', dict(titulo=secao, page=l.page, band=l.band,
                                           y0=l.y0)))
            continue

        if tipo == 'just':
            # Justificativa oficial ("||A|| - _INCORRETA. ..."): não é enunciado
            # nem apoio. Fecha no `*/` e ignora tudo no meio — o texto da
            # justificativa costuma começar por número e viraria item falso.
            flush_para()
            item = None
            justificando = not JUST_FIM_RE.search(l.text)
            continue

        if justificando:
            justificando = not JUST_FIM_RE.search(l.text)
            continue

        if tipo in ('qstart', 'num'):
            m = (QSTART_RE if tipo == 'qstart' else NUMBER_RE).match(l.text)
            if m:
                n, resto = int(m.group(1)), norm(m.group(2))
            else:                       # "24" sozinho: item só-figura
                n, resto = int(l.text), ''
            # Assertiva começa por maiúscula/aspas/parêntese. "6 horas por dia,
            # conseguiram…" é frase de apoio/figura, não item.
            if resto and not PROSE_START.match(resto[:1]):
                item = None
                continue
            # O item seguinte é sempre n+1: número solto fora da sequência é
            # fragmento de tabela ou enumeração interna da questão.
            if ultimo_n is not None and n != ultimo_n + 1:
                item = None
                continue
            # salto de numeração plausível: 1..250
            if not (1 <= n <= 250):
                item = None
                continue
            flush_para()
            ultimo_n = n
            item = dict(n=n, secao=secao, page=l.page, band=l.band, y=l.y0, y1=l.y1,
                        x=l.x0, x1=l.x1, size=l.size, partes=[resto] if resto else [],
                        figura_apenas=not resto)
            stream.append(('item', item))
            continue

        # continuação do item: mesma coluna, logo abaixo. A referência é a
        # margem da coluna, não a posição do número: o item CEBRASPE começa na
        # margem e continua recuado, e o primeiro parágrafo às vezes entra
        # recuado. Alternativas (A–E) vão para outra lista.
        if item is not None and l.page == item['page'] and l.band == item['band']:
            perto = l.y0 >= item['y'] - 2 and (l.y0 - item['y1']) < l.size * 1.9
            margem_col = margem.get(l.band, item['x'])
            # Continuação de alternativa: a linha está recuada em relação à
            # letra da alternativa atual. Vem antes das outras regras porque a
            # letra e a continuação ficam na mesma faixa vertical.
            if perto and l.x0 >= margem_col - 2:
                item['partes'].append(l.text)
                item['y1'] = l.y1
                item['x1'] = l.x1
                continue
            # linha de tabela/opções presa ao item
            if perto and (TABLE_LINE_RE.match(l.text) or VF_ROW_RE.match(l.text)):
                item['partes'].append(l.text)
                item['y1'] = l.y1
                continue

        # parágrafo de apoio
        item = None
        juntado = (para is not None and l.band == para['band']
                   and -2 <= l.y0 - para['y1'] < l.size * 1.8
                   and abs(l.x0 - para['x']) <= 8)
        if juntado:
            para['linhas'].append(l.text)
            para['y1'] = l.y1
        else:
            flush_para()
            para = dict(secao=secao, page=l.page, band=l.band, y0=l.y0, y1=l.y1,
                        x=l.x0, linhas=[l.text])

    flush_para()
    _juntar_quebras(stream)
    return stream, avisos


DANGLING_RE = re.compile(r'(:|igual a|a seguir|seguir,)\s*$', re.I)


def _juntar_quebras(stream):
    """Enunciado que termina em ':' puxa a linha seguinte (tabela/figure/opções)."""
    for i, (kind, obj) in enumerate(stream):
        if kind != 'item' or i + 1 >= len(stream):
            continue
        k2, nxt = stream[i + 1]
        if k2 != 'prose' or nxt['page'] != obj['page']:
            continue
        texto = join_parts(obj['partes'])
        if not DANGLING_RE.search(texto) or nxt['y0'] - obj['y1'] > 60:
            continue
        obj['partes'].append(nxt['texto'])
        obj['y1'] = nxt['y1']
        stream[i + 1] = ('usado', nxt)


def agrupar_blocos(stream):
    """Agrupa itens em blocos (apoio + comando), por seção e sequência."""
    blocos = []
    pendentes = []
    atual = None
    ultimo_n = None

    for kind, obj in stream:
        if kind == 'usado':
            continue
        if kind == 'section':
            pendentes = []
            atual = None
            ultimo_n = None
            continue
        if kind == 'prose':
            pendentes.append(obj)
            continue
        n = obj['n']
        reinicia = atual is None or pendentes or (ultimo_n is not None and n != ultimo_n + 1)
        if reinicia:
            atual = dict(items=[], pendentes=pendentes, secao=obj['secao'])
            blocos.append(atual)
            pendentes = []
        atual['items'].append(obj)
        ultimo_n = n

    out = []
    for b in blocos:
        paragrafos = [p['texto'] for p in b['pendentes'] if p.get('texto')]
        comando = ''
        if paragrafos and is_command(paragrafos[-1]):
            cabeca, cauda = split_command(paragrafos[-1])
            comando = cauda
            if cabeca:
                paragrafos[-1] = cabeca
            else:
                paragrafos.pop()
        primeiro = b['items'][0]
        bloco = dict(id=f'b{len(out) + 1}', fromN=primeiro['n'],
                     toN=b['items'][-1]['n'], command=comando,
                     support='\n\n'.join(paragrafos), images=[],
                     page=primeiro['page'], band=primeiro['band'], y=primeiro['y'],
                     secao=b['secao'])
        bloco['_items'] = b['items']
        out.append(bloco)
    # Bloco sem comando é continuação do anterior (virada de coluna/página), e
    # também quando o título de disciplina cortou o bloco no meio: na PRF 2019
    # "DIREITO" aparece entre os itens 104 e 105 do mesmo texto de apoio.
    merged = []
    for b in out:
        if (not b['command'] and not b['images'] and merged
                and merged[-1]['toN'] == b['fromN'] - 1):
            merged[-1]['toN'] = b['toN']
            merged[-1]['_items'].extend(b['_items'])
            if b['support']:
                merged[-1]['support'] = '\n\n'.join(
                    x for x in (merged[-1]['support'], b['support']) if x)
            continue
        merged.append(b)
    for i, b in enumerate(merged):
        b['id'] = f'b{i + 1}'
    return merged



# ---------------------------------------------------------------- figuras
def _desenho_de_figura(d, page):
    """Desenho que pode ser parte de uma figura (não régua/moldura de página)."""
    r = d['rect']
    h = page.rect.height
    if r.height < 2.5 or r.width < 2.5:
        return False                       # régua: separador, não figura
    if r.y0 < 0.06 * h or r.y1 > 0.95 * h:
        return False                       # faixa de cabeçalho/rodapé
    if r.height > h * 0.85 or r.width > page.rect.width * 0.95:
        return False                       # moldura da página/coluna
    if r.width < 4 and r.height > h * 0.4:
        return False                       # divisória de coluna
    return True


def recortar_figuras(page, pno, out_dir, prefixo):
    """Recorta imagens embutidas e desenhos vetoriais -> metadados."""
    if out_dir is None:
        return []
    os.makedirs(out_dir, exist_ok=True)
    area = page.rect.width * page.rect.height
    regioes = [tuple(info['bbox']) for info in page.get_image_info()]
    desenhos = [d['rect'] for d in page.get_drawings() if _desenho_de_figura(d, page)]
    while desenhos:
        base = desenhos.pop()
        x0, y0, x1, y1 = base.x0, base.y0, base.x1, base.y1
        mudou = True
        while mudou:
            mudou = False
            for d in list(desenhos):
                if (d.x0 <= x1 + 6 and d.x1 >= x0 - 6
                        and d.y0 <= y1 + 6 and d.y1 >= y0 - 6):
                    x0, y0 = min(x0, d.x0), min(y0, d.y0)
                    x1, y1 = max(x1, d.x1), max(y1, d.y1)
                    desenhos.remove(d)
                    mudou = True
        regioes.append((x0, y0, x1, y1))

    # a figura agrupada precisa ter corpo de figura, não uma caixa de texto
    aceitas = []
    for r in sorted(regioes, key=lambda r: -((r[2] - r[0]) * (r[3] - r[1]))):
        largura, altura = r[2] - r[0], r[3] - r[1]
        if largura < 60 or altura < 25:
            continue
        fracao = (largura * altura) / area
        if fracao < 0.008 or fracao > 0.9:
            continue
        # a figura agrupada precisa ter corpo de figura, não uma tarja de título
        if altura < 0.06 * page.rect.height and r[1] < 0.15 * page.rect.height:
            continue
        if any(_sobrepoe(r, a) and _contido(r, a) for a in aceitas):
            continue
        aceitas.append(r)

    saida = []
    for x0, y0, x1, y1 in aceitas:
        nome = f'{prefixo}_p{pno}_{int(x0)}_{int(y0)}.png'
        page.get_pixmap(clip=fitz.Rect(x0, y0, x1, y1), dpi=160).save(
            os.path.join(out_dir, nome))
        saida.append(dict(src=f'figuras/{nome}', w=int(x1 - x0), h=int(y1 - y0),
                          x=int(x0), y=int(y0), page=pno,
                          band='L' if (x0 + x1) / 2 < page.rect.width / 2 else 'R',
                          rect=(x0, y0, x1, y1)))
    return saida


def _sobrepoe(a, b):
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def _contido(a, b):
    return a[0] >= b[0] - 2 and a[1] >= b[1] - 2 and a[2] <= b[2] + 2 and a[3] <= b[3] + 2


def anexar_figuras(blocos, figuras):
    """Cada figura vai para o primeiro item que vem depois dela na ordem de leitura.

    A figura fica na coluna/página em que foi impressa, mas o bloco a que ela
    pertence pode ter começado antes (item 24 cuja assertiva é a própria figura,
    logo abaixo dela). Por isso a âncora é o **item seguinte**, não o bloco.
    """
    ordem = {'L': 0, 'F': 1, 'R': 2}

    def pos_item(it):
        return (it['page'], ordem.get(it['band'], 1), it['y'])

    for img in figuras:
        pos_fig = (img['page'], ordem.get(img['band'], 1), img['rect'][1])
        melhor = None
        for b in blocos:
            for it in b.get('_items') or []:
                p = pos_item(it)
                if p[0] < pos_fig[0] or (p[0] == pos_fig[0] and p[1:] < pos_fig[1:]):
                    continue
                if melhor is None or p < melhor[0]:
                    melhor = (p, b)
        alvo = melhor[1] if melhor else None
        if alvo is None and blocos:
            # figura depois do último item: fica no último bloco do caderno
            alvo = max(blocos, key=lambda b: pos_item(b['_items'][-1]))
        if alvo is None:
            continue
        alvo['images'].append({k: img[k] for k in ('src', 'w', 'h', 'x', 'y')})


# ---------------------------------------------------------------- gabarito
def _agrupar_por_y(page, tol=3.0):
    por_y = {}
    for w in page.get_text('words'):
        if norm(w[4]):
            por_y.setdefault(round(w[1] / tol) * tol, []).append(w)
    return [sorted(por_y[y], key=lambda w: w[0]) for y in sorted(por_y)]


def ler_gabarito_pdf(path):
    """Gabarito em PDF separado -> {n: 'C'|'E'|'A'..'E'|'X'}.

    Aceita tabela de duas linhas (números em cima, letras embaixo), pares
    "1 C 2 E" na mesma linha e padrões textuais "1 - C"/"Gabarito: A".
    """
    gab = {}
    doc = fitz.open(path)
    try:
        for page in doc:
            linhas = _agrupar_por_y(page)
            for i, linha in enumerate(linhas):
                tokens = [norm(w[4]) for w in linha]
                # pares intercalados
                if len(tokens) >= 4 and len(tokens) % 2 == 0:
                    pares, ok = {}, True
                    for k in range(0, len(tokens), 2):
                        if not tokens[k].isdigit() or tokens[k + 1] not in LETRAS_GABARITO:
                            ok = False
                            break
                        pares[int(tokens[k])] = tokens[k + 1]
                    if ok and pares:
                        for n, v in pares.items():
                            gab[n] = 'X' if v in ANULADO else v
                        continue
                # linha de números seguida de linha de letras
                nums = [w for w in linha if norm(w[4]).isdigit()]
                if len(nums) < 5:
                    continue
                for j in range(i + 1, min(i + 4, len(linhas))):
                    prox = linhas[j]
                    if abs(prox[0][1] - linha[0][1]) > 45:
                        continue
                    letras = sorted([w for w in prox
                                     if norm(w[4]) in LETRAS_GABARITO],
                                    key=lambda w: w[0])
                    if len(letras) < len(nums):
                        continue
                    for w_n, w_l in zip(nums, letras):
                        n, v = int(norm(w_n[4])), norm(w_l[4])
                        gab[n] = 'X' if v in ANULADO else v
                    break
        texto = '\n'.join(p.get_text('text') for p in doc)
        for m in re.finditer(r'(?m)^\s*(\d{1,3})\s*[-–.:)]\s*([CEX])\b', texto):
            n, v = int(m.group(1)), m.group(2)
            gab.setdefault(n, 'X' if v in ANULADO else v)
        for m in re.finditer(r'(?m)^\s*(\d{1,3})\s+([CEX])\b', texto):
            n, v = int(m.group(1)), m.group(2)
            gab.setdefault(n, 'X' if v in ANULADO else v)
        for m in re.finditer(
                r'Quest[ãa]o\s*(\d{1,3})[^\n]{0,200}?(?:Gabarito|Resposta)\s*[:\-–]?\s*([A-E])\b',
                texto, re.I | re.S):
            gab.setdefault(int(m.group(1)), m.group(2).upper())
    finally:
        doc.close()
    return gab


# ---------------------------------------------------------------- disciplinas
def detectar_disciplinas(stream):
    """Faixas [ini, fim, nome] a partir dos títulos de seção do caderno.

    Título que é só divisão do caderno ("BLOCO I", "CONHECIMENTOS GERAIS") não
    nomeia disciplina: a faixa continua aberta e quem fecha é o próximo título
    de disciplina.
    """
    faixas = []
    atual = None
    ultimo = 0
    for kind, obj in stream:
        if kind == 'section':
            if SECAO_RE.match(obj['titulo']) or SECAO_RE.match(obj['titulo'].upper()):
                continue
            if atual:
                atual[1] = ultimo
                faixas.append(atual)
            atual = [ultimo + 1, None, obj['titulo']]
        elif kind == 'item':
            ultimo = obj['n']
    if atual:
        atual[1] = ultimo
        faixas.append(atual)
    return [f for f in faixas if f[1] and f[1] >= f[0]]


def disciplina_em(faixas, n):
    for a, b, nome in faixas:
        if a <= n <= b:
            return nome
    return 'Geral'


# ---------------------------------------------------------------- montagem
def montar_exame(pdf_path, key_path=None, paginas=None, out_dir=None,
                 imagens=True, meta_extra=None, subjects_path=None, debug=False):
    meta_extra = meta_extra or {}
    doc = fitz.open(pdf_path)
    avisos = []
    try:
        if doc.needs_pass:
            raise SystemExit('PDF protegido por senha: remova a proteção antes de extrair.')
        paginas = parse_pages(paginas, doc.page_count)
        sem_texto = [p for p in paginas
                     if len(norm(doc[p - 1].get_text('text'))) < 80]
        if sem_texto and len(sem_texto) == len(paginas):
            raise SystemExit(
                'O PDF não tem camada de texto (digitalização). Faça OCR antes:\n'
                '  ocrmypdf entrada.pdf saida.pdf   (ou --force-ocr)')
        if sem_texto:
            avisos.append(f'páginas sem camada de texto ignoradas: {sem_texto[:12]}')
            paginas = [p for p in paginas if p not in sem_texto]
        if not paginas:
            raise SystemExit('nenhuma página com texto para extrair')

        cabecalhos = header_footer_set(doc, paginas)
        prefixo = slugify(os.path.splitext(os.path.basename(pdf_path))[0])
        linhas, figuras = [], []
        for pno in paginas:
            page = doc[pno - 1]
            linhas.extend(limpar_linhas(page_lines(page, pno), cabecalhos, debug))
            if imagens and out_dir:
                figuras.extend(recortar_figuras(page, pno, os.path.join(out_dir, 'figuras'),
                                                prefixo))

        texto_paginas = '\n'.join(doc[p - 1].get_text('text') for p in paginas)
        estilo = detectar_estilo(texto_paginas)

        if subjects_path:
            with open(subjects_path, encoding='utf-8') as f:
                faixas = json.load(f)
        else:
            faixas = []

        # Múltipla escolha tem motor próprio: o layout A–E não tem blocos de
        # apoio/comando e a corrida de letras é o que separa enunciado de
        # alternativa. Ver choice_parser.py.
        if estilo == 'choice':
            return _montar_choice(pdf_path, doc, paginas, out_dir, imagens,
                                  meta_extra, key_path, faixas, subjects_path,
                                  avisos, prefixo, debug)

        stream, avisos2 = ler_questoes(linhas, estilo, debug)
        avisos.extend(avisos2)

        blocos = agrupar_blocos(stream)
        anexar_figuras(blocos, figuras)

        if not faixas:
            faixas = detectar_disciplinas(stream)

        gabarito = ler_gabarito_pdf(key_path) if key_path else {}

        questions = []
        for b in blocos:
            for it in b['_items']:
                enunciado, options = join_parts(it['partes']), []
                q = dict(n=it['n'], subject=disciplina_em(faixas, it['n']),
                         blockId=b['id'], statement=enunciado)
                if options:
                    q['options'] = options
                resp = gabarito.get(it['n'])
                if resp == 'X':
                    q['annulled'] = True
                elif resp:
                    q['answer'] = resp
                if it['figura_apenas'] and b['images']:
                    q['figureOnly'] = True
                questions.append(q)
        for b in blocos:
            b.pop('_items', None)
            b.pop('band', None)
            b.pop('y', None)
            b.pop('page', None)
            b.pop('secao', None)

        total = max([q['n'] for q in questions], default=0)
        exame = dict(
            id=prefixo,
            kind='structured',
            board=meta_extra.get('board', 'CEBRASPE'),
            title=meta_extra.get('title') or os.path.basename(pdf_path),
            subtitle=meta_extra.get('subtitle', ''),
            year=meta_extra.get('year'),
            cargo=meta_extra.get('cargo'),
            source=os.path.basename(pdf_path),
            timeLimitMinutes=meta_extra.get('timeLimitMinutes'),
            format='choice' if any(q.get('options') for q in questions) else 'ce',
            itemCount=total,
            subjectRanges=faixas,
            answerCount=sum(1 for q in questions if q.get('answer')),
            annulledCount=sum(1 for q in questions if q.get('annulled')),
            hasKey=bool(gabarito),
            blocks=blocos,
            questions=questions,
            extraction=dict(tool='extract_questions.py', version=VERSION,
                            pdf=os.path.basename(pdf_path),
                            key=os.path.basename(key_path) if key_path else None,
                            pages=[paginas[0], paginas[-1]] if paginas else [],
                            style=estilo, warnings=avisos),
        )
        return exame
    finally:
        doc.close()


def _montar_choice(pdf_path, doc, paginas, out_dir, imagens, meta_extra, key_path,
                   faixas, subjects_path, avisos, prefixo, debug):
    """Exame de múltipla escolha: itens soltos, sem blocos de apoio."""
    import choice_parser as CP

    caderno = CP.Caderno(pdf_path, prefixo,
                         os.path.join(out_dir, 'figuras') if (imagens and out_dir) else None,
                         doc=doc)
    itens = caderno.parse(paginas, faixas or None)
    avisos.extend(caderno.warnings)

    if not faixas:
        faixas = _faixas_por_secao(doc, paginas, itens, CP)
    for q in itens:
        q['subject'] = _disciplina_choice(faixas, q['n'])

    gabarito = {}
    if key_path:
        try:
            gabarito, anulados = CP.read_choice_key(key_path)
        except Exception as e:  # noqa: BLE001 - gabarito é opcional
            avisos.append(f'gabarito não lido ({e}); seguindo sem ele')
            gabarito, anulados = {}, set()
        for n in anulados:
            gabarito[n] = 'X'

    questions = []
    for it in itens:
        q = dict(n=it['n'], subject=it.get('subject') or 'Geral',
                 blockId='b1', statement=it.get('statement', ''))
        if it.get('options'):
            q['options'] = it['options']
        if it.get('images'):
            q['images'] = it['images']
        resp = gabarito.get(it['n'])
        if resp == 'X':
            q['annulled'] = True
        elif resp:
            q['answer'] = resp
        questions.append(q)

    blocos = [dict(id='b1', fromN=1, toN=max([q['n'] for q in questions] or [0]),
                   command='', support='', images=[])] if questions else []

    total = max([q['n'] for q in questions], default=0)
    return dict(
        id=prefixo,
        kind='structured',
        board=meta_extra.get('board', 'CEBRASPE'),
        title=meta_extra.get('title') or os.path.basename(pdf_path),
        subtitle=meta_extra.get('subtitle', ''),
        year=meta_extra.get('year'),
        cargo=meta_extra.get('cargo'),
        source=os.path.basename(pdf_path),
        timeLimitMinutes=meta_extra.get('timeLimitMinutes'),
        format='choice',
        itemCount=total,
        subjectRanges=[f for f in faixas if f[1] is not None],
        answerCount=sum(1 for q in questions if q.get('answer')),
        annulledCount=sum(1 for q in questions if q.get('annulled')),
        hasKey=bool(gabarito),
        blocks=blocos,
        questions=questions,
        extraction=dict(tool='extract_questions.py', version=VERSION,
                        pdf=os.path.basename(pdf_path),
                        key=os.path.basename(key_path) if key_path else None,
                        pages=[paginas[0], paginas[-1]] if paginas else [],
                        style='choice', warnings=avisos),
    )


def _faixas_por_secao(doc, paginas, itens, CP):
    """Faixas de disciplina pelos títulos de seção ("-- NOÇÕES DE DIREITO --").

    A seção abre na ordem de leitura; a disciplina vale do primeiro item que
    vem depois dela até o item anterior à seção seguinte.
    """
    ini_por_secao = []      # [(n do primeiro item, título)]
    secao = None
    for col in CP.columns(doc, paginas):
        for ln in col['lines']:
            m = CP.SECTION_RE.match(ln['text'])
            if m and len(m.group(1)) < 70:
                secao = (titulo_secao(m.group(1)), None)
                continue
            q = CP.QSTART_RE.match(ln['text'])
            if q and secao and secao[1] is None:
                ini_por_secao.append((int(q.group(1)), secao[0]))
                secao = (secao[0], int(q.group(1)))
    if not ini_por_secao:
        return []
    ultimo = itens[-1]['n'] if itens else 0
    faixas = []
    for i, (ini, titulo) in enumerate(ini_por_secao):
        fim = (ini_por_secao[i + 1][0] - 1) if i + 1 < len(ini_por_secao) else ultimo
        if fim >= ini:
            faixas.append([ini, fim, titulo])
    return faixas


def _disciplina_choice(faixas, n):
    for a, b, nome in faixas:
        if b is not None and a <= n <= b:
            return nome
    return 'Geral'


def validar(exame):
    """Invariantes de um exame extraído. Devolve lista de problemas."""
    problemas = []
    qs = exame.get('questions') or []
    nums = [q['n'] for q in qs]
    total = exame.get('itemCount') or 0
    if total and nums != list(range(1, total + 1)):
        faltando = sorted(set(range(1, total + 1)) - set(nums))
        dup = sorted({n for n in nums if nums.count(n) > 1})
        problemas.append(f'numeração: {len(nums)}/{total} itens; '
                         f'faltando {faltando[:12]}; duplicados {dup[:8]}')
    ids = {b['id'] for b in exame.get('blocks') or []}
    escolha = exame.get('format') == 'choice'
    for q in qs:
        if q.get('blockId') not in ids:
            problemas.append(f"item {q['n']} aponta para bloco inexistente")
        if not q.get('statement') and not q.get('figureOnly'):
            problemas.append(f"item {q['n']} sem enunciado")
        elif len(q.get('statement') or '') < 15 and not q.get('figureOnly'):
            problemas.append(f"item {q['n']} com enunciado curto")
        if escolha:
            letras = [o['key'] for o in q.get('options') or []]
            if letras != list('ABCDE'):
                problemas.append(f"item {q['n']}: alternativas {letras} (esperado A-E)")
            if q.get('answer') and q['answer'] not in list('ABCDE'):
                problemas.append(f"item {q['n']}: gabarito {q['answer']!r} fora de A-E")
        elif exame.get('hasKey') and not q.get('answer') and not q.get('annulled'):
            problemas.append(f"item {q['n']} sem gabarito e sem marca de anulado")
    for b in exame.get('blocks') or []:
        if escolha:
            continue        # múltipla escolha não tem bloco de apoio/comando
        if not b.get('command') and not b.get('support') and not b.get('images'):
            problemas.append(f"bloco {b['id']} vazio")
        if b['fromN'] > b['toN']:
            problemas.append(f"bloco {b['id']} com faixa invertida")
        for im in b.get('images') or []:
            if not any(im['src'] in q.get('images', []) for q in []):
                pass
    return problemas


# ---------------------------------------------------------------- markdown
def para_markdown(exame):
    """Markdown para revisão. O gabarito fica no fim, não colado na questão."""
    linhas = [f"# {exame.get('title') or exame['id']}"]
    if exame.get('subtitle'):
        linhas += ['', f"_{exame['subtitle']}_"]
    linhas.append('')

    meta = [f"**Prova:** {exame['id']}"]
    if exame.get('year'):
        meta.append(f"**Ano:** {exame['year']}")
    if exame.get('cargo'):
        meta.append(f"**Cargo:** {exame['cargo']}")
    meta.append(f"**Itens:** {exame['itemCount']}")
    if exame.get('hasKey'):
        meta.append(f"**Com gabarito:** {exame['answerCount']}")
    if exame.get('annulledCount'):
        meta.append(f"**Anulados:** {exame['annulledCount']}")
    linhas += ['  \n'.join(meta), '']
    if exame.get('hasKey'):
        linhas += ['> Gabarito no fim do arquivo, após a seção **Gabarito**.', '']

    por_bloco = {}
    for q in exame.get('questions') or []:
        por_bloco.setdefault(q.get('blockId'), []).append(q)

    for b in exame.get('blocks') or []:
        if b.get('support'):
            linhas += ['> ' + b['support'].replace('\n', '\n> '), '']
        for im in b.get('images') or []:
            linhas += [f"![figura]({im['src']})", '']
        if b.get('command'):
            linhas += [f"**{b['command']}**", '']
        for q in por_bloco.get(b['id'], []):
            linhas.append(f"**{q['n']}.** " +
                          ('_(item cuja assertiva é a figura acima)_'
                           if q.get('figureOnly') else q.get('statement', '')))
            if q.get('subject') and q['subject'] != 'Geral':
                linhas.append(f"  \n_{q['subject']}_")
            linhas.append('')
            for o in q.get('options') or []:
                linhas.append(f"- **{o['key']})** {o['text']}")
            if q.get('options'):
                linhas.append('')

    if exame.get('hasKey'):
        linhas += ['---', '', '## Gabarito', '']
        respostas = []
        for q in exame.get('questions') or []:
            if q.get('annulled'):
                respostas.append(f"{q['n']} X")
            elif q.get('answer'):
                respostas.append(f"{q['n']} {q['answer']}")
        por_linha = 10
        for i in range(0, len(respostas), por_linha):
            linhas.append('| ' + ' | '.join(respostas[i:i + por_linha]) + ' |')
            linhas.append('|' + '---|' * len(respostas[i:i + por_linha]))
        linhas.append('')
    return '\n'.join(linhas).rstrip() + '\n'


# ---------------------------------------------------------------- CLI
def main(argv=None):
    ap = argparse.ArgumentParser(
        description='Extrai questões de provas de concurso em PDF para JSON/Markdown.')
    ap.add_argument('pdf', help='caderno da prova (PDF com camada de texto)')
    ap.add_argument('--key', help='PDF com o gabarito oficial (opcional)')
    ap.add_argument('--pages', help='páginas a ler, ex.: 2-10,15 (1-based; padrão: todas)')
    ap.add_argument('--format', choices=('json', 'md', 'both'), default='both',
                    help='o que gravar (padrão: both)')
    ap.add_argument('--out', help='pasta de saída (padrão: <id-da-prova>/)')
    ap.add_argument('--no-images', action='store_true', help='não recortar figuras/tabelas')
    ap.add_argument('--subjects', help='JSON com as faixas de disciplina [[ini,fim,"nome"]]')
    ap.add_argument('--title', help='título da prova')
    ap.add_argument('--cargo', help='cargo da prova')
    ap.add_argument('--year', type=int, help='ano da prova')
    ap.add_argument('--check', action='store_true', help='só valida e relata; não grava')
    ap.add_argument('--debug', action='store_true', help='mostra as linhas classificadas')
    args = ap.parse_args(argv)

    if not os.path.isfile(args.pdf):
        sys.exit(f'PDF não encontrado: {args.pdf}')
    if args.key and not os.path.isfile(args.key):
        sys.exit(f'gabarito não encontrado: {args.key}')

    pid = slugify(os.path.splitext(os.path.basename(args.pdf))[0])
    out_dir = args.out or pid
    if not args.check:
        os.makedirs(out_dir, exist_ok=True)

    exame = montar_exame(
        args.pdf, key_path=args.key, paginas=args.pages,
        out_dir=None if (args.no_images or args.check) else out_dir,
        imagens=not args.no_images,
        meta_extra=dict(title=args.title, cargo=args.cargo, year=args.year),
        subjects_path=args.subjects, debug=args.debug)

    problemas = validar(exame)
    for w in exame['extraction']['warnings']:
        print('aviso:', w)
    for p in problemas:
        print('ERRO:', p)
    print(f"itens={exame['itemCount']} blocos={len(exame['blocks'])} "
          f"gabaritos={exame['answerCount']} anulados={exame['annulledCount']} "
          f"formato={exame['format']} disciplinas={len(exame['subjectRanges'])}")

    if args.check:
        print('ok (sem escrever)' if not problemas else 'falhou')
        return 1 if problemas else 0

    if args.format in ('json', 'both'):
        destino = os.path.join(out_dir, exame['id'] + '.json')
        with open(destino, 'w', encoding='utf-8') as f:
            json.dump(exame, f, ensure_ascii=False, indent=1)
            f.write('\n')
        print('gravado:', destino)
    if args.format in ('md', 'both'):
        destino = os.path.join(out_dir, exame['id'] + '.md')
        with open(destino, 'w', encoding='utf-8') as f:
            f.write(para_markdown(exame))
        print('gravado:', destino)
    return 1 if problemas else 0


if __name__ == '__main__':
    sys.exit(main())
