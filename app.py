"""EXAM-MASTER: a multi-bank, multi-user, server-rendered question bank and study app."""
import json
import os
import random
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

from flask import Flask, Response, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from db import (
    DEFAULT_BANK_ID, FIELDS, LETTERS, TYPES, UPSERT,
    close_db, create_bank, delete_bank, export_csv, export_json,
    get_bank, get_db, get_seq_qid, grade, import_csv, import_json,
    init_db, list_banks, parse_question, query, question,
    set_seq_qid, set_user_active_scope, unpack, update_bank,
)

ROOT = Path(__file__).resolve().parent
app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get('SECRET_KEY', 'exam-master-local'),
    DATABASE=os.environ.get('EXAM_DATABASE', str(ROOT / 'database.db')),
    SEED_CSV=os.environ.get('EXAM_SEED_CSV', str(ROOT / 'questions.csv')),
    PERMANENT_SESSION_LIFETIME=timedelta(days=7),
    MAX_CONTENT_LENGTH=int(os.environ.get('MAX_CONTENT_LENGTH', 64 * 1024 * 1024)),
)
app.teardown_appcontext(close_db)
with app.app_context():
    init_db()


def all_bank_category_options():
    rows = query(
        'SELECT bank_id, bank_category AS name, COUNT(*) AS n FROM questions '
        'WHERE bank_category IS NOT NULL AND bank_category!="" GROUP BY bank_id, bank_category'
    )
    order = {'必做题': 0, '基础题': 1}
    grouped = {}
    for r in rows:
        grouped.setdefault(r['bank_id'], []).append({'name': r['name'], 'count': r['n']})
    for items in grouped.values():
        items.sort(key=lambda item: (order.get(item['name'], 99), item['name']))
    return grouped


def bank_category_options(bank_id):
    return all_bank_category_options().get(bank_id, [])


def apply_active_scope(bank_id, bank_category=''):
    bank = get_bank(bank_id)
    if not bank:
        return None, ''
    bc = str(bank_category or '').strip()
    valid = {item['name'] for item in bank_category_options(bank['id'])}
    valid_bc = bc if bc in valid else ''
    if getattr(g, 'user', None):
        set_user_active_scope(g.user['id'], bank['id'], valid_bc)
        g.user['active_bank_id'] = bank['id']
        g.user['active_bank_category'] = valid_bc
    session['bank_id'] = bank['id']
    session['bank_category'] = valid_bc
    g.bank = bank
    g.bank_category = valid_bc
    return bank, valid_bc


def current_bank():
    user = getattr(g, 'user', None)
    if user and user.get('active_bank_id'):
        bank = get_bank(user['active_bank_id'])
        if bank:
            return bank
    bank_id = session.get('bank_id')
    if bank_id:
        bank = get_bank(bank_id)
        if bank:
            return bank
    bank = get_bank(DEFAULT_BANK_ID)
    if bank:
        return bank
    banks = list_banks()
    return banks[0] if banks else {'id': DEFAULT_BANK_ID, 'name': '默认题库', 'description': ''}


def current_bank_category(bank_id=None):
    target_bank_id = bank_id if bank_id is not None else current_bank()['id']
    user = getattr(g, 'user', None)
    bc = ''
    if user and user.get('active_bank_id') is not None:
        if user['active_bank_id'] == target_bank_id:
            bc = str(user.get('active_bank_category') or '').strip()
    elif session.get('bank_id') in (None, target_bank_id):
        bc = str(session.get('bank_category') or '').strip()
    if not bc:
        return ''
    valid = {item['name'] for item in bank_category_options(target_bank_id)}
    return bc if bc in valid else ''


@app.before_request
def current_user():
    g.user = query('SELECT * FROM users WHERE id=?', (session.get('user_id'),), one=True)
    if request.endpoint and request.endpoint not in ('login', 'register', 'static') and not g.user:
        return redirect(url_for('login'))
    if g.user:
        g.bank = current_bank()
        g.bank_category = current_bank_category(g.bank['id'])


@app.after_request
def add_no_cache_headers(response):
    if request.endpoint != 'static':
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
    return response


