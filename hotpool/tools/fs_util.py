"""跨平台排他文件锁与原子写入工具 (Linux 原生 fcntl.flock, Windows 兼容 msvcrt)."""
from contextlib import contextmanager
import json, os, tempfile
from pathlib import Path


@contextmanager
def file_lock(lock_path):
    p = Path(lock_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('a+', encoding='utf-8') as f:
        try:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        except ImportError:
            import msvcrt, time
            f.seek(0)
            if p.stat().st_size == 0:
                f.write('0')
                f.flush()
            while True:
                try:
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.02)
            try:
                yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def atomic_write_text(path, content):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=p.parent, prefix=f'.{p.name}.', delete=False) as f:
            tmp = Path(f.name)
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    finally:
        if tmp is not None and tmp.exists():
            tmp.unlink(missing_ok=True)


def atomic_write_jsonl(path, rows):
    atomic_write_text(path, ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))
