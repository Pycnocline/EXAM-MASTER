import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as bootstrap:
    os.chdir(bootstrap)
    os.environ['EXAM_DATABASE'] = str(Path(bootstrap) / 'database.db')
    os.environ['EXAM_SEED_CSV'] = ''
    import app as web
    from tools.clean_feizhiyi_json import clean_file
    os.environ.pop('EXAM_DATABASE')
    os.environ.pop('EXAM_SEED_CSV')
    os.chdir(ROOT)


SAMPLE_FEIZHIYI = [
    {
        'id': 101351,
        'code': 'T094Y6WV',
        'type': 1,
        'section_name': '飞机一般知识',
        'new_tag': 'edit',
        'exam_point': {'id': 1012, 'no': '020101', 'name': '2.1.1(飞机机体结构)'},
        'tags': [
            {'tagid': '1', 'name': '坑过师兄的题', 'tag_pic': 'https://example.com/tag.png'},
            {'tagid': '7', 'name': '变形题', 'tag_pic': ''},
        ],
        'stem': {
            'text': 'Composite material is applied largely among aircraft manufacture.',
            'translate': '复合材料被广泛应用于飞机制造。',
            'images': ['data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='],
            'audios': '',
        },
        'single_choice': {
            'options': [
                {'index': 'A', 'content': 'Light weight only', 'translate': '仅重量轻'},
                {'index': 'B', 'content': 'High strength and heat endurance', 'translate': '高强度与耐热性'},
                {'index': 'C', 'content': 'Low cost', 'translate': '低成本'},
            ],
            'answer': 'B',
        },
        'analysis': {
            'text': '复合材料兼具高强度、轻重量和耐热性能。',
            'images': ['https://resource.feizhiyi.com/fzy/sample.jpg'],
        },
        'teacher_guidance': {
            'text': '注意区分高导电并不是复合材料的优势。',
            'images': [],
            'audios': [],
        },
    },
    {
        'id': 101352,
        'code': 'C319M6AW',
        'type': 1,
        'section_name': '性能计划与装载',
        'new_tag': '',
        'exam_point': {'id': 1358, 'no': '02010201', 'name': '3.6.1.1(燃油政策)'},
        'tags': [
            {'tagid': '3', 'name': '典型题', 'tag_pic': ''},
        ],
        'stem': {
            'text': 'Plant-based hydraulic fluid is composed of',
            'translate': '植物基液压油的成分包括',
            'images': [],
            'audios': '',
        },
        'single_choice': {
            'options': [
                {'index': 'A', 'content': 'Mineral oil', 'translate': '矿物油'},
                {'index': 'B', 'content': 'Castor oil', 'translate': '蓖麻油'},
                {'index': 'C', 'content': 'Synthetic oil', 'translate': '合成油'},
            ],
            'answer': 'B',
        },
        'analysis': {'text': '植物基液压油主要成分是蓖麻油。', 'images': []},
        'teacher_guidance': {'text': '', 'images': [], 'audios': []},
    },
]


class MultiBankAndJsonTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        os.chdir(self.temp.name)
        self.database = str(Path(self.temp.name) / 'database.db')
        web.app.config.update(TESTING=True, DATABASE=self.database, SEED_CSV=None)
        with web.app.app_context():
            web.init_db()
        self.client = web.app.test_client()
        self.client.post('/register', data={
            'username': 'pilot', 'password': 'password123', 'confirm_password': 'password123',
        })
        self.client.post('/login', data={'username': 'pilot', 'password': 'password123'})
        with closing(sqlite3.connect(self.database)) as conn, conn:
            conn.execute(
                'INSERT INTO questions (id,stem,answer,qtype,category,difficulty,options,bank_id) VALUES (?,?,?,?,?,?,?,?)',
                ('1', '默认题库题目', 'A', '单选题', '默认章节', '简单', '{"A":"对","B":"错"}', 1),
            )

    def tearDown(self):
        os.chdir(ROOT)
        self.temp.cleanup()

    def rows(self, sql, params=()):
        with closing(sqlite3.connect(self.database)) as conn, conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(sql, params)]

    def test_multi_bank_isolation_and_cross_bank_id_collision(self):
        # Create second bank and import a question that also has id="1"
        resp = self.client.post('/banks/create', data={'name': '航线科二', 'description': 'ATPL'}, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        banks = self.rows('SELECT * FROM banks ORDER BY id')
        self.assertEqual(len(banks), 2)
        bank2_id = banks[1]['id']

        std_json = json.dumps({
            'bank': {'name': '航线科二', 'description': 'ATPL'},
            'questions': [{
                'id': '1',
                'qtype': '单选题',
                'category': '飞行原理',
                'tags': ['高频错题'],
                'stem': 'Second bank question 1',
                'options': {'A': 'Opt A', 'B': 'Opt B'},
                'answer': 'B',
            }],
        }, ensure_ascii=False)
        upload = self.client.post('/questions/import', data={
            'target_mode': 'existing',
            'bank_id': str(bank2_id),
            'file': (io.BytesIO(std_json.encode('utf-8')), 'bank2.json'),
        }, follow_redirects=True)
        self.assertEqual(upload.status_code, 200)

        # Bank 1 still has its original question intact
        bank1_q = self.rows('SELECT stem, answer FROM questions WHERE bank_id=1')
        self.assertEqual(bank1_q, [{'stem': '默认题库题目', 'answer': 'A'}])

        # Bank 2 has its own question namespaced safely
        bank2_q = self.rows('SELECT id, stem, answer FROM questions WHERE bank_id=?', (bank2_id,))
        self.assertEqual(len(bank2_q), 1)
        self.assertEqual(bank2_q[0]['stem'], 'Second bank question 1')
        self.assertNotEqual(bank2_q[0]['id'], '1')

        # Switching banks isolates /questions listing
        page_bank2 = self.client.get('/questions').get_data(as_text=True)
        self.assertIn('Second bank question 1', page_bank2)
        self.assertNotIn('默认题库题目', page_bank2)

        self.client.post('/banks/switch', data={'bank_id': '1'})
        page_bank1 = self.client.get('/questions').get_data(as_text=True)
        self.assertIn('默认题库题目', page_bank1)
        self.assertNotIn('Second bank question 1', page_bank1)

    def test_raw_feizhiyi_json_import_filters_translation_images_and_roundtrip(self):
        raw_bytes = json.dumps(SAMPLE_FEIZHIYI, ensure_ascii=False).encode('utf-8')
        resp = self.client.post('/questions/import', data={
            'target_mode': 'new',
            'new_bank_name': '航线科二参考',
            'file': (io.BytesIO(raw_bytes), 'feizhiyi.json'),
        }, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)

        # Filter by tag "坑过师兄的题"
        by_tag = self.client.get('/questions?tag=坑过师兄的题').get_data(as_text=True)
        self.assertIn('Composite material', by_tag)
        self.assertNotIn('Plant-based hydraulic fluid', by_tag)

        # Filter by auto-mapped new_tag "修订题"
        by_edit_tag = self.client.get('/questions?tag=修订题').get_data(as_text=True)
        self.assertIn('Composite material', by_edit_tag)
        self.assertNotIn('Plant-based hydraulic fluid', by_edit_tag)

        # Filter by exam_point partial keyword
        by_ep = self.client.get('/questions?exam_point=燃油政策').get_data(as_text=True)
        self.assertIn('Plant-based hydraulic fluid', by_ep)
        self.assertNotIn('Composite material', by_ep)

        # Search Chinese translation text
        by_trans = self.client.get('/questions?search=复合材料').get_data(as_text=True)
        self.assertIn('Composite material', by_trans)

        # Question page renders translation toggle, base64 image, tags, exam_point
        q_page = self.client.get('/question/101351').get_data(as_text=True)
        self.assertIn('data-toggle-translate', q_page)
        self.assertIn('复合材料被广泛应用于飞机制造。', q_page)
        self.assertIn('data:image/png;base64,', q_page)
        self.assertIn('坑过师兄的题', q_page)
        self.assertIn('2.1.1(飞机机体结构)', q_page)

        # Answering reveals explanation image & teacher guidance
        ans_page = self.client.post('/question/101351', data={'answer': 'B'}, follow_redirects=True).get_data(as_text=True)
        self.assertIn('名师点拨', ans_page)
        self.assertIn('高导电并不是复合材料的优势', ans_page)
        self.assertIn('https://resource.feizhiyi.com/fzy/sample.jpg', ans_page)

        # Custom exam filtered by tag only includes matching question
        exam_resp = self.client.post('/start_exam', data={
            'mode': 'exam', 'question_count': '5', 'tag': '典型题',
        }, follow_redirects=True)
        self.assertEqual(exam_resp.status_code, 200)
        exam_html = exam_resp.get_data(as_text=True)
        self.assertIn('Plant-based hydraulic fluid', exam_html)
        self.assertNotIn('Composite material', exam_html)

        # Export as standard JSON and verify structure
        exported = self.client.get('/questions/export?format=json')
        self.assertEqual(exported.status_code, 200)
        payload = json.loads(exported.data.decode('utf-8'))
        self.assertEqual(payload['bank']['name'], '航线科二参考')
        self.assertEqual(len(payload['questions']), 2)
        q0 = next(q for q in payload['questions'] if q['id'] == '101351')
        self.assertEqual(q0['tags'], ['坑过师兄的题', '变形题', '修订题'])
        self.assertEqual(q0['exam_point'], '2.1.1(飞机机体结构)')
        self.assertEqual(q0['teacher_guidance'], '注意区分高导电并不是复合材料的优势。')

    def test_cleaner_cli_produces_valid_standard_json(self):
        raw_path = Path(self.temp.name) / 'raw.json'
        out_path = Path(self.temp.name) / 'cleaned.json'
        raw_path.write_text(json.dumps(SAMPLE_FEIZHIYI, ensure_ascii=False), encoding='utf-8')
        clean_file(raw_path, out_path, bank_name='航线科二', description='测试清洗')
        result = json.loads(out_path.read_text(encoding='utf-8'))
        self.assertEqual(result['bank']['name'], '航线科二')
        self.assertEqual(len(result['questions']), 2)
        self.assertEqual(result['questions'][0]['tags'], ['坑过师兄的题', '变形题', '修订题'])


if __name__ == '__main__':
    unittest.main()
