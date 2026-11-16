#!/usr/bin/env python3
"""Snapshot registry state, then validate each queued ticker independently."""
import argparse
import datetime as dt
import json
from pathlib import Path
import re

import lint_note_format
import registry
from safe_sync import digest

BASE = Path.home() / '.arthur-digest/earnings_notes'
ROOTS = [BASE / 'vault-staging', Path.home() / 'Documents/arthurwang_DB']


def event_paths(relative):
    rel = Path(relative)
    if rel.is_absolute() or '..' in rel.parts:
        raise ValueError('note_path must be vault-relative')
    paths = [root / rel for root in ROOTS]
    prefix = ('投資', '財報筆記')
    if rel.parts[:2] == prefix:
        paths.append(BASE / 'vault-mirror' / Path(*rel.parts[2:]))
    return paths


def snapshot(ticker):
    with registry.connect() as con:
        rows = [dict(r) for r in con.execute('SELECT * FROM earnings_events WHERE ticker=?', (ticker,))]
    for row in rows:
        hashes = {}
        for path in event_paths(row.get('note_path') or '.'):
            try:
                if path.is_file():
                    hashes[str(path)] = digest(path)
            except OSError:
                pass
        row['hashes'] = hashes
    return rows


def scalar(text, key):
    header = text.split('---', 2)[1] if text.startswith('---\n') else ''
    match = re.search(rf'^{key}:\s*(.*?)\s*$', header, re.M)
    return match.group(1).strip('\"\'') if match else ''


def quarter(value):
    match = re.search(r'(20\d{2})\s*Q([1-4])', value.upper())
    return f'{match[1]}Q{match[2]}' if match else ''


def validate_note(path, row, require_editorial=False):
    text = path.read_text()
    if require_editorial and scalar(text, 'editorial') != 'synthesis-v2':
        raise ValueError('new note must declare editorial: synthesis-v2')
    for field in ('ticker', 'report_date'):
        if scalar(text, field) != row[field]:
            raise ValueError(f'{field} does not match registry')
    if quarter(scalar(text, 'quarter')) != quarter(row['quarter']):
        raise ValueError('quarter does not match registry')
    timing = scalar(text, 'report_timing')
    reaction = scalar(text, 'reaction_date')
    if reaction:
        report_day = dt.date.fromisoformat(row['report_date'])
        reaction_day = dt.date.fromisoformat(reaction)
        if reaction_day < report_day or (timing == '盤後' and reaction_day == report_day):
            raise ValueError('reaction_date conflicts with report_timing')
    lint_result = lint_note_format.lint(path)
    if lint_result['status'] != 'PASS':
        raise ValueError('format lint failed')
    for target in re.findall(r'!\[\[([^\]]+)\]\]', text):
        target = target.split('|')[0].split('#')[0]
        attachment = path.parent / target
        if not attachment.resolve().is_relative_to(path.parent.resolve()):
            raise ValueError(f'attachment escapes note directory: {target}')
        if not attachment.is_file() or attachment.stat().st_size == 0:
            raise ValueError(f'missing or empty attachment: {target}')
    return lint_result


def verify(ticker, filed, before, require_editorial=False):
    errors = []
    old = {r['quarter']: r for r in before}
    for row in snapshot(ticker):
        if not row.get('note_path') or not row.get('report_date'):
            continue
        age = (dt.date.fromisoformat(filed) - dt.date.fromisoformat(row['report_date'])).days
        # 8-Ks can follow the actual release; don't require equal dates.
        if not 0 <= age <= 7:
            continue
        for path in event_paths(row['note_path']):
            try:
                if not path.is_file():
                    continue
                previous = old.get(row['quarter'], {})
                changed = previous.get('note_path') != row['note_path'] or digest(path) not in previous.get('hashes', {}).values()
                lint_result = validate_note(path, row, require_editorial=require_editorial and changed)
                # An old note from another release cannot satisfy this filing.
                if not changed and row['report_date'] != filed:
                    continue
                return {'ticker': ticker, 'filing_date': filed,
                        'status': 'generated' if changed else 'already_exists',
                        'quarter': row['quarter'], 'note_path': row['note_path'],
                        'validated_path': str(path),
                        'structural_coverage': lint_result.get('structural_coverage', [])}
            except (OSError, ValueError) as exc:
                errors.append(f'{path}: {exc}')
    return {'ticker': ticker, 'filing_date': filed, 'status': 'failed',
            'errors': errors or ['No validated note and registry event for this filing']}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('command', choices=['snapshot', 'verify'])
    ap.add_argument('ticker')
    ap.add_argument('filed')
    ap.add_argument('state', type=Path)
    args = ap.parse_args()
    if args.command == 'snapshot':
        args.state.write_text(json.dumps(snapshot(args.ticker), ensure_ascii=False))
        return 0
    result = verify(args.ticker, args.filed, json.loads(args.state.read_text()), require_editorial=True)
    if result['status'] != 'failed':
        with registry.connect() as con:
            if con.execute("SELECT 1 FROM sqlite_master WHERE name='earnings_filings'").fetchone():
                con.execute("UPDATE earnings_filings SET status='validated', note_path=? WHERE ticker=? AND filing_date=?",
                            (result['note_path'], args.ticker, args.filed))
    result_path = args.state.with_suffix('.result.json')
    temp = result_path.with_suffix('.tmp')
    temp.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    temp.replace(result_path)
    print(json.dumps(result, ensure_ascii=False))
    return int(result['status'] == 'failed')


if __name__ == '__main__':
    raise SystemExit(main())
