"""Create a local graduation-project archive with per-file integrity hashes."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
from project_paths import PROJECT_ROOT
import sqlite3
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED


def create_backup(output):
    root = PROJECT_ROOT.parent
    output = Path(output).resolve()
    if output == root or root in output.parents:
        raise ValueError('备份必须放在毕业设计目录之外，避免把备份再次打包。')
    if output.exists():
        raise FileExistsError('目标文件已存在，请选择新的备份文件名。')
    output.parent.mkdir(parents=True, exist_ok=True)
    excluded = {'__pycache__', '.git', '.venv', 'node_modules', '.secrets'}
    files = sorted(p for p in root.rglob('*') if p.is_file()
                   and not set(p.relative_to(root).parts) & excluded
                   and not p.is_symlink()
                   and not p.name.startswith(('~$', '.env'))
                   and not p.name.endswith(('.pyc', '-wal', '-shm', '.inspect.ndjson')))
    entries = []
    with tempfile.TemporaryDirectory(prefix='coursework_backup_') as temporary:
        with ZipFile(output, 'x', ZIP_DEFLATED) as archive:
            for file in files:
                if file.suffix == '.sqlite3':
                    snapshot = Path(temporary) / file.name
                    source = sqlite3.connect(file.as_uri() + '?mode=ro', uri=True)
                    dest = sqlite3.connect(snapshot)
                    try:
                        source.backup(dest)
                        assert dest.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
                    finally:
                        dest.close()
                        source.close()
                    data = snapshot.read_bytes()
                else:
                    data = file.read_bytes()
                name = root.name + '/' + file.relative_to(root).as_posix()
                archive.writestr(name, data)
                entries.append(dict(path=name, bytes=len(data), sha256=hashlib.sha256(data).hexdigest()))
            manifest = dict(version=1, created=datetime.now().astimezone().isoformat(),
                            scope='本地毕业设计目录；不含Python环境和临时缓存；仅备份目录内历史数据库',
                            history_included=any(e['path'].endswith('/history.sqlite3') for e in entries),
                            files=entries)
            archive.writestr('备份清单.json', json.dumps(manifest, ensure_ascii=False, indent=2).encode('utf-8'))
    with ZipFile(output) as archive:
        assert archive.testzip() is None
        for entry in entries:
            assert hashlib.sha256(archive.read(entry['path'])).hexdigest() == entry['sha256']
    return dict(file=str(output), count=len(entries), bytes=output.stat().st_size,
                sha256=hashlib.sha256(output.read_bytes()).hexdigest(), history_included=manifest['history_included'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True, help='毕业设计目录之外的新ZIP路径')
    args = parser.parse_args()
    print(json.dumps(create_backup(args.output), ensure_ascii=False, indent=2))
