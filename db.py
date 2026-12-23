"""SQLite storage, multi-bank support, question formats, and CSV/JSON import-export."""
import csv
import io
import json
import re
import sqlite3

from flask import current_app, g

TYPES = ('单选题', '多选题', '判断题', '填空题')
LETTERS = 'ABCDE'
DEFAULT_BANK_ID = 1
DEFAULT_BANK_NAME = '默认题库'

FIELDS = (
    'id', 'stem', 'answer', 'difficulty', 'qtype', 'category', 'options', 'explanation',
    'bank_id', 'code', 'stem_translate', 'stem_images', 'options_translate',
    'explanation_images', 'teacher_guidance', 'exam_point', 'tags', 'bank_category',
)
CSV_FIELDS = ['题号', '题干', *LETTERS, '答案', '难度', '题型', '类别', '解析']
UPSERT = (
    f"INSERT INTO questions ({','.join(FIELDS)}) VALUES ({','.join('?' for _ in FIELDS)}) "
    f"ON CONFLICT(id) DO UPDATE SET {','.join(f'{key}=excluded.{key}' for key in FIELDS[1:])}"
)

_QUESTION_MIGRATIONS = [
    ('explanation', "TEXT NOT NULL DEFAULT ''"),
    ('bank_id', f'INTEGER NOT NULL DEFAULT {DEFAULT_BANK_ID}'),
    ('code', "TEXT NOT NULL DEFAULT ''"),
    ('stem_translate', "TEXT NOT NULL DEFAULT ''"),
    ('stem_images', "TEXT NOT NULL DEFAULT '[]'"),
    ('options_translate', "TEXT NOT NULL DEFAULT '{}'"),
    ('explanation_images', "TEXT NOT NULL DEFAULT '[]'"),
    ('teacher_guidance', "TEXT NOT NULL DEFAULT ''"),
    ('exam_point', "TEXT NOT NULL DEFAULT ''"),
    ('tags', "TEXT NOT NULL DEFAULT '[]'"),
    ('bank_category', "TEXT NOT NULL DEFAULT ''"),
]

_EXAM_MIGRATIONS = [
    ('paper', "TEXT NOT NULL DEFAULT ''"),
    ('bank_id', f'INTEGER NOT NULL DEFAULT {DEFAULT_BANK_ID}'),
]

_USER_MIGRATIONS = [
    ('active_bank_id', 'INTEGER'),
    ('active_bank_category', "TEXT NOT NULL DEFAULT ''"),
]


def get_db():
    if 'db' not in g:
        g.db = sqlite3.connect(current_app.config['DATABASE'])
        g.db.row_factory = sqlite3.Row
    return g.db


def close_db(error=None):
    conn = g.pop('db', None)
    if conn is not None:
        conn.close()


def query(sql, params=(), one=False):
    rows = [dict(row) for row in get_db().execute(sql, params)]
    return (rows[0] if rows else None) if one else rows


