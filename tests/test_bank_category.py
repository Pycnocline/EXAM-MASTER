import json
from pathlib import Path
import tempfile
import unittest

import app as exam_app
import db


class BankCategoryTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / 'test.db'
        exam_app.app.config.update(
            TESTING=True,
            DATABASE=str(self.db_path),
            SEED_CSV=None,
            SECRET_KEY='test-secret',
        )
        with exam_app.app.app_context():
            db.init_db()
        self.client = exam_app.app.test_client()
        self.client.post('/register', data={'username': 'pilot', 'password': 'password123', 'confirm_password': 'password123'})
        self.client.post('/login', data={'username': 'pilot', 'password': 'password123'})

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_feizhiyi_bank_category_and_filtering(self):
        raw_payload = [
            {
                'id': 1001,
                'section_name': '飞机一般知识',
                'bank_category': '必做题',
                'business_tag_ids': [2],
                'code': 'REQ001',
                'type': 1,
                'stem': {'text': 'Required Q1?\r\nLine2', 'translate': '必做题1', 'images': []},
                'exam_point': {'name': '2.1.1(机翼结构)'},
                'tags': [{'name': '坑过师兄的题'}],
                'analysis': {'text': '解析1', 'images': []},
                'teacher_guidance': {'text': '', 'images': [None]},
                'single_choice': {
                    'options': [
                        {'index': 'A', 'content': 'Opt A', 'translate': '选项A'},
                        {'index': 'B', 'content': 'Opt B', 'translate': '选项B'},
                    ],
                    'answer': 'A',
                },
            },
            {
                'id': 1002,
                'section_name': '飞机一般知识',
                'business_tag_ids': [1],
                'code': 'BAS001',
                'type': 1,
                'stem': {'text': 'Basic Q1?', 'translate': '基础题1', 'images': []},
                'exam_point': {'name': '2.1.1(机翼结构)'},
                'tags': [{'name': '坑过师兄的题'}],
                'analysis': {'text': '解析2', 'images': []},
                'teacher_guidance': {'text': '', 'images': [None]},
                'single_choice': {
                    'options': [
                        {'index': 'A', 'content': 'Opt A', 'translate': '选项A'},
                        {'index': 'B', 'content': 'Opt B', 'translate': '选项B'},
                    ],
                    'answer': 'B',
                },
            },
        ]
        with exam_app.app.app_context():
            bank = db.create_bank('航线科二测试', 'desc')
            added, updated = db.import_json(json.dumps(raw_payload, ensure_ascii=False), bank_id=bank['id'])
            self.assertEqual((added, updated), (2, 0))
            rows = [db.unpack(r) for r in db.query('SELECT * FROM questions WHERE bank_id=? ORDER BY id', (bank['id'],))]
            self.assertEqual(rows[0]['bank_category'], '必做题')
            self.assertEqual(rows[0]['stem'], 'Required Q1?\nLine2')
            self.assertEqual(rows[0]['explanation_images'], [])
            self.assertEqual(rows[1]['bank_category'], '基础题')

            exported = json.loads(db.export_json(db.query('SELECT * FROM questions WHERE bank_id=? ORDER BY id', (bank['id'],)), bank=bank).decode('utf-8'))
            self.assertEqual(exported['questions'][0]['bank_category'], '必做题')
            self.assertEqual(exported['questions'][1]['bank_category'], '基础题')

        self.client.post('/banks/switch', data={'bank_id': bank['id']})
        resp_req = self.client.get('/questions?bank_category=必做题&tag=坑过师兄的题')
        html_req = resp_req.get_data(as_text=True)
        self.assertIn('Required Q1?', html_req)
        self.assertNotIn('Basic Q1?', html_req)

        resp_bas = self.client.get('/questions?bank_category=基础题')
        html_bas = resp_bas.get_data(as_text=True)
        self.assertIn('Basic Q1?', html_bas)
        self.assertNotIn('Required Q1?', html_bas)

        resp_exam = self.client.post('/start_exam', data={'mode': 'exam', 'question_count': 10, 'bank_category': '必做题'}, follow_redirects=True)
        html_exam = resp_exam.get_data(as_text=True)
        self.assertIn('Required Q1?', html_exam)
        self.assertNotIn('Basic Q1?', html_exam)

    def test_atomic_bank_scope_persistence_no_cache_and_hierarchy(self):
        raw_payload = [
            {
                'id': 2001, 'section_name': '飞机一般知识', 'bank_category': '必做题', 'type': 1,
                'stem': {'text': 'Req Alpha', 'translate': '必做A', 'images': []},
                'exam_point': {'name': 'EP1'}, 'tags': [{'name': '变形题'}],
                'analysis': {'text': 'ok', 'images': []}, 'teacher_guidance': {'text': '', 'images': []},
                'single_choice': {'options': [{'index': 'A', 'content': 'A'}, {'index': 'B', 'content': 'B'}], 'answer': 'A'},
            },
            {
                'id': 2002, 'section_name': '飞机一般知识', 'bank_category': '基础题', 'type': 1,
                'stem': {'text': 'Basic Beta', 'translate': '基础B', 'images': []},
                'exam_point': {'name': 'EP2'}, 'tags': [{'name': '变形题'}],
                'analysis': {'text': 'ok', 'images': []}, 'teacher_guidance': {'text': '', 'images': []},
                'single_choice': {'options': [{'index': 'A', 'content': 'A'}, {'index': 'B', 'content': 'B'}], 'answer': 'B'},
            },
        ]
        with exam_app.app.app_context():
            bank = db.create_bank('全局切换测试', 'desc')
            db.import_json(json.dumps(raw_payload, ensure_ascii=False), bank_id=bank['id'])

        # Single atomic POST switches bank + tier immediately (1-click)
        sw = self.client.post('/banks/switch', data={'bank_scope': f"{bank['id']}|必做题", 'next': '/questions'}, follow_redirects=True)
        self.assertIn('no-store', sw.headers.get('Cache-Control', ''))
        sw_html = sw.get_data(as_text=True)
        self.assertIn('Req Alpha', sw_html)
        self.assertNotIn('Basic Beta', sw_html)
        self.assertNotIn('scope-switcher', sw_html)
        self.assertIn(f'value="{bank["id"]}|必做题" selected', sw_html)

        # Persists in SQLite across /modes, /practice/sequential, /banks, and /
        modes_html = self.client.get('/modes').get_data(as_text=True)
        self.assertIn('全局切换测试 · 必做题（共 1 题）', modes_html)
        self.assertNotIn('scope-bar', modes_html)

        p_resp = self.client.get('/practice/sequential', follow_redirects=True)
        p_html = p_resp.get_data(as_text=True)
        self.assertIn('Req Alpha', p_html)
        self.assertNotIn('Basic Beta', p_html)

        # Answer Req Alpha, then verify status=unanswered vs status=answered and no jump-back
        self.client.post(p_resp.request.full_path, data={'answer': 'A'})
        unans_html = self.client.get('/questions?status=unanswered').get_data(as_text=True)
        self.assertNotIn('Req Alpha', unans_html)
        self.assertNotIn('Basic Beta', unans_html)
        ans_html = self.client.get('/questions?status=answered').get_data(as_text=True)
        self.assertIn('Req Alpha', ans_html)
        self.assertNotIn('Basic Beta', ans_html)

        # Switch to 全部 atomically -> both questions appear and stay
        all_resp = self.client.post('/banks/switch', data={'bank_scope': f"{bank['id']}|", 'next': '/questions'}, follow_redirects=True)
        all_html = all_resp.get_data(as_text=True)
        self.assertIn('Req Alpha', all_html)
        self.assertIn('Basic Beta', all_html)

    def test_practice_navigation_and_answer_sheet_data(self):
        raw_payload = [
            {
                'id': 3001, 'section_name': 'S1', 'bank_category': '必做题', 'type': 1,
                'stem': {'text': 'Q1', 'translate': '', 'images': []},
                'exam_point': {'name': ''}, 'tags': [],
                'analysis': {'text': '', 'images': []}, 'teacher_guidance': {'text': '', 'images': []},
                'single_choice': {'options': [{'index': 'A', 'content': 'A'}, {'index': 'B', 'content': 'B'}], 'answer': 'A'},
            },
            {
                'id': 3002, 'section_name': 'S1', 'bank_category': '必做题', 'type': 1,
                'stem': {'text': 'Q2', 'translate': '', 'images': []},
                'exam_point': {'name': ''}, 'tags': [],
                'analysis': {'text': '', 'images': []}, 'teacher_guidance': {'text': '', 'images': []},
                'single_choice': {'options': [{'index': 'A', 'content': 'A'}, {'index': 'B', 'content': 'B'}], 'answer': 'B'},
            },
        ]
        with exam_app.app.app_context():
            bank = db.create_bank('答题卡测试', 'desc')
            db.import_json(json.dumps(raw_payload, ensure_ascii=False), bank_id=bank['id'])
        self.client.post('/banks/switch', data={'bank_scope': f"{bank['id']}|必做题"})

        resp = self.client.get('/practice/sequential', follow_redirects=True)
        html = resp.get_data(as_text=True)
        # Before answering, BOTH prev and next links must exist for ← / → shortcuts
        self.assertIn('data-answered="0"', html)
        self.assertIn('data-prev-link', html)
        self.assertIn('data-next-link', html)
        self.assertIn('id="answer-sheet-data"', html)
        self.assertIn('["3001", -1]', html)
        self.assertIn('["3002", -1]', html)

        # Submit wrong answer on 3001 -> status becomes 0 in answer sheet and data-answered="1"
        resp2 = self.client.post(resp.request.full_path, data={'answer': 'B'}, follow_redirects=True)
        html2 = resp2.get_data(as_text=True)
        self.assertIn('data-answered="1"', html2)
        self.assertIn('data-prev-link', html2)
        self.assertIn('data-next-link', html2)
        self.assertIn('["3001", 0]', html2)


if __name__ == '__main__':
    unittest.main()
