"""Encrypt durable runtime snapshots before publishing release assets."""
import argparse
import gzip
import os
import sqlite3
from pathlib import Path
from cryptography.fernet import Fernet


REQUIRED_TABLES = {
    'vacancies','aliases','observations','runner_runs','imported_announcements',
    'coverage_events','source_checks','source_state',
}


def validate_sqlite(path):
    path=Path(path)
    if not path.is_file():
        raise RuntimeError('SQLite snapshot is missing')
    uri='file:'+str(path.resolve())+'?mode=ro'
    with sqlite3.connect(uri, uri=True) as db:
        integrity=db.execute('PRAGMA integrity_check').fetchone()[0]
        if integrity!='ok':
            raise RuntimeError('SQLite integrity check failed')
        tables={row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        missing=REQUIRED_TABLES-tables
        if missing:
            raise RuntimeError('SQLite snapshot missing application tables: '+', '.join(sorted(missing)))


def consistent_backup(source, destination):
    source=Path(source); destination=Path(destination)
    with sqlite3.connect(source) as src, sqlite3.connect(destination) as dst:
        src.backup(dst)
    validate_sqlite(destination)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=['encrypt','decrypt'])
    p.add_argument('source',type=Path)
    p.add_argument('destination',type=Path)
    args=p.parse_args()
    crypto=Fernet(os.environ['HUNTER_STATE_KEY'].encode())
    args.destination.parent.mkdir(parents=True,exist_ok=True)
    if args.mode=='encrypt':
        backup=args.destination.with_suffix(args.destination.suffix+'.backup.sqlite3')
        consistent_backup(args.source,backup)
        data=crypto.encrypt(gzip.compress(backup.read_bytes(),compresslevel=6))
        backup.unlink()
    else:
        data=crypto.decrypt(args.source.read_bytes())
        if data.startswith(b"\x1f\x8b"):
            data=gzip.decompress(data)
    temporary=args.destination.with_name(args.destination.name+'.tmp')
    temporary.write_bytes(data)
    if args.mode=='decrypt':
        validate_sqlite(temporary)
    os.replace(temporary,args.destination)


if __name__=='__main__':
    main()