def init_db():
    fresh = not query("SELECT name FROM sqlite_master WHERE type='table' AND name='questions'")
    conn = get_db()
    conn.executescript('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL, current_seq_qid TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS banks (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL,
            description TEXT NOT NULL DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS user_bank_progress (
            user_id INTEGER NOT NULL, bank_id INTEGER NOT NULL, current_seq_qid TEXT,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (user_id, bank_id));
        CREATE TABLE IF NOT EXISTS questions (
            id TEXT PRIMARY KEY, stem TEXT NOT NULL, answer TEXT NOT NULL, difficulty TEXT,
            qtype TEXT, category TEXT, options TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS history (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, question_id TEXT NOT NULL,
            user_answer TEXT NOT NULL, correct INTEGER NOT NULL, timestamp TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS favorites (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, question_id TEXT NOT NULL,
            tag TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(user_id, question_id));
        CREATE TABLE IF NOT EXISTS exam_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, mode TEXT NOT NULL,
            question_ids TEXT NOT NULL, start_time TEXT NOT NULL, duration INTEGER NOT NULL,
            completed INTEGER DEFAULT 0, score REAL);
    ''')
    existing_q_cols = {row['name'] for row in query('PRAGMA table_info(questions)')}
    for column, ddl in _QUESTION_MIGRATIONS:
        if column not in existing_q_cols:
            conn.execute(f'ALTER TABLE questions ADD COLUMN {column} {ddl}')

    existing_exam_cols = {row['name'] for row in query('PRAGMA table_info(exam_sessions)')}
    for column, ddl in _EXAM_MIGRATIONS:
        if column not in existing_exam_cols:
            conn.execute(f'ALTER TABLE exam_sessions ADD COLUMN {column} {ddl}')

    existing_user_cols = {row['name'] for row in query('PRAGMA table_info(users)')}
    for column, ddl in _USER_MIGRATIONS:
        if column not in existing_user_cols:
            conn.execute(f'ALTER TABLE users ADD COLUMN {column} {ddl}')

    conn.execute(
        'INSERT OR IGNORE INTO banks (id, name, description) VALUES (?, ?, ?)',
        (DEFAULT_BANK_ID, DEFAULT_BANK_NAME, '系统默认题库'),
    )
    conn.execute('CREATE INDEX IF NOT EXISTS idx_questions_bank_id ON questions(bank_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_questions_bank_cat ON questions(bank_id, category)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_questions_bank_ep ON questions(bank_id, exam_point)')
    conn.execute('''CREATE TABLE IF NOT EXISTS user_scope_progress (
        user_id INTEGER NOT NULL,
        bank_id INTEGER NOT NULL,
        bank_category TEXT NOT NULL DEFAULT '',
        current_seq_qid TEXT,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, bank_id, bank_category)
    )''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_questions_bank_bc ON questions(bank_id, bank_category)')
    conn.commit()

    source = current_app.config.get('SEED_CSV')
    if fresh and source:
        with open(source, encoding='utf-8-sig', newline='') as handle:
            import_csv(handle.read(), bank_id=DEFAULT_BANK_ID)


def list_banks():
    return query(
        '''SELECT b.*,
                  (SELECT COUNT(*) FROM questions q WHERE q.bank_id = b.id) AS question_count
           FROM banks b ORDER BY b.id ASC'''
    )


def get_bank(bank_id):
    return query('SELECT * FROM banks WHERE id=?', (bank_id,), one=True)


def create_bank(name, description=''):
    name = (name or '').strip()
    if not name:
        raise ValueError('题库名称不能为空。')
    existing = query('SELECT id FROM banks WHERE name=?', (name,), one=True)
    if existing:
        raise ValueError(f'题库“{name}”已存在。')
    with get_db() as conn:
        bank_id = conn.execute(
            'INSERT INTO banks (name, description) VALUES (?, ?)',
            (name, (description or '').strip()),
        ).lastrowid
    return get_bank(bank_id)


def update_bank(bank_id, name, description=''):
    name = (name or '').strip()
    if not name:
        raise ValueError('题库名称不能为空。')
    conflict = query('SELECT id FROM banks WHERE name=? AND id!=?', (name, bank_id), one=True)
    if conflict:
        raise ValueError(f'题库“{name}”已存在。')
    with get_db() as conn:
        conn.execute(
            'UPDATE banks SET name=?, description=? WHERE id=?',
            (name, (description or '').strip(), bank_id),
        )
    return get_bank(bank_id)


def delete_bank(bank_id):
    banks = list_banks()
    if len(banks) <= 1:
        raise ValueError('至少需要保留一个题库。')
    with get_db() as conn:
        conn.execute('DELETE FROM favorites WHERE question_id IN (SELECT id FROM questions WHERE bank_id=?)', (bank_id,))
        conn.execute('DELETE FROM questions WHERE bank_id=?', (bank_id,))
        conn.execute('DELETE FROM user_bank_progress WHERE bank_id=?', (bank_id,))
        conn.execute('DELETE FROM user_scope_progress WHERE bank_id=?', (bank_id,))
        conn.execute('DELETE FROM banks WHERE id=?', (bank_id,))


def set_user_active_scope(user_id, bank_id, bank_category=''):
    bc = str(bank_category or '').strip()
    with get_db() as conn:
        conn.execute(
            'UPDATE users SET active_bank_id=?, active_bank_category=? WHERE id=?',
            (int(bank_id), bc, int(user_id)),
        )


def get_seq_qid(user_id, bank_id, bank_category=''):
    bc = str(bank_category or '').strip()
    if bc:
        row = query(
            'SELECT current_seq_qid FROM user_scope_progress WHERE user_id=? AND bank_id=? AND bank_category=?',
            (user_id, bank_id, bc),
            one=True,
        )
        return row['current_seq_qid'] if row and row['current_seq_qid'] else None
    row = query(
        'SELECT current_seq_qid FROM user_bank_progress WHERE user_id=? AND bank_id=?',
        (user_id, bank_id),
        one=True,
    )
    if row and row['current_seq_qid']:
        return row['current_seq_qid']
    if bank_id == DEFAULT_BANK_ID:
        user = query('SELECT current_seq_qid FROM users WHERE id=?', (user_id,), one=True)
        return user['current_seq_qid'] if user else None
    return None


def set_seq_qid(user_id, bank_id, qid, bank_category=''):
    bc = str(bank_category or '').strip()
    with get_db() as conn:
        if bc:
            conn.execute(
                '''INSERT INTO user_scope_progress (user_id, bank_id, bank_category, current_seq_qid, updated_at)
                   VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                   ON CONFLICT(user_id, bank_id, bank_category) DO UPDATE SET
                     current_seq_qid=excluded.current_seq_qid,
                     updated_at=CURRENT_TIMESTAMP''',
                (user_id, bank_id, bc, qid),
            )
            return
        conn.execute(
            '''INSERT INTO user_bank_progress (user_id, bank_id, current_seq_qid, updated_at)
               VALUES (?, ?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(user_id, bank_id) DO UPDATE SET
                 current_seq_qid=excluded.current_seq_qid,
                 updated_at=CURRENT_TIMESTAMP''',
            (user_id, bank_id, qid),
        )
        if bank_id == DEFAULT_BANK_ID:
            conn.execute('UPDATE users SET current_seq_qid=? WHERE id=?', (qid, user_id))


def normalize_answer(value, qtype):
    value = str(value or '').strip()
    if qtype == '多选题':
        return ''.join(sorted(set(re.sub(r'[\s,，、;；]+', '', value.upper()))))
    if qtype == '单选题':
        return value.upper()
    if qtype == '判断题':
        aliases = {
            'a': '正确', 'true': '正确', '对': '正确', '是': '正确', '√': '正确', '1': '正确',
            'b': '错误', 'false': '错误', '错': '错误', '否': '错误', '×': '错误', '0': '错误',
        }
        return aliases.get(value.lower(), value)
    return value


def normalize_tags(raw):
    if raw is None:
        return []
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        if text.startswith('['):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    raw = parsed
                else:
                    raw = [text]
            except json.JSONDecodeError:
                raw = re.split(r'[,，、;；\n]+', text)
        else:
            raw = re.split(r'[,，、;；\n]+', text)
    if not isinstance(raw, list):
        return []
    result = []
    for item in raw:
        if isinstance(item, dict):
            name = str(item.get('name') or '').strip()
        else:
            name = str(item or '').strip()
        if name and name not in result:
            result.append(name)
    return result


def normalize_images(raw):
    if raw is None:
        return []
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        if text.startswith('['):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    raw = parsed
                else:
                    raw = [text]
            except json.JSONDecodeError:
                raw = text.splitlines()
        else:
            raw = text.splitlines()
    if not isinstance(raw, list):
        return []
    result = []
    for item in raw:
        url = str(item or '').strip()
        if url and url not in result:
            result.append(url)
    return result


def _load_json_field(raw, default):
    if isinstance(raw, type(default)):
        return raw
    if not raw:
        return default
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, type(default)) else default
    except (TypeError, ValueError):
        return default