@app.context_processor
def shared_context():
    if not getattr(g, 'user', None):
        return dict(types=TYPES, letters=LETTERS, today=datetime.now().strftime('%Y年%m月%d日'),
                    type_counts={}, bank_total=0, bank_total_all=0, banks=[], active_bank=None,
                    active_bc='', bc_options=[], active_seq_qid=None)
    bank = getattr(g, 'bank', None) or current_bank()
    active_bc = getattr(g, 'bank_category', '')
    bc_map = all_bank_category_options()
    all_banks = list_banks()
    for b in all_banks:
        b['bc_options'] = bc_map.get(b['id'], [])
    bc_options = bc_map.get(bank['id'], [])
    bank_total_all = query('SELECT COUNT(*) AS n FROM questions WHERE bank_id=?', (bank['id'],), one=True)['n']
    if active_bc:
        count_rows = query(
            'SELECT qtype,COUNT(*) AS n FROM questions WHERE bank_id=? AND bank_category=? GROUP BY qtype',
            (bank['id'], active_bc),
        )
    else:
        count_rows = query('SELECT qtype,COUNT(*) AS n FROM questions WHERE bank_id=? GROUP BY qtype', (bank['id'],))
    counts = {row['qtype']: row['n'] for row in count_rows}
    return dict(
        types=TYPES,
        letters=LETTERS,
        today=datetime.now().strftime('%Y年%m月%d日'),
        type_counts={key: counts[key] for key in TYPES if key in counts},
        bank_total=sum(counts.values()),
        bank_total_all=bank_total_all,
        banks=all_banks,
        active_bank=bank,
        active_bc=active_bc,
        bc_options=bc_options,
        active_seq_qid=get_seq_qid(g.user['id'], bank['id'], active_bc),
    )


@app.route('/login', methods=['GET', 'POST'], endpoint='login')
@app.route('/register', methods=['GET', 'POST'], endpoint='register')
def auth():
    register = request.endpoint == 'register'
    error = None
    if request.method == 'POST':
        name, password = request.form.get('username', '').strip(), request.form.get('password', '')
        user = query('SELECT * FROM users WHERE username=?', (name,), one=True)
        if not name or not password:
            error = '请填写用户名和密码。'
        elif register:
            if user:
                error = '这个用户名已被使用。'
            elif len(password) < 6 or password != request.form.get('confirm_password'):
                error = '密码至少 6 位，两次输入需要一致。'
            else:
                with get_db() as conn:
                    conn.execute(
                        'INSERT INTO users (username,password_hash) VALUES (?,?)',
                        (name, generate_password_hash(password)),
                    )
                flash('账号已创建，请登录。', 'success')
                return redirect(url_for('login'))
        elif user and check_password_hash(user['password_hash'], password):
            session['user_id'] = user['id']
            session.permanent = True
            return redirect(url_for('index'))
        else:
            error = '用户名或密码不正确。'
    return render_template('auth.html', register=register, error=error), 400 if error else 200


@app.get('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))


@app.get('/banks')
def banks():
    uid = g.user['id']
    bc_map = all_bank_category_options()
    items = []
    for bank in list_banks():
        bank['bc_options'] = bc_map.get(bank['id'], [])
        answered = query(
            'SELECT COUNT(DISTINCT h.question_id) AS n FROM history h '
            'JOIN questions q ON q.id=h.question_id WHERE h.user_id=? AND q.bank_id=?',
            (uid, bank['id']),
            one=True,
        )['n']
        categories = query(
            'SELECT COUNT(DISTINCT category) AS n FROM questions WHERE bank_id=? AND category!=""',
            (bank['id'],),
            one=True,
        )['n']
        tag_count = query(
            'SELECT COUNT(DISTINCT j.value) AS n FROM questions q, json_each(q.tags) j WHERE q.bank_id=?',
            (bank['id'],),
            one=True,
        )['n']
        bank['answered'] = answered
        bank['categories'] = categories
        bank['tag_count'] = tag_count
        items.append(bank)
    return render_template('banks.html', bank_items=items)


def _safe_next_url(raw_url):
    target = (raw_url or '').strip()
    if not target.startswith('/') or target.startswith('//'):
        return url_for('questions')
    return target.split('?', 1)[0]


@app.post('/banks/scope')
def switch_scope():
    bank = current_bank()
    bc = request.form.get('bank_category', '').strip()
    apply_active_scope(bank['id'], bc)
    return redirect(_safe_next_url(request.form.get('next')))


@app.post('/banks/switch')
def switch_bank():
    bank_scope = request.form.get('bank_scope', '').strip()
    if bank_scope:
        parts = bank_scope.split('|', 1)
        try:
            bank_id = int(parts[0])
        except ValueError:
            bank_id = None
        bc = parts[1].strip() if len(parts) > 1 else ''
    else:
        bank_id = request.form.get('bank_id', type=int)
        bc = request.form.get('bank_category', '').strip()
    bank, _ = apply_active_scope(bank_id, bc) if bank_id else (None, '')
    if not bank:
        flash('未找到目标题库。', 'error')
        return redirect(url_for('banks'))
    return redirect(_safe_next_url(request.form.get('next')))


@app.post('/banks/create')
def create_bank_route():
    name = request.form.get('name', '').strip()
    description = request.form.get('description', '').strip()
    try:
        bank = create_bank(name, description)
        apply_active_scope(bank['id'], '')
        flash(f'已创建并切换到题库“{bank["name"]}”。', 'success')
    except ValueError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('banks'))


