#!/usr/bin/env python3
"""Publish staged files without replacing any existing vault content.

Preflight the entire tree before copying. Conflicts/errors preserve staging;
new files are published atomically with an exclusive hard link. Cleanup happens
only after every destination and source has been checked by SHA-256.
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import tempfile


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def sync(stage, vault, dry_run=False):
    stage, vault = Path(stage), Path(vault)
    result = {'status': 'empty', 'copied': 0, 'identical': 0, 'conflicts': [], 'errors': []}
    if not stage.exists():
        return result
    try:
        # Fail explicitly when TCC prevents reading the destination.
        list(vault.iterdir())
        plan = []
        for src in sorted(stage.rglob('*')):
            if src.is_symlink():
                raise ValueError(f'symlink in staging: {src}')
            if not src.is_file():
                continue
            rel = src.relative_to(stage)
            dst = vault / rel
            if not dst.resolve().is_relative_to(vault.resolve()):
                raise ValueError(f'destination escapes vault: {rel}')
            sha = digest(src)
            if src.name.endswith('財報筆記.md'):
                import lint_note_format
                review = lint_note_format.lint(src)
                if review['status'] != 'PASS':
                    result['errors'].append(f'{rel}: validation failed ({review["n_fail"]} issues)')
                for attachment in re.findall(r'!\[\[([^\]]+)\]\]', src.read_text()):
                    attachment = attachment.split('|')[0].split('#')[0]
                    staged = src.parent / attachment
                    existing = dst.parent / attachment
                    if not staged.resolve().is_relative_to(src.parent.resolve()) or not existing.resolve().is_relative_to(dst.parent.resolve()):
                        result['errors'].append(f'{rel}: attachment escapes note directory: {attachment}')
                    elif not any(p.is_file() and p.stat().st_size > 0 for p in (staged, existing)):
                        result['errors'].append(f'{rel}: missing attachment: {attachment}')
            if dst.exists() or dst.is_symlink():
                if dst.is_symlink() or not dst.is_file() or digest(dst) != sha:
                    result['conflicts'].append(str(rel))
                else:
                    result['identical'] += 1
            plan.append((src, dst, sha))
        if result['conflicts']:
            result['status'] = 'conflict'
            return result
        if result['errors']:
            result['status'] = 'invalid'
            return result
        if dry_run:
            result['status'] = 'ready' if plan else 'empty'
            result['would_copy'] = len(plan) - result['identical']
            return result
        for src, dst, sha in plan:
            if not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp = tempfile.mkstemp(prefix='.earnings-', dir=dst.parent)
                os.close(fd)
                try:
                    shutil.copy2(src, tmp)
                    if digest(Path(tmp)) != sha:
                        raise ValueError(f'source changed while copying: {src}')
                    # Never replace a destination created since preflight.
                    os.link(tmp, dst)
                    result['copied'] += 1
                finally:
                    Path(tmp).unlink(missing_ok=True)
        for src, dst, sha in plan:
            if digest(src) != sha or digest(dst) != sha:
                raise ValueError(f'content changed; staging retained: {src}')
        for src, _, _ in plan:
            src.unlink()
        for directory in sorted(stage.rglob('*'), key=lambda p: len(p.parts), reverse=True):
            if directory.is_dir():
                try:
                    directory.rmdir()
                except OSError:
                    pass
        result['status'] = 'synced' if plan else 'empty'
    except (OSError, ValueError) as exc:
        result['status'] = 'error'
        result['errors'].append(f'{type(exc).__name__}: {exc}')
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--stage', type=Path, default=Path.home() / '.arthur-digest/earnings_notes/vault-staging')
    ap.add_argument('--vault', type=Path, default=Path.home() / 'Documents/arthurwang_DB')
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()
    state = args.stage.parent / 'state'
    state.mkdir(parents=True, exist_ok=True)
    with (state / 'sync.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(json.dumps({'status': 'error', 'errors': ['sync already running']}))
            return 1
        result = sync(args.stage, args.vault, args.dry_run)
        if not args.dry_run:
            tmp = state / 'sync_status.tmp'
            tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2))
            tmp.replace(state / 'sync_status.json')
    print(json.dumps(result, ensure_ascii=False))
    return int(result['status'] in ('conflict', 'invalid', 'error'))


if __name__ == '__main__':
    raise SystemExit(main())