def unpack(row):
    row = dict(row)
    row['bank_id'] = int(row.get('bank_id') or DEFAULT_BANK_ID)
    row['options'] = _load_json_field(row.get('options'), {})
    row['options_translate'] = _load_json_field(row.get('options_translate'), {})
    row['stem_images'] = _load_json_field(row.get('stem_images'), [])
    row['explanation_images'] = _load_json_field(row.get('explanation_images'), [])
    row['tags'] = _load_json_field(row.get('tags'), [])
    row['code'] = str(row.get('code') or '')
    row['stem_translate'] = str(row.get('stem_translate') or '')
    row['teacher_guidance'] = str(row.get('teacher_guidance') or '')
    row['exam_point'] = str(row.get('exam_point') or '')
    row['bank_category'] = str(row.get('bank_category') or '')
    row['has_translation'] = bool(row['stem_translate'].strip() or any(str(v).strip() for v in row['options_translate'].values()))
    if row['qtype'] == '判断题':
        row['options'] = {'正确': '正确', '错误': '错误'}
    row['answer'] = normalize_answer(row['answer'], row['qtype'])
    row['issue'] = (
        '缺少题干' if not row['stem'].strip() else
        '缺少答案' if not row['answer'] else
        '选择题缺少选项' if row['qtype'] in TYPES[:2] and len(row['options']) < 2 else
        '单选题有多个答案' if row['qtype'] == '单选题' and len(row['answer']) != 1 else
        '判断题答案无效' if row['qtype'] == '判断题' and row['answer'] not in ('正确', '错误') else
        '答案引用了缺失选项' if row['qtype'] in TYPES[:2] and
        any(key not in row['options'] for key in row['answer']) else ''
    )
    return row


