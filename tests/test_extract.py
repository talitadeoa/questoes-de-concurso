#!/usr/bin/env python3
"""Testes das partes puras do extrator (rodam sem PDF)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), 'skills', 'questoes-de-concurso', 'scripts'))

import choice_parser as CP          # noqa: E402
import extract_questions as E       # noqa: E402


class TestNormalizacao(unittest.TestCase):
    def test_colapsa_espacos(self):
        self.assertEqual(E.norm('  a   b \n c '), 'a b c')

    def test_ligadura_e_normalizada(self):
        # ﬁ (liga��ão tipográfica) vira "fi"
        self.assertEqual(E.norm('ﬁm'), 'fim')

    def test_digitos_de_fonte_quebrada(self):
        # CESPE 2004/2008: spans de controle 0x01..0x0A são dígitos 1..9,0
        self.assertEqual(E.norm('\x01\x02'), '12')

    def test_hifenizacao_de_fim_de_linha(self):
        self.assertEqual(E.join_parts(['consti-', 'tucional']), 'constitucional')

    def test_nao_desfaz_hifen_legitimo(self):
        self.assertEqual(E.join_parts(['guarda-', 'Municipal']), 'guarda- Municipal')


class TestTituloDeSecao(unittest.TestCase):
    def test_preposicao_minuscula(self):
        self.assertEqual(E.titulo_secao('NOÇÕES DE DIREITO'), 'Noções de Direito')

    def test_primeira_palavra_maiuscula(self):
        self.assertEqual(E.titulo_secao('DIREITO CONSTITUCIONAL'), 'Direito Constitucional')


class TestSlug(unittest.TestCase):
    def test_acento_e_espaco(self):
        self.assertEqual(E.slugify('Prova PRF 2021 — Agente'), 'prova-prf-2021-agente')

    def test_vazio(self):
        self.assertEqual(E.slugify(''), 'prova')


class TestCorridaDeAlternativas(unittest.TestCase):
    def test_corrida_completa(self):
        letras = [(0, 'A'), (1, 'B'), (2, 'C'), (3, 'D'), (4, 'E')]
        self.assertEqual([l for _p, l in CP._longest_run(letras)], list('ABCDE'))

    def test_a_sozinho_nao_e_alternativa(self):
        # "A oração ..." abrindo frase não é prova de múltipla escolha
        self.assertEqual(CP._longest_run([(0, 'A')]), [])

    def test_recomeco_descarta_corrida_curta(self):
        letras = [(0, 'A'), (1, 'A'), (2, 'B'), (3, 'C'), (4, 'D'), (5, 'E')]
        run = CP._longest_run(letras)
        self.assertEqual([l for _p, l in run], list('ABCDE'))
        self.assertEqual(run[0][0], 1)

    def test_corrida_incompleta_serve(self):
        # A–D sem E ainda separa enunciado de alternativas
        self.assertEqual(
            [l for _p, l in CP._longest_run([(0, 'A'), (1, 'B'), (2, 'C'), (3, 'D')])],
            list('ABCD'))


class TestValidacao(unittest.TestCase):
    def _exame(self, **kw):
        base = dict(id='x', format='ce', itemCount=2, hasKey=False,
                    blocks=[dict(id='b1', fromN=1, toN=2, command='Julgue.',
                                 support='', images=[])],
                    questions=[dict(n=1, blockId='b1', statement='Assertiva um bem longa.'),
                               dict(n=2, blockId='b1', statement='Assertiva dois bem longa.')])
        base.update(kw)
        return base

    def test_exame_bom_nao_tem_problema(self):
        self.assertEqual(E.validar(self._exame()), [])

    def test_buraco_na_numeracao(self):
        ex = self._exame(questions=[dict(n=1, blockId='b1',
                                         statement='Assertiva um bem longa.'),
                                    dict(n=3, blockId='b1',
                                         statement='Assertiva três bem longa.')])
        self.assertTrue(any('numeração' in p for p in E.validar(ex)))

    def test_item_sem_enunciado(self):
        ex = self._exame(questions=[dict(n=1, blockId='b1', statement=''),
                                    dict(n=2, blockId='b1',
                                         statement='Assertiva dois bem longa.')])
        self.assertTrue(any('item 1 sem enunciado' in p for p in E.validar(ex)))

    def test_bloco_inexistente(self):
        ex = self._exame(questions=[dict(n=1, blockId='b9',
                                         statement='Assertiva um bem longa.'),
                                    dict(n=2, blockId='b1',
                                         statement='Assertiva dois bem longa.')])
        self.assertTrue(any('inexistente' in p for p in E.validar(ex)))

    def test_gabarito_fora_das_letras(self):
        ex = self._exame(format='choice', questions=[
            dict(n=1, blockId='b1', statement='Questão um bem longa.',
                 options=[dict(key=k, text='x') for k in 'ABCDE'], answer='F'),
            dict(n=2, blockId='b1', statement='Questão dois bem longa.',
                 options=[dict(key=k, text='x') for k in 'ABCDE'], answer='A')])
        self.assertTrue(any('fora de A-E' in p for p in E.validar(ex)))

    def test_multipla_escolha_nao_exige_bloco(self):
        # escolha não tem apoio/comando: bloco vazio não é erro nesse formato
        ex = self._exame(format='choice',
                         blocks=[dict(id='b1', fromN=1, toN=2,
                                      command='', support='', images=[])],
                         questions=[
                             dict(n=1, blockId='b1', statement='Questão um bem longa.',
                                  options=[dict(key=k, text='x') for k in 'ABCDE']),
                             dict(n=2, blockId='b1', statement='Questão dois bem longa.',
                                  options=[dict(key=k, text='x') for k in 'ABCDE'])])
        self.assertEqual(E.validar(ex), [])


class TestFaixas(unittest.TestCase):
    def test_disciplina_no_intervalo(self):
        faixas = [[1, 20, 'Português'], [21, 40, 'Direito']]
        self.assertEqual(E.disciplina_em(faixas, 1), 'Português')
        self.assertEqual(E.disciplina_em(faixas, 20), 'Português')
        self.assertEqual(E.disciplina_em(faixas, 21), 'Direito')
        self.assertEqual(E.disciplina_em(faixas, 99), 'Geral')

    def test_secao_nao_e_disciplina(self):
        # "BLOCO I" divide o caderno mas não nomeia disciplina
        self.assertTrue(E.SECAO_RE.match('BLOCO II'))
        self.assertTrue(E.SECAO_RE.match('CONHECIMENTOS GERAIS'))
        self.assertFalse(E.SECAO_RE.match('Noções de Direito'))


class TestMarkdown(unittest.TestCase):
    def test_gabarito_no_fim(self):
        ex = dict(id='x', title='Prova X', itemCount=1, hasKey=True,
                  answerCount=1, annulledCount=0, subjectRanges=[],
                  blocks=[dict(id='b1', fromN=1, toN=1, command='Julgue.',
                               support='', images=[])],
                  questions=[dict(n=1, blockId='b1', subject='Geral',
                                  statement='Assertiva.', answer='C')])
        md = E.para_markdown(ex)
        self.assertLess(md.index('Assertiva.'), md.index('## Gabarito'))
        self.assertIn('1 C', md)

    def test_item_anulado_marcado_como_x(self):
        ex = dict(id='x', title='Prova X', itemCount=1, hasKey=True,
                  answerCount=0, annulledCount=1, subjectRanges=[],
                  blocks=[dict(id='b1', fromN=1, toN=1, command='Julgue.',
                               support='', images=[])],
                  questions=[dict(n=1, blockId='b1', subject='Geral',
                                  statement='Assertiva.', annulled=True)])
        self.assertIn('1 X', E.para_markdown(ex))


if __name__ == '__main__':
    unittest.main()
