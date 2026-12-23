#!/usr/bin/env python3
"""Clean raw Feizhiyi / aviation JSON question banks into EXAM-MASTER standard JSON format.

Usage:
    python3 tools/clean_feizhiyi_json.py input.json -o cleaned.json --bank-name "航线科二"
    python3 tools/clean_feizhiyi_json.py input.json -o cleaned_embedded.json --bank-name "航线科二" --embed-images
"""
import argparse
import base64
import collections
import json
import mimetypes
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from db import is_feizhiyi_item, normalize_feizhiyi_item  # noqa: E402


def _fetch_as_data_uri(url, cache, timeout=15):
    if not url.startswith(('http://', 'https://')):
        return url
    if url in cache:
        return cache[url]
    req = urllib.request.Request(url, headers={'User-Agent': 'EXAM-MASTER-Cleaner/1.0'})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
        content_type = resp.headers.get_content_type() or mimetypes.guess_type(url)[0] or 'image/jpeg'
    encoded = base64.b64encode(data).decode('ascii')
    uri = f'data:{content_type};base64,{encoded}'
    cache[url] = uri
    return uri


def clean_file(input_path, output_path, bank_name, description='', embed_images=False):
    raw_text = Path(input_path).read_text(encoding='utf-8-sig')
    payload = json.loads(raw_text)
    if isinstance(payload, dict) and isinstance(payload.get('questions'), list):
        items = payload['questions']
    elif isinstance(payload, list):
        items = payload
    else:
        raise ValueError('输入 JSON 必须是题目数组或包含 questions 数组的对象。')

    cleaned = []
    seen = set()
    img_cache = {}
    stats = collections.Counter()
    tag_counts = collections.Counter()
    cat_counts = collections.Counter()
    bc_counts = collections.Counter()

    for idx, item in enumerate(items, 1):
        record = normalize_feizhiyi_item(item, index=idx) if is_feizhiyi_item(item) else item
        qid = str(record.get('id') or idx).strip()
        if qid in seen:
            qid = f'{qid}-{idx}'
        record['id'] = qid
        seen.add(qid)

        if embed_images:
            for field in ('stem_images', 'explanation_images'):
                embedded = []
                for src in record.get(field) or []:
                    try:
                        embedded.append(_fetch_as_data_uri(src, img_cache))
                        stats['embedded_ok'] += 1
                    except Exception as exc:
                        print(f'[WARN] 题目 {qid} 图片下载失败，保留原链接: {src} ({exc})', file=sys.stderr)
                        embedded.append(src)
                        stats['embedded_fail'] += 1
                record[field] = embedded

        cat_counts[record.get('category') or '未分类'] += 1
        if record.get('bank_category'):
            bc_counts[record['bank_category']] += 1
        for tag in record.get('tags') or []:
            tag_counts[tag] += 1
        if record.get('stem_translate'):
            stats['stem_translate'] += 1
        if record.get('options_translate'):
            stats['options_translate'] += 1
        if record.get('stem_images'):
            stats['stem_images'] += len(record['stem_images'])
        if record.get('explanation_images'):
            stats['explanation_images'] += len(record['explanation_images'])
        if record.get('teacher_guidance'):
            stats['teacher_guidance'] += 1

        cleaned.append(record)

    output_payload = {
        'bank': {
            'name': bank_name,
            'description': description,
        },
        'questions': cleaned,
    }
    Path(output_path).write_text(json.dumps(output_payload, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'清洗完成: {len(cleaned)} 题 -> {output_path}')
    print(f'章节分布: {dict(cat_counts)}')
    if bc_counts:
        print(f'必做/基础分布: {dict(bc_counts)}')
    print(f'标签分布: {dict(tag_counts)}')
    print(f'双语/媒体统计: {dict(stats)}')


def main():
    parser = argparse.ArgumentParser(description='清洗原始题库 JSON 为 EXAM-MASTER 标准 JSON 格式')
    parser.add_argument('input', help='原始 JSON 文件路径')
    parser.add_argument('-o', '--output', required=True, help='输出标准 JSON 文件路径')
    parser.add_argument('--bank-name', default='航线科二', help='目标题库名称')
    parser.add_argument('--description', default='', help='题库说明')
    parser.add_argument('--embed-images', action='store_true', help='将外链图片下载并转为 base64 data URI 内嵌')
    args = parser.parse_args()
    clean_file(args.input, args.output, args.bank_name, args.description, args.embed_images)


if __name__ == '__main__':
    main()