def question(qid):
    row = query('SELECT * FROM questions WHERE id=?', (qid,), one=True)
    return unpack(row) if row else None


def parse_question(data, complete=True, bank_id=None):
    target_bank_id = int(bank_id if bank_id is not None else (data.get('bank_id') or DEFAULT_BANK_ID))
    row = {
        'id': str(data.get('id', '') or '').strip(),
        'stem': str(data.get('stem', '') or '').strip(),
        'answer': str(data.get('answer', '') or '').strip(),
        'difficulty': str(data.get('difficulty', '') or '').strip(),
        'qtype': str(data.get('qtype', '') or '').strip(),
        'category': str(data.get('category', '') or '').strip(),
        'explanation': str(data.get('explanation', '') or '').strip(),
        'bank_id': target_bank_id,
        'code': str(data.get('code', '') or '').strip(),
        'stem_translate': str(data.get('stem_translate', '') or '').strip(),
        'teacher_guidance': str(data.get('teacher_guidance', '') or '').strip(),
        'exam_point': str(data.get('exam_point', '') or '').strip(),
        'bank_category': str(data.get('bank_category', '') or '').strip(),
    }
    if not row['id'] or (complete and (not row['stem'] or not row['answer'])):
        raise ValueError('题号、题干和答案不能为空。')
    if row['qtype'] not in TYPES:
        raise ValueError('请选择单选、多选、判断或填空题。')

    raw_opts = data.get('options')
    if isinstance(raw_opts, dict):
        options = {str(k).strip().upper(): str(v or '').strip() for k, v in raw_opts.items() if str(k).strip().upper() in LETTERS and str(v or '').strip()}
    else:
        options = {key: str(data.get(key, '') or '').strip() for key in LETTERS if str(data.get(key, '') or '').strip()}

    raw_opt_trans = data.get('options_translate')
    if isinstance(raw_opt_trans, dict):
        options_translate = {str(k).strip().upper(): str(v or '').strip() for k, v in raw_opt_trans.items() if str(k).strip().upper() in LETTERS and str(v or '').strip()}
    else:
        options_translate = {
            key: str(data.get(f'translate_{key}', '') or '').strip()
            for key in LETTERS
            if str(data.get(f'translate_{key}', '') or '').strip()
        }

    row['answer'] = normalize_answer(row['answer'], row['qtype'])
    if complete and row['qtype'] in TYPES[:2]:
        if len(options) < 2 or not row['answer'] or any(key not in options for key in row['answer']):
            raise ValueError('选择题至少需要两个选项，答案只能包含已有选项的字母。')
        if row['qtype'] == '单选题' and len(row['answer']) != 1:
            raise ValueError('单选题只能设置一个答案。')
    elif complete and row['qtype'] == '判断题' and row['answer'] not in ('正确', '错误'):
        raise ValueError('判断题答案请填写“正确”或“错误”。')
    if row['qtype'] not in TYPES[:2]:
        options = {}
        options_translate = {}

    row['options'] = json.dumps(options, ensure_ascii=False)
    row['options_translate'] = json.dumps(options_translate, ensure_ascii=False)
    row['stem_images'] = json.dumps(normalize_images(data.get('stem_images')), ensure_ascii=False)
    row['explanation_images'] = json.dumps(normalize_images(data.get('explanation_images')), ensure_ascii=False)
    row['tags'] = json.dumps(normalize_tags(data.get('tags')), ensure_ascii=False)
    row['category'] = row['category'] or '未分类'
    row['difficulty'] = row['difficulty'] or '无'
    return row


