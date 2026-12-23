"""Encrypt durable runtime snapshots before publishing release assets."""
import argparse
import gzip
import os
import sqlite3
from pathlib import Path
from cryptography.fernet import Fernet


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=['encrypt','decrypt'])
    p.add_argument('source',type=Path)
    p.add_argument('destination',type=Path)
    args=p.parse_args()
    crypto=Fernet(os.environ['HUNTER_STATE_KEY'].encode())
    args.destination.parent.mkdir(parents=True,exist_ok=True)
    if args.mode=='encrypt':
        data=crypto.encrypt(gzip.compress(args.source.read_bytes(),compresslevel=6))
    else:
        data=crypto.decrypt(args.source.read_bytes())
        if data.startswith(b"\x1f\x8b"):
            data=gzip.decompress(data)
    args.destination.write_bytes(data)
    if args.mode=='decrypt':
        with sqlite3.connect(args.destination) as db:
            if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':
                raise RuntimeError('Invalid restored state')


if __name__=='__main__':
    main()