@app.post('/banks/<int:bank_id>/edit')
def edit_bank_route(bank_id):
    if not get_bank(bank_id):
        abort(404)
    try:
        bank = update_bank(bank_id, request.form.get('name', ''), request.form.get('description', ''))
        flash(f'已更新题库“{bank["name"]}”。', 'success')
    except ValueError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('banks'))


@app.post('/banks/<int:bank_id>/delete')
def delete_bank_route(bank_id):
    bank = get_bank(bank_id)
    if not bank:
        abort(404)
    try:
        delete_bank(bank_id)
        if current_bank()['id'] == bank_id or session.get('bank_id') == bank_id:
            remaining = list_banks()
            apply_active_scope(remaining[0]['id'] if remaining else DEFAULT_BANK_ID, '')
        flash(f'已删除题库“{bank["name"]}”，原有答题记录仍保留。', 'success')
    except ValueError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('banks'))


def filters(scope='all', bank_id=None):
    target_bank_id = bank_id if bank_id is not None else current_bank()['id']
    keys = ('search', 'type', 'category', 'bank_category', 'tag', 'exam_point', 'difficulty', 'status')
    values = {key: request.values.get(key, '').strip() for key in keys}
    values['search'] = values['search'] or request.values.get('query', '').strip()
    if 'bank_category' not in request.values:
        values['bank_category'] = current_bank_category(target_bank_id)
    elif values['bank_category'] == 'all':
        values['bank_category'] = ''
    clauses = ['q.bank_id=?']
    params = [target_bank_id]
    if values['search']:
        clauses.append(
            '(q.stem LIKE ? OR q.stem_translate LIKE ? OR q.id LIKE ? '
            'OR q.code LIKE ? OR q.exam_point LIKE ? OR q.tags LIKE ? OR q.bank_category LIKE ?)'
        )
        like = '%' + values['search'] + '%'
        params += [like] * 7
    for key, column in [('type', 'qtype'), ('category', 'category'), ('bank_category', 'bank_category'), ('difficulty', 'difficulty')]:
        if values[key] and values[key] != 'all':
            clauses.append(f'q.{column}=?')
            params.append(values[key])
    if values['tag'] and values['tag'] != 'all':
        clauses.append('EXISTS (SELECT 1 FROM json_each(q.tags) t WHERE t.value=?)')
        params.append(values['tag'])
    if values['exam_point'] and values['exam_point'] != 'all':
        clauses.append('q.exam_point LIKE ?')
        params.append('%' + values['exam_point'] + '%')
    if values['status'] == 'unanswered':
        clauses.append('NOT EXISTS (SELECT 1 FROM history h WHERE h.question_id=q.id AND h.user_id=?)')
        params.append(g.user['id'])
    elif values['status'] == 'answered':
        clauses.append('EXISTS (SELECT 1 FROM history h WHERE h.question_id=q.id AND h.user_id=?)')
        params.append(g.user['id'])
    elif values['status'] == 'wrong':
        clauses.append('EXISTS (SELECT 1 FROM history h WHERE h.question_id=q.id AND h.user_id=? AND h.correct=0)')
        params.append(g.user['id'])
    if scope in ('favorites', 'wrong'):
        table = 'favorites' if scope == 'favorites' else 'history'
        clauses.append(
            f'EXISTS (SELECT 1 FROM {table} h WHERE h.question_id=q.id AND h.user_id=?'
            + (' AND h.correct=0)' if scope == 'wrong' else ')')
        )
        params.append(g.user['id'])
    return values, (' WHERE ' + ' AND '.join(clauses)), params


def choices(bank_id=None):
    target_bank_id = bank_id if bank_id is not None else current_bank()['id']
    result = {
        key: [
            row['value']
            for row in query(
                f'SELECT DISTINCT {key} AS value FROM questions '
                f'WHERE bank_id=? AND {key} IS NOT NULL AND {key}!="" ORDER BY {key}',
                (target_bank_id,),
            )
        ]
        for key in ('category', 'bank_category', 'difficulty', 'exam_point')
    }
    bc_order = {'必做题': 0, '基础题': 1}
    result['bank_category'].sort(key=lambda v: (bc_order.get(v, 99), v))
    result['tag'] = [
        row['value']
        for row in query(
            'SELECT DISTINCT j.value AS value FROM questions q, json_each(q.tags) j '
            'WHERE q.bank_id=? AND j.value!="" ORDER BY j.value',
            (target_bank_id,),
        )
    ]
    return result