def is_feizhiyi_item(item):
    return isinstance(item, dict) and (
        isinstance(item.get('stem'), dict)
        or 'single_choice' in item
        or 'multiple_choice' in item
        or 'exam_point' in item and isinstance(item.get('exam_point'), dict)
    )


def normalize_feizhiyi_item(item, index=1):
    qid = str(item.get('id') or index).strip()
    stem_obj = item.get('stem') if isinstance(item.get('stem'), dict) else {}
    stem_text = str(stem_obj.get('text') or '').replace('\r\n', '\n').replace('\r', '\n').strip()
    stem_translate = str(stem_obj.get('translate') or '').replace('\r\n', '\n').replace('\r', '\n').strip()
    stem_images = normalize_images(stem_obj.get('images'))

    choice_obj = None
    qtype = '单选题'
    raw_type = item.get('type')
    if isinstance(item.get('single_choice'), dict) and item['single_choice'].get('options'):
        choice_obj = item['single_choice']
        qtype = '单选题'
    elif isinstance(item.get('multiple_choice'), dict) and item['multiple_choice'].get('options'):
        choice_obj = item['multiple_choice']
        qtype = '多选题'
    elif isinstance(item.get('judge'), dict):
        choice_obj = item['judge']
        qtype = '判断题'
    elif raw_type == 2:
        qtype = '多选题'
    elif raw_type == 3:
        qtype = '判断题'

    options = {}
    options_translate = {}
    answer = ''
    if choice_obj:
        for opt in (choice_obj.get('options') or []):
            if not isinstance(opt, dict):
                continue
            letter = str(opt.get('index') or '').strip().upper()
            if letter in LETTERS:
                content = str(opt.get('content') or '').strip()
                trans = str(opt.get('translate') or '').strip()
                if content:
                    options[letter] = content
                if trans:
                    options_translate[letter] = trans
        raw_ans = choice_obj.get('answer')
        if isinstance(raw_ans, list):
            answer = ''.join(str(a).strip().upper() for a in raw_ans)
        else:
            answer = str(raw_ans or '').strip()

    category = str(item.get('section_name') or '').strip() or '未分类'
    bank_category = str(item.get('bank_category') or '').strip()
    if not bank_category:
        btags = item.get('business_tag_ids')
        if isinstance(btags, list):
            if 2 in btags or '2' in btags:
                bank_category = '必做题'
            elif 1 in btags or '1' in btags:
                bank_category = '基础题'
    ep_obj = item.get('exam_point')
    if isinstance(ep_obj, dict):
        exam_point = str(ep_obj.get('name') or '').strip()
    else:
        exam_point = str(ep_obj or '').strip()

    tags = normalize_tags(item.get('tags'))
    new_tag = str(item.get('new_tag') or '').strip()
    if new_tag:
        mapped = '修订题' if new_tag.lower() == 'edit' else new_tag
        if mapped not in tags:
            tags.append(mapped)

    analysis_obj = item.get('analysis') if isinstance(item.get('analysis'), dict) else {}
    explanation = str(analysis_obj.get('text') or '').replace('\r\n', '\n').replace('\r', '\n').strip()
    explanation_images = normalize_images(analysis_obj.get('images'))

    tg_obj = item.get('teacher_guidance') if isinstance(item.get('teacher_guidance'), dict) else {}
    teacher_guidance = str(tg_obj.get('text') or '').replace('\r\n', '\n').replace('\r', '\n').strip()
    for img in normalize_images(tg_obj.get('images')):
        if img not in explanation_images:
            explanation_images.append(img)

    return {
        'id': qid,
        'code': str(item.get('code') or '').strip(),
        'qtype': qtype,
        'category': category,
        'bank_category': bank_category,
        'exam_point': exam_point,
        'tags': tags,
        'difficulty': str(item.get('difficulty') or '无').strip() or '无',
        'stem': stem_text,
        'stem_translate': stem_translate,
        'stem_images': stem_images,
        'options': options,
        'options_translate': options_translate,
        'answer': answer,
        'explanation': explanation,
        'explanation_images': explanation_images,
        'teacher_guidance': teacher_guidance,
    }


