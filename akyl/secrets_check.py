"""Проверка на ключи и личное перед публикацией: токены сервисов, номера телефонов, личные пути, chat_id, e-mail
и твои стоп-слова (имена, ники, клиенты).

  akyl secrets scan [путь …] [--words файл]   файлы (в git-репозитории — только то, что git видит)
  akyl secrets staged                          то, что сейчас добавлено в коммит (так зовёт хук pre-commit)
  akyl secrets history [репозиторий]           вся история git: каждый файл каждой версии и тексты коммитов
  akyl secrets install-hook [репозиторий]      поставить хук pre-commit в репозиторий

Стоп-слова берутся из secrets.stop_words в ~/.akyl/config.yaml, из ~/.akyl/stop-words.txt (слово на строку),
из файла .stop-words.local в корне репозитория (его не коммить, он в .gitignore) и из --words.
Так список личного не попадает в код. Сравнение без учёта регистра, по подстроке.

Строку, где совпадение — не секрет, можно пометить комментарием `secrets: allow`. Свои исключения — регулярные
выражения в secrets.allow. Код выхода: 0 — чисто, 1 — нашлось (печатает файл:строку и вид находки, само значение скрыто).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from akyl import config  # noqa: E402

MAX_BYTES = 5 * 1024 * 1024
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".mypy_cache", ".pytest_cache"}
BINARY_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".icns", ".ttf", ".otf", ".woff", ".woff2",
              ".mp4", ".mov", ".mp3", ".m4a", ".wav", ".aiff", ".flac", ".zip", ".gz", ".tgz", ".pdf", ".onnx", ".bin"}
FORBIDDEN_FILES = re.compile(
    r"(^|/)(\.env(\.[^/]*)?|[^/]*\.session(-journal)?|[^/]*cookies[^/]*\.txt|[^/]*\.pem|[^/]*\.p12|[^/]*\.pfx|"
    r"id_rsa|id_ed25519|client_secret[^/]*\.json|[^/]*-token\.json|\.stop-words\.local)$", re.I)
FORBIDDEN_OK = re.compile(r"(^|/)\.env\.example$", re.I)
ALLOW_MARK = "secrets: allow"

# (вид, выражение). Порядок важен: частные шаблоны раньше общих, пересечения не дублируются.
PATTERNS = [
    ("ключ Anthropic", r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    ("ключ OpenRouter", r"sk-or-v1-[A-Za-z0-9]{20,}"),
    ("ключ OpenAI", r"sk-(?:proj-|svcacct-)?[A-Za-z0-9_\-]{20,}"),
    ("ключ ElevenLabs", r"\bsk_[a-f0-9]{32,}\b"),
    ("токен Telegram-бота", r"\b\d{8,10}:AA[0-9A-Za-z_\-]{30,}"),
    ("ключ Google", r"AIza[0-9A-Za-z_\-]{30,}"),
    ("токен GitHub", r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b|github_pat_[A-Za-z0-9_]{30,}"),
    ("токен Slack", r"\bxox[abprs]-[0-9A-Za-z\-]{10,}"),
    ("ключ AWS", r"\bAKIA[0-9A-Z]{16}\b"),
    ("токен Hugging Face", r"\bhf_[A-Za-z0-9]{30,}\b"),
    ("приватный ключ", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    ("ключ в присваивании", r"\b[A-Z0-9_]*(?:API_KEY|TOKEN|SECRET|PASSWORD|API_HASH)\b\s*[:=]\s*[\"']?[A-Za-z0-9_\-+/]{20,}"),
    ("agent_id", r"\bagent_[0-9a-z]{20,}\b"),
    ("chat_id", r"(?i)\bchat_?id\b[\"']?\s*[:=]\s*[\"']?-?\d{6,}|(?<![\d])-100\d{10,}\b"),
    ("WhatsApp-номер", r"\b\d{10,15}@(?:s\.whatsapp\.net|c\.us|g\.us)\b"),
    ("номер телефона", r"\b99[2-8]\d{9}\b|\b[78]9\d{9}\b"),
    ("номер телефона", r"(?<![\w+])\+\d[\d \-()]{8,18}\d"),
    ("личный путь", r"/Users/(?!Shared\b)[A-Za-z0-9._\-]+|/home/[a-z_][a-z0-9_.\-]*|[Cc]:\\\\?Users\\\\?[A-Za-z0-9._\-]+"),
    ("e-mail", r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"),
]
COMPILED = [(k, re.compile(p)) for k, p in PATTERNS]
DEFAULT_ALLOW = [
    r"noreply@", r"no-reply@", r"@users\.noreply\.github\.com", r"@example\.(com|org|net)", r"^git@github\.com",
    r"@localhost",
]


def _digits(s: str) -> int:
    return sum(ch.isdigit() for ch in s)


class Checker:
    def __init__(self, words=None, cfg=None, repo: Path | None = None):
        sec = config.get("secrets", {}, cfg)
        self.allow = [re.compile(p) for p in DEFAULT_ALLOW + list(sec.get("allow") or [])]
        self.skip = [re.compile(p) for p in (sec.get("skip_paths") or [])]
        ws = [w for w in (sec.get("stop_words") or []) if w]
        files = [config.home() / "stop-words.txt"]
        if repo:
            files.append(repo / ".stop-words.local")
        if words:
            files.append(Path(words).expanduser())
        env_words = os.environ.get("AKYL_STOP_WORDS_FILE")
        if env_words:
            files.append(Path(env_words).expanduser())
        for f in files:
            if f.is_file():
                ws += [ln.strip() for ln in f.read_text(encoding="utf-8").splitlines()
                       if ln.strip() and not ln.strip().startswith("#")]
        self.words = sorted({w.lower() for w in ws}, key=len, reverse=True)

    def allowed(self, val: str) -> bool:
        return any(a.search(val) for a in self.allow)

    def line(self, text: str) -> list:
        if ALLOW_MARK in text:
            return []
        hits, spans = [], []
        for kind, rx in COMPILED:
            for m in rx.finditer(text):
                a, b = m.span()
                if any(a < y and b > x for x, y in spans):
                    continue
                val = m.group(0)
                if kind == "номер телефона" and val.startswith("+") and not 10 <= _digits(val) <= 15:
                    continue
                if self.allowed(val):
                    continue
                spans.append((a, b))
                hits.append((kind, val))
        low = text.lower()
        for w in self.words:
            if w in low:
                hits.append(("стоп-слово", w))
        return hits

    def text(self, name: str, data: str) -> list:
        out = []
        for n, ln in enumerate(data.splitlines(), 1):
            for kind, val in self.line(ln):
                out.append((name, n, kind, val))
        return out

    def skip_path(self, name: str) -> bool:
        return any(s.search(name) for s in self.skip)


def mask(val: str) -> str:
    val = val.strip()
    return val[:4] + "…" + f"({len(val)} симв.)" if len(val) > 6 else "…"


def decode(b: bytes) -> str | None:
    if b"\0" in b[:8192]:
        return None
    return b.decode("utf-8", errors="replace")


def git(repo: Path, *args, inp: bytes | None = None) -> bytes:
    r = subprocess.run(["git", "-C", str(repo), "-c", "core.quotepath=off", *args], input=inp, capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="replace").strip() or "git: ошибка")
    return r.stdout


def repo_root(p: Path) -> Path | None:
    if not shutil.which("git"):
        return None
    r = subprocess.run(["git", "-C", str(p if p.is_dir() else p.parent), "rev-parse", "--show-toplevel"],
                       capture_output=True, text=True)
    return Path(r.stdout.strip()) if r.returncode == 0 else None


def _file_name_problem(name: str) -> str | None:
    if FORBIDDEN_FILES.search(name) and not FORBIDDEN_OK.search(name):
        return "файл с ключами/сессией — не для git"
    return None


def report(found: list, extra: list) -> int:
    for name, problem in extra:
        print(f"✗ {name}: {problem}")
    for name, n, kind, val in found:
        print(f"✗ {name}:{n}: {kind}: {mask(val)}")
    total = len(found) + len(extra)
    if total:
        print(f"Найдено: {total}. Убери это (ключи — в ~/.akyl/.env, личное — в config.yaml или *.example).")
        return 1
    print("✓ чисто: ключей и личного не найдено")
    return 0


def scan(paths: list, words=None) -> int:
    found, extra = [], []
    for raw in paths or ["."]:
        p = Path(raw).expanduser().resolve()
        root = repo_root(p)
        ck = Checker(words, repo=root)
        if root and p.is_dir():
            names = git(root, "ls-files", "-co", "--exclude-standard", "-z", "--", str(p)).decode().split("\0")
            files = [root / n for n in names if n]
        elif p.is_dir():
            files = []
            for dp, dns, fs in os.walk(p):
                dns[:] = [d for d in dns if d not in SKIP_DIRS]
                files += [Path(dp) / f for f in fs]
        else:
            files = [p]
        for f in files:
            rel = str(f.relative_to(root)) if root and str(f).startswith(str(root)) else str(f)
            if not f.is_file() or ck.skip_path(rel):
                continue
            prob = _file_name_problem(rel)
            if prob:
                extra.append((rel, prob))
                continue
            if f.suffix.lower() in BINARY_EXT or f.stat().st_size > MAX_BYTES:
                continue
            data = decode(f.read_bytes())
            if data is not None:
                found += ck.text(rel, data)
    return report(found, extra)


def staged() -> int:
    root = repo_root(Path.cwd())
    if not root:
        sys.exit("не git-репозиторий")
    ck = Checker(repo=root)
    names = [n for n in git(root, "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").decode().split("\0") if n]
    found, extra = [], []
    for n in names:
        if ck.skip_path(n):
            continue
        prob = _file_name_problem(n)
        if prob:
            extra.append((n, prob))
            continue
        size = int(git(root, "cat-file", "-s", f":{n}").decode().strip() or 0)
        if size > MAX_BYTES:
            extra.append((n, f"файл больше {MAX_BYTES // 1024 // 1024} МБ"))
            continue
        if Path(n).suffix.lower() in BINARY_EXT:
            continue
        data = decode(git(root, "show", f":{n}"))
        if data is not None:
            found += ck.text(n, data)
    code = report(found, extra)
    if code:
        print("Коммит остановлен хуком pre-commit (akyl secrets).")
    return code


def history(repo=None, words=None) -> int:
    root = repo_root(Path(repo or ".").expanduser().resolve())
    if not root:
        sys.exit("не git-репозиторий")
    ck = Checker(words, repo=root)
    found, extra = [], []
    if not git(root, "rev-list", "--all").strip():
        return report(found, extra)
    objs = {}
    for ln in git(root, "rev-list", "--all", "--objects").decode(errors="replace").splitlines():
        sha, _, path = ln.partition(" ")
        if path:
            objs.setdefault(sha, path)
    if objs:
        check = git(root, "cat-file", "--batch-check", inp="\n".join(objs).encode() + b"\n").decode().splitlines()
        blobs = [ln.split()[0] for ln in check if len(ln.split()) >= 3 and ln.split()[1] == "blob"
                 and int(ln.split()[2]) <= MAX_BYTES]
        seen_names = set()
        for sha in objs:
            name = objs[sha]
            if name not in seen_names:
                seen_names.add(name)
                prob = _file_name_problem(name)
                if prob:
                    extra.append((name + " (в истории)", prob))
        for sha in blobs:
            name = objs[sha]
            if ck.skip_path(name) or Path(name).suffix.lower() in BINARY_EXT:
                continue
            data = decode(git(root, "cat-file", "blob", sha))
            if data is not None:
                found += [(f"{name}@{sha[:7]}", n, k, v) for _, n, k, v in ck.text(name, data)]
    log = git(root, "log", "--all", "--format=%H%x00%B%x1e").decode(errors="replace")
    for rec in log.split("\x1e"):
        if "\0" in rec:
            sha, msg = rec.strip().split("\0", 1)
            found += [(f"коммит {sha[:7]}", n, k, v) for _, n, k, v in ck.text("msg", msg)]
    return report(found, extra)


def install_hook(repo=None) -> int:
    root = repo_root(Path(repo or ".").expanduser().resolve())
    if not root:
        sys.exit("не git-репозиторий")
    src = config.core_dir() / "hooks" / "pre-commit"
    hooks = Path(git(root, "rev-parse", "--git-path", "hooks").decode().strip())
    hooks = hooks if hooks.is_absolute() else root / hooks
    hooks.mkdir(parents=True, exist_ok=True)
    dst = hooks / "pre-commit"
    if dst.exists() and dst.read_bytes() != src.read_bytes():
        sys.exit(f"в {dst} уже есть свой хук — допиши в него строку: python3 -I {config.core_dir() / 'akyl' / 'secrets_check.py'} staged")
    shutil.copyfile(src, dst)
    dst.chmod(0o755)
    print(f"✓ хук поставлен: {dst}")
    return 0


def main():
    a = sys.argv[1:]
    words = None
    if "--words" in a:
        i = a.index("--words")
        words = a[i + 1] if i + 1 < len(a) else None
        a = a[:i] + a[i + 2:]
    if not a:
        print(__doc__)
        return
    cmd, rest = a[0], a[1:]
    if cmd == "scan":
        sys.exit(scan(rest, words))
    if cmd == "staged":
        sys.exit(staged())
    if cmd == "history":
        sys.exit(history(rest[0] if rest else None, words))
    if cmd == "install-hook":
        sys.exit(install_hook(rest[0] if rest else None))
    print(__doc__)


if __name__ == "__main__":
    main()