def question_list(scope='all'):
    values, where, params = filters(scope)
    total = query('SELECT COUNT(*) AS n FROM questions q' + where, params, one=True)['n']
    pages = max(1, (total + 19) // 20)
    page = min(max(1, request.args.get('page', 1, type=int)), pages)
    rows = query(
        'SELECT q.*, f.tag AS fav_tag, f.id IS NOT NULL AS favorite, '
        '(SELECT h.correct FROM history h WHERE h.question_id=q.id AND h.user_id=? ORDER BY h.id DESC LIMIT 1) AS last_correct '
        'FROM questions q '
        'LEFT JOIN favorites f ON f.question_id=q.id AND f.user_id=?' + where +
        ' ORDER BY CAST(q.id AS INTEGER), q.id LIMIT 20 OFFSET ?',
        [g.user['id'], g.user['id'], *params, (page - 1) * 20],
    )
    active_bc = current_bank_category()
    secondary_filters = {
        k: v for k, v in values.items()
        if v and (k != 'bank_category' or v != active_bc)
    }
    return render_template(
        'questions.html',
        questions=[unpack(row) for row in rows],
        scope=scope,
        total=total,
        page=page,
        pages=pages,
        filters=values,
        secondary_filters=secondary_filters,
        choices=choices(),
        incomplete=total - len(practice_ids(scope)),
    )


@app.get('/questions')
def questions():
    return question_list()


@app.get('/favorites')
def favorites():
    return question_list('favorites')


@app.get('/wrong')
def wrong():
    return question_list('wrong')


@app.route('/questions/new', methods=['GET', 'POST'])
@app.route('/questions/<path:qid>/edit', methods=['GET', 'POST'])
def edit_question(qid=None):
    bank = current_bank()
    used_ids = {
        row['id']
        for row in query(
            'SELECT id FROM questions UNION SELECT question_id FROM history '
            'UNION SELECT value FROM exam_sessions,json_each(question_ids)'
        )
    } if not qid else set()
    row = question(qid) if qid else dict(
        id=str(max((int(value) for value in used_ids if value.isdecimal()), default=0) + 1),
        bank_id=bank['id'],
        code='',
        stem='',
        stem_translate='',
        stem_images=[],
        answer='',
        options={},
        options_translate={},
        qtype=TYPES[0],
        category='',
        bank_category='',
        exam_point='',
        tags=[],
        difficulty='无',
        explanation='',
        explanation_images=[],
        teacher_guidance='',
    )
    if row is None:
        abort(404)
    error = None
    if request.method == 'POST':
        try:
            target_bank_id = request.form.get('bank_id', type=int) or row.get('bank_id') or bank['id']
            if not get_bank(target_bank_id):
                target_bank_id = bank['id']
            form_payload = dict(request.form) | ({'id': qid} if qid else {})
            data = parse_question(form_payload, bank_id=target_bank_id)
            if not qid and data['id'] in used_ids:
                raise ValueError('这个题号已用于题目或学习记录，请使用新题号；修改已有题目请使用编辑。')
            with get_db() as conn:
                conn.execute(UPSERT, tuple(data[key] for key in FIELDS))
            flash('题目已保存。', 'success')
            return redirect(url_for('questions'))
        except ValueError as exc:
            error = str(exc)
            row = dict(request.form) | {
                'id': qid or request.form.get('id', ''),
                'bank_id': request.form.get('bank_id', type=int) or bank['id'],
                'options': {key: request.form.get(key, '') for key in LETTERS},
                'options_translate': {key: request.form.get(f'translate_{key}', '') for key in LETTERS},
                'stem_images': [line for line in request.form.get('stem_images', '').splitlines() if line.strip()],
                'explanation_images': [line for line in request.form.get('explanation_images', '').splitlines() if line.strip()],
                'tags': [t.strip() for t in request.form.get('tags', '').replace('，', ',').split(',') if t.strip()],
            }
    return render_template('edit.html', question=row, editing=bool(qid), error=error, choices=choices()), 400 if error else 200


@app.post('/questions/<path:qid>/delete')
def delete_question(qid):
    with get_db() as conn:
        conn.execute('DELETE FROM questions WHERE id=?', (qid,))
        conn.execute('DELETE FROM favorites WHERE question_id=?', (qid,))
        conn.execute('UPDATE users SET current_seq_qid=NULL WHERE current_seq_qid=?', (qid,))
        conn.execute('UPDATE user_bank_progress SET current_seq_qid=NULL WHERE current_seq_qid=?', (qid,))
    flash('题目已删除，已有答题记录仍保留。', 'success')
    return redirect(url_for('questions'))


@app.route('/questions/import', methods=['GET', 'POST'])
def import_questions():
    error = None
    if request.method == 'POST':
        try:
            upload = request.files.get('file')
            if not upload or not upload.filename:
                raise ValueError('请选择 CSV 或 JSON 文件。')
            raw_text = upload.read().decode('utf-8-sig')
            filename = upload.filename.lower()
            is_json = filename.endswith('.json') or raw_text.lstrip().startswith(('[', '{'))

            target_mode = request.form.get('target_mode', 'existing')
            if target_mode == 'new':
                new_name = request.form.get('new_bank_name', '').strip()
                new_desc = request.form.get('new_bank_description', '').strip()
                if not new_name and is_json:
                    try:
                        meta = json.loads(raw_text)
                        if isinstance(meta, dict) and isinstance(meta.get('bank'), dict):
                            new_name = str(meta['bank'].get('name') or '').strip()
                            new_desc = new_desc or str(meta['bank'].get('description') or '').strip()
                    except json.JSONDecodeError:
                        pass
                if not new_name:
                    new_name = Path(upload.filename).stem
                bank = create_bank(new_name, new_desc)
                target_bank_id = bank['id']
            else:
                target_bank_id = request.form.get('bank_id', type=int) or current_bank()['id']
                if not get_bank(target_bank_id):
                    target_bank_id = current_bank()['id']

            if is_json:
                added, updated = import_json(raw_text, bank_id=target_bank_id)
            else:
                added, updated = import_csv(raw_text, bank_id=target_bank_id)

            apply_active_scope(target_bank_id, '')
            bank_info = get_bank(target_bank_id)
            flash(f'已导入到「{bank_info["name"]}」：新增 {added} 题，更新 {updated} 题。', 'success')
            return redirect(url_for('questions'))
        except (ValueError, UnicodeError) as exc:
            error = '请使用 UTF-8 编码的 CSV 或 JSON 文件。' if isinstance(exc, UnicodeError) else str(exc)
    return render_template('import.html', error=error), 400 if error else 200


@app.get('/questions/export')
def export_questions():
    if request.args.get('template'):
        return Response(
            export_csv([]),
            mimetype='text/csv',
            headers={'Content-Disposition': 'attachment; filename=question-template.csv'},
        )
    bank = current_bank()
    _, where, params = filters(request.args.get('scope', 'all'), bank_id=bank['id'])
    rows = query('SELECT q.* FROM questions q' + where + ' ORDER BY CAST(q.id AS INTEGER),q.id', params)
    fmt = request.args.get('format', 'csv').lower()
    if fmt == 'json':
        return Response(
            export_json(rows, bank=bank),
            mimetype='application/json',
            headers={'Content-Disposition': 'attachment; filename=questions.json'},
        )
    return Response(
        export_csv(rows),
        mimetype='text/csv',
        headers={'Content-Disposition': 'attachment; filename=questions.csv'},
    )


@app.get('/', endpoint='index')
@app.get('/statistics', endpoint='statistics')
def index():
    uid = g.user['id']
    bank = current_bank()
    bid = bank['id']
    active_bc = current_bank_category(bid)
    bc_sql = ' AND q.bank_category=?' if active_bc else ''
    bc_params = (active_bc,) if active_bc else ()
    stats = query(
        'SELECT COUNT(*) AS attempts, COALESCE(SUM(h.correct),0) AS correct FROM history h '
        f'JOIN questions q ON q.id=h.question_id WHERE h.user_id=? AND q.bank_id=?{bc_sql}',
        (uid, bid, *bc_params),
        one=True,
    )
    stats['total'] = query(
        f'SELECT COUNT(*) AS n FROM questions q WHERE q.bank_id=?{bc_sql}',
        (bid, *bc_params),
        one=True,
    )['n']
    stats['answered'] = query(
        'SELECT COUNT(DISTINCT h.question_id) AS n FROM history h '
        f'JOIN questions q ON q.id=h.question_id WHERE h.user_id=? AND q.bank_id=?{bc_sql}',
        (uid, bid, *bc_params),
        one=True,
    )['n']
    stats['accuracy'] = round(100 * stats['correct'] / stats['attempts']) if stats['attempts'] else 0
    stats['progress'] = round(100 * stats['answered'] / stats['total']) if stats['total'] else 0
    stats['wrong'] = query(
        'SELECT COUNT(DISTINCT h.question_id) AS n FROM history h JOIN questions q '
        f'ON q.id=h.question_id WHERE h.user_id=? AND q.bank_id=?{bc_sql} AND h.correct=0',
        (uid, bid, *bc_params),
        one=True,
    )['n']
    groups = {}
    for field in ('category', 'difficulty'):
        groups[field] = query(
            f'SELECT COALESCE(NULLIF(q.{field},""),"未分类") AS name, '
            f'COUNT(*) AS n, ROUND(AVG(h.correct)*100) AS accuracy FROM history h '
            f'JOIN questions q ON h.question_id=q.id WHERE h.user_id=? AND q.bank_id=?{bc_sql} GROUP BY q.{field}',
            (uid, bid, *bc_params),
        )
    groups['bank_category'] = query(
        'SELECT q.bank_category AS name, COUNT(*) AS n, ROUND(AVG(h.correct)*100) AS accuracy '
        'FROM history h JOIN questions q ON h.question_id=q.id '
        'WHERE h.user_id=? AND q.bank_id=? AND q.bank_category!="" GROUP BY q.bank_category',
        (uid, bid),
    )
    groups['tag'] = query(
        'SELECT j.value AS name, COUNT(*) AS n, ROUND(AVG(h.correct)*100) AS accuracy '
        'FROM history h JOIN questions q ON h.question_id=q.id, json_each(q.tags) j '
        f'WHERE h.user_id=? AND q.bank_id=?{bc_sql} AND j.value!="" GROUP BY j.value ORDER BY n DESC',
        (uid, bid, *bc_params),
    )
    recent = query(
        'SELECT * FROM exam_sessions WHERE user_id=? AND bank_id=? AND completed=1 ORDER BY id DESC LIMIT 5',
        (uid, bid),
    )
    worst = query(
        'SELECT q.id,q.stem,COUNT(*) AS n FROM history h JOIN questions q ON q.id=h.question_id '
        f'WHERE h.user_id=? AND q.bank_id=?{bc_sql} AND h.correct=0 GROUP BY q.id ORDER BY n DESC LIMIT 5',
        (uid, bid, *bc_params),
    )
    return render_template('dashboard.html', stats=stats, groups=groups, recent=recent, worst=worst)


@app.get('/history')
def history():
    total = query('SELECT COUNT(*) AS n FROM history WHERE user_id=?', (g.user['id'],), one=True)['n']
    pages = max(1, (total + 19) // 20)
    page = min(max(1, request.args.get('page', 1, type=int)), pages)
    rows = query(
        'SELECT h.*,q.stem,datetime(h.timestamp,"localtime") AS display_time FROM history h '
        'LEFT JOIN questions q ON q.id=h.question_id WHERE h.user_id=? ORDER BY h.id DESC LIMIT 20 OFFSET ?',
        (g.user['id'], (page - 1) * 20),
    )
    return render_template('history.html', history=rows, total=total, page=page, pages=pages)


@app.post('/reset_history')
def reset_history():
    with get_db() as conn:
        conn.execute('DELETE FROM history WHERE user_id=?', (g.user['id'],))
        conn.execute('UPDATE users SET current_seq_qid=NULL WHERE id=?', (g.user['id'],))
        conn.execute('DELETE FROM user_bank_progress WHERE user_id=?', (g.user['id'],))
        conn.execute('DELETE FROM user_scope_progress WHERE user_id=?', (g.user['id'],))
    flash('答题历史与顺序进度已重置。', 'success')
    return redirect(url_for('index'))


def practice_ids(mode, bank_id=None):
    _, where, params = filters(mode if mode in ('wrong', 'favorites') else 'all', bank_id=bank_id)
    return [
        row['id']
        for row in query('SELECT q.* FROM questions q' + where + ' ORDER BY CAST(q.id AS INTEGER),q.id', params)
        if not unpack(row)['issue']
    ]


@app.get('/practice/<mode>')
def practice(mode):
    if mode not in ('random', 'sequential', 'wrong', 'favorites'):
        abort(404)
    bank = current_bank()
    ids = practice_ids(mode, bank_id=bank['id'])
    answered = {
        row['question_id']
        for row in query('SELECT DISTINCT question_id FROM history WHERE user_id=?', (g.user['id'],))
    }
    remaining = [qid for qid in ids if qid not in answered] if mode in ('random', 'sequential') else ids
    values, _, _ = filters(bank_id=bank['id'])
    effective_bc = values.get('bank_category', '')
    if mode == 'sequential':
        saved = get_seq_qid(g.user['id'], bank['id'], effective_bc)
        qid = saved if saved in ids else next(iter(remaining or ids), None)
    else:
        qid = random.choice(remaining) if remaining else None
    if not qid:
        return render_template('question.html', question=None, mode=mode)
    return redirect(url_for('show_question', qid=qid, **(dict(request.args) | {'mode': mode})))


@app.route('/question/<path:qid>', methods=['GET', 'POST'])
def show_question(qid, mode=None):
    mode = mode or request.args.get('mode', 'single')
    row = question(qid)
    if row is None:
        abort(404)
    uid = g.user['id']
    bid = row['bank_id']
    ids = practice_ids(mode, bank_id=bid)
    values, _, _ = filters(bank_id=bid)
    active_bc = current_bank_category(bid)
    effective_bc = values.get('bank_category', '')
    practice_filters = {
        key: value for key, value in values.items()
        if value and (key != 'bank_category' or value != active_bc)
    }
    if 'bank_category' in request.args and request.args.get('bank_category') != active_bc:
        practice_filters['bank_category'] = request.args.get('bank_category', '')
    status_rows = query(
        'SELECT h.question_id, h.correct FROM history h '
        'INNER JOIN (SELECT question_id, MAX(id) AS max_id FROM history WHERE user_id=? GROUP BY question_id) latest '
        'ON h.id = latest.max_id',
        (uid,),
    )
    status_map = {item['question_id']: int(item['correct']) for item in status_rows}
    answered = set(status_map.keys())
    result = query(
        'SELECT * FROM history WHERE id=? AND user_id=? AND question_id=?',
        (request.args.get('attempt'), uid, qid),
        one=True,
    )
    cur_idx = ids.index(qid) if qid in ids else -1
    start = cur_idx + 1 if cur_idx >= 0 else 0
    following = ids[start:] + ids[:start]
    next_unanswered_id = next((item for item in following if item not in answered | {qid}), None)
    next_id = ids[cur_idx + 1] if (cur_idx >= 0 and cur_idx + 1 < len(ids)) else (ids[0] if len(ids) > 1 else None)
    prev_id = ids[cur_idx - 1] if cur_idx > 0 else (ids[-1] if len(ids) > 1 else None)
    if request.method == 'POST':
        if row['issue']:
            flash('请先在题库管理中补全这道题。', 'error')
            return redirect(url_for('edit_question', qid=qid))
        answer, correct = grade(row, request.form.getlist('answer'))
        if not answer:
            flash('请先填写或选择答案。', 'error')
            return redirect(url_for('show_question', qid=qid, mode=mode, **practice_filters))
        with get_db() as conn:
            attempt = conn.execute(
                'INSERT INTO history (user_id,question_id,user_answer,correct) VALUES (?,?,?,?)',
                (uid, qid, answer, correct),
            ).lastrowid
        if mode == 'sequential':
            set_seq_qid(uid, bid, next_unanswered_id or next_id, effective_bc)
        return redirect(url_for('show_question', qid=qid, mode=mode, attempt=attempt, **practice_filters))
    if mode == 'sequential' and not result:
        set_seq_qid(uid, bid, qid, effective_bc)
    favorite = query('SELECT * FROM favorites WHERE user_id=? AND question_id=?', (uid, qid), one=True)
    next_url = (
        url_for('practice', mode='random', **practice_filters)
        if mode == 'random'
        else (url_for('show_question', qid=next_id, mode=mode, **practice_filters) if next_id else None)
    )
    prev_url = url_for('show_question', qid=prev_id, mode=mode, **practice_filters) if prev_id else None
    next_unanswered_url = (
        url_for('show_question', qid=next_unanswered_id, mode=mode, **practice_filters)
        if next_unanswered_id
        else None
    )
    sheet_items = [[item_id, status_map.get(item_id, -1)] for item_id in ids]
    sheet_counts = {
        'correct': sum(1 for _, s in sheet_items if s == 1),
        'wrong': sum(1 for _, s in sheet_items if s == 0),
        'unanswered': sum(1 for _, s in sheet_items if s == -1),
    }
    sheet_query = urlencode({'mode': mode, **practice_filters})
    return render_template(
        'question.html',
        question=row,
        mode=mode,
        result=result,
        favorite=favorite,
        next_url=next_url,
        prev_url=prev_url,
        next_unanswered_url=next_unanswered_url,
        position=cur_idx + 1 if cur_idx >= 0 else 1,
        total=len(ids),
        answered=len(set(ids) & answered),
        practice_filters=practice_filters,
        sheet_items=sheet_items,
        sheet_counts=sheet_counts,
        sheet_query=sheet_query,
    )


@app.route('/sequential/<path:qid>', methods=['GET', 'POST'])
def sequential_question(qid):
    return show_question(qid, 'sequential')


@app.post('/favorite/<path:qid>', endpoint='favorite')
@app.post('/unfavorite/<path:qid>', endpoint='unfavorite')
@app.post('/update_tag/<path:qid>', endpoint='update_tag')
def bookmark(qid):
    if question(qid) is None:
        abort(404)
    with get_db() as conn:
        if request.endpoint == 'unfavorite':
            conn.execute('DELETE FROM favorites WHERE user_id=? AND question_id=?', (g.user['id'], qid))
        else:
            conn.execute(
                'INSERT INTO favorites (user_id,question_id,tag) VALUES (?,?,?) '
                'ON CONFLICT(user_id,question_id) DO UPDATE SET tag=excluded.tag',
                (g.user['id'], qid, request.form.get('tag', '')),
            )
    return redirect(request.form.get('next') or url_for('show_question', qid=qid))


@app.get('/modes')
def modes():
    bank = current_bank()
    active_bc = current_bank_category(bank['id'])
    if active_bc:
        total = query(
            'SELECT COUNT(*) AS n FROM questions WHERE bank_id=? AND bank_category=?',
            (bank['id'], active_bc),
            one=True,
        )['n']
    else:
        total = query('SELECT COUNT(*) AS n FROM questions WHERE bank_id=?', (bank['id'],), one=True)['n']
    return render_template(
        'modes.html',
        total=total,
        selected_bc=active_bc,
        choices=choices(bank['id']),
    )


@app.post('/start_exam', endpoint='start_exam')
@app.post('/start_timed_mode', endpoint='start_timed_mode')
def start_exam():
    bank = current_bank()
    timed = request.endpoint == 'start_timed_mode' or request.form.get('mode') == 'timed'
    count = request.form.get('question_count', 10, type=int)
    minutes = request.form.get('duration', 10, type=int) if timed else 0
    if count < 1 or (timed and minutes < 1):
        flash('题量和限时需要大于 0。', 'error')
        return redirect(url_for('modes'))
    _, where, params = filters(bank_id=bank['id'])
    available = [unpack(row) for row in query('SELECT q.* FROM questions q' + where, params) if not unpack(row)['issue']]
    paper = random.sample(available, min(count, len(available)))
    if not paper:
        flash('当前条件下没有题目，请先添加题目或调整筛选。', 'error')
        return redirect(url_for('modes'))
    with get_db() as conn:
        exam_id = conn.execute(
            'INSERT INTO exam_sessions (user_id,bank_id,mode,question_ids,start_time,duration,paper) '
            'VALUES (?,?,?,?,?,?,?)',
            (
                g.user['id'],
                bank['id'],
                'timed' if timed else 'exam',
                json.dumps([q['id'] for q in paper]),
                datetime.now().isoformat(timespec='seconds'),
                minutes * 60,
                json.dumps(paper, ensure_ascii=False),
            ),
        ).lastrowid
    session['current_exam_id'] = exam_id
    return redirect(url_for('exam', exam_id=exam_id))


@app.route('/exam/<int:exam_id>', methods=['GET', 'POST'])
def exam(exam_id):
    record = query('SELECT * FROM exam_sessions WHERE id=? AND user_id=?', (exam_id, g.user['id']), one=True)
    if record is None:
        abort(404)
    paper = json.loads(record['paper'] or '[]')
    legacy = not paper and record['completed']
    if not paper and not record['completed']:
        paper = [row for qid in json.loads(record['question_ids']) if (row := question(qid))]
    if request.method == 'POST' and not record['completed']:
        for row in paper:
            row['user_answer'], row['correct'] = grade(row, request.form.getlist('answer_' + row['id']))
        score = round(100 * sum(row['correct'] for row in paper) / len(paper), 1) if paper else 0
        with get_db() as conn:
            changed = conn.execute(
                'UPDATE exam_sessions SET completed=1,score=?,paper=? WHERE id=? AND completed=0',
                (score, json.dumps(paper, ensure_ascii=False), exam_id),
            ).rowcount
            if changed:
                conn.executemany(
                    'INSERT INTO history (user_id,question_id,user_answer,correct) VALUES (?,?,?,?)',
                    [(g.user['id'], row['id'], row['user_answer'], row['correct']) for row in paper],
                )
        if session.get('current_exam_id') == exam_id:
            session.pop('current_exam_id', None)
        return redirect(url_for('exam', exam_id=exam_id))
    deadline = (
        (datetime.fromisoformat(record['start_time']) + timedelta(seconds=record['duration'])).timestamp() * 1000
        if record['duration']
        else 0
    )
    has_translation = any(q.get('has_translation') or q.get('stem_translate') or q.get('options_translate') for q in paper)
    return render_template('exam.html', exam=record, questions=paper, deadline=deadline, legacy=legacy, has_translation=has_translation)


@app.route('/exam', methods=['GET'])
@app.route('/timed_mode', methods=['GET'])
@app.route('/submit_exam', methods=['POST'])
@app.route('/submit_timed_mode', methods=['GET', 'POST'])
def current_exam():
    exam_id = session.get('current_exam_id')
    if exam_id and request.method == 'POST':
        return exam(exam_id)
    return redirect(url_for('exam', exam_id=exam_id) if exam_id else url_for('modes'))


@app.route('/browse')
@app.route('/search', methods=['GET', 'POST'])
@app.route('/filter', methods=['GET', 'POST'])
def old_list():
    return redirect(url_for('questions', **request.values))


@app.get('/random')
@app.get('/sequential_start')
@app.get('/only_wrong')
def old_practice():
    return practice({'/random': 'random', '/sequential_start': 'sequential', '/only_wrong': 'wrong'}[request.path])


@app.errorhandler(404)
def not_found(error):
    return render_template('error.html'), 404


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 32220)), debug=os.environ.get('FLASK_DEBUG') == '1')