def _resolve_bank_question_ids(rows, bank_id):
    """Avoid silently overwriting questions belonging to a different bank."""
    existing_owners = {row['id']: row['bank_id'] for row in query('SELECT id, bank_id FROM questions')}
    resolved = []
    updated = 0
    for row in rows:
        qid = row['id']
        prefixed = f'b{bank_id}-{qid}'
        owner = existing_owners.get(qid)
        if owner is not None and owner != bank_id:
            qid = prefixed
            row['id'] = qid
            if existing_owners.get(qid) == bank_id:
                updated += 1
        elif owner == bank_id:
            updated += 1
        elif existing_owners.get(prefixed) == bank_id:
            row['id'] = prefixed
            updated += 1
        resolved.append(row)
    return resolved, updated


def import_csv(content, bank_id=DEFAULT_BANK_ID):
    reader = csv.DictReader(io.StringIO(content.lstrip('\ufeff'), newline=''), strict=True)
    try:
        if not {'题号', '题干', '答案', '题型'} <= set(reader.fieldnames or []):
            raise ValueError('CSV 必须包含：题号、题干、答案、题型。')
        sources = list(reader)
    except csv.Error as error:
        raise ValueError(f'第 {reader.line_num} 行 CSV 格式错误：{error}') from error
    rows, seen = [], set()
    for line, source in enumerate(sources, 2):
        if None in source or any(value is None for value in source.values()):
            raise ValueError(f'第 {line} 行：列数与表头不一致。')
        if not any(source.values()):
            continue
        try:
            payload = {
                'id': source.get('题号', ''),
                'stem': source.get('题干', ''),
                'answer': source.get('答案', ''),
                'difficulty': source.get('难度', ''),
                'qtype': source.get('题型', ''),
                'category': source.get('类别', ''),
                'explanation': source.get('解析', ''),
                'code': source.get('题码', ''),
                'stem_translate': source.get('题干翻译', ''),
                'exam_point': source.get('考点', ''),
                'tags': source.get('标签', ''),
                'teacher_guidance': source.get('名师点拨', ''),
            }
            for key in LETTERS:
                payload[key] = source.get(key, '') or ''
            row = parse_question(payload, complete=False, bank_id=bank_id)
            if row['id'] in seen:
                raise ValueError(f'题号 {row["id"]} 在文件中重复。')
        except ValueError as error:
            raise ValueError(f'第 {line} 行：{error}') from error
        seen.add(row['id'])
        rows.append(row)
    if not rows:
        raise ValueError('文件中没有题目。')
    resolved, updated = _resolve_bank_question_ids(rows, bank_id)
    with get_db() as conn:
        conn.executemany(UPSERT, [tuple(row[key] for key in FIELDS) for row in resolved])
    return len(resolved) - updated, updated


