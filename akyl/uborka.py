"""Безопасная уборка тяжёлого (видео, рендеры, кэши) в папке проектов — с защитой важного в коде.

Зачем: `rm -rf` в чатах Claude лучше запретить настройками (deny `Bash(rm -rf *)`): одна опечатка в пути стирает
проект. Удаляй только этим скриптом — защита живёт здесь, а не в промпте.

  akyl uborka overview [папка]              где сколько тяжёлого (ничего не удаляет)
  akyl uborka folder <папка> [--yes]        после сдачи ролика или урока: всё тяжёлое в папке
  akyl uborka folder <папка> --frames       только кадры рендера (PNG/EXR последовательности), видео не трогать
  akyl uborka list <файл> [--yes]           удалить пути из списка (строка = путь, # — комментарий)
  akyl uborka cache [--yes]                 кэши сборки (__pycache__, node_modules/.cache) — пересоздаются сами
  --raw                                     разрешить «сырую» запись (cleanup.raw_names), когда готовое уже выложено

Без --yes — только показывает, что удалил бы и сколько освободится. С --yes — удаляет, пишет список удалённого
в папку (cleanup.deleted_list) и строку в журнал ~/.akyl/data/cleanup-journal.txt.
Старые имена тоже работают: obzor, rolik, spisok, kesh, --da, --kadry, --syryo.

Тяжёлое: видео (.mp4 .mov .webm .mkv .m4v .avi), несжатый звук (.wav .aif .aiff .flac), папки по имени
(node_modules, .cache, out*, render*, pub*, кандидаты, броллы, clips, стоки, кэш, …) и кадры рендера:
папка без подпапок, где ≥24 пронумерованных кадров (0001.png) и они ≥90 % файлов.
Не тронет никогда (даже из списка): всё вне cleanup.root, сам корень и папки проектов (cleanup.min_depth),
код и тексты, ключи (.env, .session), .git, .venv, .obsidian, сцены Blender (.blend, shots*.py, studio*.py),
а также твои cleanup.protected_names и cleanup.protected_paths. Symlink удаляется как ссылка, внутрь не идём.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import time
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from akyl import config  # noqa: E402

MEDIA = {".mp4", ".mov", ".webm", ".mkv", ".m4v", ".avi", ".wav", ".aif", ".aiff", ".flac"}
HEAVY_DIRS = {"node_modules", ".cache", "__pycache__", ".remotion", "кандидаты", "броллы", "brolls", "clips",
              "стоки", "кэш", "cache", "кадры-сырьё", "pub"}
HEAVY_PREFIX = ("out", "pub-", "render")
BASE_NEVER_NAMES = {".git", ".venv", ".obsidian", ".akyl"}
NEVER_FILE_EXT = {".env", ".session", ".py", ".ts", ".tsx", ".js", ".mjs", ".json", ".md", ".txt", ".html",
                  ".css", ".sh", ".command", ".yaml", ".yml", ".toml", ".srt", ".vtt", ".csv", ".mp3", ".m4a",
                  ".jpg", ".jpeg", ".png", ".webp", ".svg", ".gif", ".pdf", ".docx", ".key", ".blend", ".blend1"}
FRAME_RE = re.compile(r"^\d{3,5}\.(png|exr|jpe?g)$", re.I)
FRAME_MIN = 24
FRAME_SHARE = 0.9
JUNK_FILES = {".DS_Store", "Thumbs.db"}
FRAME_SKIP_PARTS = {"public", "assets"}  # входы монтажа (Remotion public/), там бывает единственная копия генерации
SCENE_EXT = {".blend", ".blend1"}
SCENE_RE = re.compile(r"^(shots|studio).*\.py$", re.I)
PURE_CACHE = {"node_modules", "__pycache__", ".cache", "cache", "кэш", ".remotion"}


class Rules:
    """Правила из настроек: корень, защищённые имена и пути."""

    def __init__(self, cfg=None, allow_raw: bool = False):
        c = config.get("cleanup", {}, cfg)
        root = c.get("root") or config.get("projects_dir", "~/Projects", cfg)
        self.root = Path(os.path.realpath(config.expand(root)))
        self.min_depth = int(c.get("min_depth", 2))
        self.never_names = BASE_NEVER_NAMES | set(c.get("protected_names") or [])
        self.never_paths = [self._abs(p) for p in (c.get("protected_paths") or [])]
        self.cache_ok = [self._abs(p) for p in (c.get("cache_ok") or [])]
        self.cache_ok += [p / "node_modules" / ".cache" for p in self.never_paths]
        self.raw = set(c.get("raw_names") or [])
        self.allow_raw = allow_raw
        self.heavy_dirs = HEAVY_DIRS | set(c.get("heavy_dirs") or [])
        self.deleted_list = c.get("deleted_list") or "_удалено.txt"

    def _abs(self, p) -> Path:
        p = config.expand(p)
        return Path(os.path.realpath(p if p.is_absolute() else self.root / p))


def under(p: Path, base: Path) -> bool:
    try:
        p.relative_to(base)
        return True
    except ValueError:
        return False


def frame_seq(d: Path) -> str | None:
    """'dir' — в папке только кадры рендера; 'files' — почти все кадры; None — не рендер. Только папки без подпапок."""
    if d.is_symlink() or not d.is_dir() or FRAME_SKIP_PARTS.intersection(d.parts):
        return None
    files = frames = 0
    try:
        with os.scandir(d) as it:
            for e in it:
                if e.is_dir(follow_symlinks=False):
                    return None
                if e.name in JUNK_FILES:
                    continue
                files += 1
                if not e.is_symlink() and FRAME_RE.match(e.name):
                    frames += 1
    except OSError:
        return None
    if frames < FRAME_MIN or frames < FRAME_SHARE * files:
        return None
    return "dir" if frames == files else "files"


def scene_inside(d: Path) -> str | None:
    for dp, dns, fs in os.walk(d):
        dns[:] = [n for n in dns if n not in PURE_CACHE]
        for f in fs:
            if Path(f).suffix.lower() in SCENE_EXT or SCENE_RE.match(f):
                return f
    return None


def size(p: Path) -> int:
    if p.is_symlink():
        return 0
    if p.is_file():
        return p.stat().st_size
    seen, total = set(), 0
    for dp, _, fs in os.walk(p):
        for f in fs:
            try:
                st = os.lstat(os.path.join(dp, f))
            except OSError:
                continue
            if st.st_ino in seen:
                continue
            seen.add(st.st_ino)
            total += st.st_size
    return total


def human(n: int) -> str:
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.2f} ГБ"
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.0f} МБ"
    return f"{n / 1024:.0f} КБ"


def real(p: Path) -> Path:
    """Настоящий путь (/var → /private/var), но сам путь-ссылку не раскрываем: ссылку удаляем как ссылку."""
    p = Path(os.path.abspath(p))
    return Path(os.path.realpath(p.parent)) / p.name


def why_protected(p: Path, R: Rules) -> str | None:
    """Причина, по которой путь трогать нельзя, или None."""
    p = real(p)
    if not under(p, R.root) or p == R.root:
        return f"вне {R.root}"
    if p.is_symlink():
        return None  # ссылку убрать можно: данные не трогаем
    rel = p.relative_to(R.root)
    if len(rel.parts) <= R.min_depth and p.is_dir():
        return "папка проекта целиком"
    hit = R.never_names.intersection(rel.parts) | {x for x in rel.parts if x.startswith(".venv")}
    if hit:
        return f"защищено: {sorted(hit)[0]}"
    if R.raw.intersection(rel.parts) and not R.allow_raw:
        return "сырая запись — удалять с --raw, когда готовое выложено"
    if any(under(p, c) for c in R.cache_ok):
        return None
    for n in R.never_paths:
        if under(p, n):
            return f"защищённый путь: {n}"
    name = p.name.lower()
    if name.startswith(".env") or name.endswith(".session"):
        return "ключи"
    if p.is_file():
        if p.suffix.lower() in MEDIA:
            return None
        if FRAME_RE.match(p.name) and frame_seq(p.parent):
            return None
        return f"не тяжёлый тип ({p.suffix or 'без расширения'})"
    if p.is_dir():
        if frame_seq(p) == "dir":
            return None
        if name not in PURE_CACHE:
            sc = scene_inside(p)
            if sc:
                return f"внутри сцена Blender ({sc})"
        if name in R.heavy_dirs or name.startswith(HEAVY_PREFIX):
            return None
        for dp, dns, fs in os.walk(p):  # произвольная папка — только если внутри одни медиа
            if R.never_names.intersection(dns):
                return "внутри защищённая папка"
            for f in fs:
                if Path(f).suffix.lower() in NEVER_FILE_EXT or f.startswith(".env"):
                    return f"внутри не только медиа ({f})"
        return None
    return "не найдено"


def find_heavy(folder: Path, R: Rules, only_frames: bool = False) -> list:
    out = []
    for dp, dns, fs in os.walk(folder):
        d = Path(dp)
        keep = []
        for n in dns:
            p = d / n
            if p.is_symlink():
                if n == "node_modules" and not only_frames:
                    out.append(p)
                continue
            low = n.lower()
            if n in R.never_names or (low in PURE_CACHE and only_frames):
                continue
            if frame_seq(p) == "dir":
                if not why_protected(p, R):
                    out.append(p)
            elif not only_frames and (low in R.heavy_dirs or low.startswith(HEAVY_PREFIX)) and not why_protected(p, R):
                out.append(p)
            else:
                keep.append(n)
        dns[:] = keep
        if frame_seq(d):
            out += [d / f for f in fs if FRAME_RE.match(f) and not (d / f).is_symlink() and not why_protected(d / f, R)]
        if only_frames:
            continue
        for f in fs:
            p = d / f
            if p.suffix.lower() in MEDIA and not p.is_symlink() and not why_protected(p, R):
                out.append(p)
    return out


def remove(p: Path):
    if p.is_symlink() or p.is_file():
        p.unlink()
    else:
        shutil.rmtree(p)


def journal() -> Path:
    return config.data_dir() / "cleanup-journal.txt"


def apply(paths: list, R: Rules, yes: bool, log_dir: Path | None = None):
    ok, total = [], 0
    for p in paths:
        r = why_protected(p, R)
        if r:
            print(f"  ⛔ {p} — {r}")
            continue
        s = size(p)
        total += s
        ok.append((p, s))
    for p, s in sorted(ok, key=lambda x: -x[1])[:40]:
        print(f"  {human(s):>10}  {p.relative_to(R.root)}")
    if len(ok) > 40:
        print(f"  … и ещё {len(ok) - 40}")
    print(f"Итого: {len(ok)} шт., {human(total)}")
    if not yes:
        print("Ничего не удалено (показ). Удалить: та же команда с --yes")
        return
    if not ok:
        print("Удалять нечего.")
        return
    stamp = time.strftime("%Y-%m-%d %H:%M")
    done, lines = 0, []
    for p, s in ok:
        try:
            remove(p)
            done += s
            lines.append((s, p))
        except Exception as e:
            print(f"  ⚠️ не удалось {p}: {e}")
    with journal().open("a", encoding="utf-8") as j:
        j.write("".join(f"{stamp}\t{human(s)}\t{p}\n" for s, p in lines))
    if log_dir:
        with (log_dir / R.deleted_list).open("a", encoding="utf-8") as f:
            f.write(f"# {stamp}, akyl uborka: освобождено {human(done)}\n")
            f.write("".join(f"{p.relative_to(log_dir)}\n" for _, p in lines))
    print(f"✅ Удалено {len(lines)} шт., освобождено {human(done)}. Журнал: {journal()}")


def overview(folder: Path, R: Rules):
    rows = []
    for top in sorted(p for p in folder.iterdir() if p.is_dir() and not p.name.startswith(".")):
        for sub in sorted(p for p in top.iterdir() if p.is_dir()) or [top]:
            h = find_heavy(sub, R)
            s = sum(size(p) for p in h)
            if s > 50 * 1024 ** 2:
                rows.append((s, sub, len(h)))
    for s, sub, n in sorted(rows, reverse=True):
        print(f"{human(s):>10}  {sub.relative_to(R.root) if under(sub, R.root) else sub}  ({n} шт.)")
    print(f"Всего тяжёлого: {human(sum(r[0] for r in rows))}")


def caches(R: Rules) -> list:
    out = []
    for dp, dns, _ in os.walk(R.root):
        d = Path(dp)
        if d.name == "node_modules":
            if ".cache" in dns:
                out.append(d / ".cache")
            dns[:] = []
            continue
        if "__pycache__" in dns:
            out.append(d / "__pycache__")
        dns[:] = [n for n in dns if n not in {".git", "__pycache__"} and not n.startswith(".venv")]
    return out


CMD = {"obzor": "overview", "rolik": "folder", "spisok": "list", "kesh": "cache"}


def main(argv=None):
    a = list(sys.argv[1:] if argv is None else argv)
    yes = bool({"--yes", "--da"} & set(a))
    frames = bool({"--frames", "--kadry"} & set(a))
    raw = bool({"--raw", "--syryo"} & set(a))
    a = [x for x in a if x not in ("--yes", "--da", "--frames", "--kadry", "--raw", "--syryo")]
    if not a:
        print(__doc__)
        return
    R = Rules(allow_raw=raw)
    cmd = CMD.get(a[0], a[0])
    if cmd == "overview":
        overview(Path(a[1]).expanduser().resolve() if len(a) > 1 else R.root, R)
    elif cmd == "folder":
        if len(a) < 2:
            sys.exit("нужна папка: akyl uborka folder <папка>")
        folder = Path(a[1]).expanduser().resolve()
        if not folder.is_dir() or not under(folder, R.root):
            sys.exit(f"Нет такой папки внутри {R.root}: {folder}")
        print(f"{'Кадры рендера' if frames else 'Тяжёлое'} в {folder.relative_to(R.root)}:")
        apply(find_heavy(folder, R, frames), R, yes, folder)
    elif cmd == "list":
        if len(a) < 2:
            sys.exit("нужен файл со списком путей")
        lst = Path(a[1]).expanduser().resolve()
        paths = []
        for line in lst.read_text(encoding="utf-8").splitlines():
            line = line.split("\t")[-1].strip()
            if not line or line.startswith("#"):
                continue
            p = Path(line).expanduser()
            p = p if p.is_absolute() else lst.parent / p
            if p.exists() or p.is_symlink():
                paths.append(real(p))
        apply(paths, R, yes)
    elif cmd == "cache":
        apply(caches(R), R, yes)
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