def import_json(content, bank_id=DEFAULT_BANK_ID):
    try:
        payload = json.loads(content.lstrip('\ufeff'))
    except json.JSONDecodeError as error:
        raise ValueError(f'JSON 解析失败：{error.msg}（第 {error.lineno} 行）') from error

    if isinstance(payload, dict) and isinstance(payload.get('questions'), list):
        items = payload['questions']
    elif isinstance(payload, list):
        items = payload
    else:
        raise ValueError('JSON 顶层必须是题目数组，或包含 questions 数组的对象。')

    if not items:
        raise ValueError('文件中没有题目。')

    rows, seen = [], set()
    for idx, raw_item in enumerate(items, 1):
        if not isinstance(raw_item, dict):
            raise ValueError(f'第 {idx} 题：必须是 JSON 对象。')
        normalized = normalize_feizhiyi_item(raw_item, index=idx) if is_feizhiyi_item(raw_item) else raw_item
        try:
            row = parse_question(normalized, complete=False, bank_id=bank_id)
            if row['id'] in seen:
                raise ValueError(f'题号 {row["id"]} 在文件中重复。')
        except ValueError as error:
            raise ValueError(f'第 {idx} 题：{error}') from error
        seen.add(row['id'])
        rows.append(row)

    resolved, updated = _resolve_bank_question_ids(rows, bank_id)
    with get_db() as conn:
        conn.executemany(UPSERT, [tuple(row[key] for key in FIELDS) for row in resolved])
    return len(resolved) - updated, updated


def export_csv(rows):
    output = io.StringIO(newline='')
    writer = csv.DictWriter(output, fieldnames=CSV_FIELDS)
    writer.writeheader()
    for source in rows:
        row = unpack(source)
        writer.writerow({
            '题号': row['id'],
            '题干': row['stem'],
            '答案': row['answer'],
            '难度': row['difficulty'],
            '题型': row['qtype'],
            '类别': row['category'],
            '解析': row['explanation'],
            **{key: row['options'].get(key, '') for key in LETTERS},
        })
    return output.getvalue().encode('utf-8-sig')


def export_json(rows, bank=None):
    items = []
    for source in rows:
        row = unpack(source)
        items.append({
            'id': row['id'],
            'code': row['code'],
            'qtype': row['qtype'],
            'category': row['category'],
            'bank_category': row['bank_category'],
            'exam_point': row['exam_point'],
            'tags': row['tags'],
            'difficulty': row['difficulty'],
            'stem': row['stem'],
            'stem_translate': row['stem_translate'],
            'stem_images': row['stem_images'],
            'options': row['options'],
            'options_translate': row['options_translate'],
            'answer': row['answer'],
            'explanation': row['explanation'],
            'explanation_images': row['explanation_images'],
            'teacher_guidance': row['teacher_guidance'],
        })
    payload = {
        'bank': {
            'name': bank['name'] if bank else DEFAULT_BANK_NAME,
            'description': bank['description'] if bank else '',
        },
        'questions': items,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2).encode('utf-8')


def grade(row, values):
    answer = normalize_answer(''.join(values), row['qtype'])
    return answer, int(bool(answer) and answer == normalize_answer(row['answer'], row['qtype']))
