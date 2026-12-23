"""Тесты akyl-core. Каждый тест — во временном HOME: настоящие ~/.akyl, LaunchAgents и Telegram не трогаются.

  bash tests/run.sh            (или: python3 -m unittest discover -s tests -v)

Фальшивые ключи и номера собираются из кусков прямо в тесте, чтобы сам файл тестов проходил проверку на секреты.
"""
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from akyl import config, namaz  # noqa: E402

PY = "/usr/bin/python3" if Path("/usr/bin/python3").exists() else sys.executable


def fake_tg_token():
    return "1234567" + "89:" + "AA" + "Gk" * 17


def fake_phone():
    return "+" + "99" + "6 555 12 34 56"


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="akyl-test-"))
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.akyl = self.home / ".akyl"
        self.akyl.mkdir()
        self.env = {**os.environ, "HOME": str(self.home), "AKYL_HOME": str(self.akyl), "AKYL_NO_ADDR": "1"}
        for k in ("AKYL_CONFIG", "AKYL_ENV", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "AKYL_STOP_WORDS_FILE",
                  "AKYL_SECRETS_CHECK", "GIT_DIR", "GIT_WORK_TREE"):
            self.env.pop(k, None)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cfg(self, text):
        (self.akyl / "config.yaml").write_text(text, encoding="utf-8")

    def run_py(self, script, *args, cwd=None, extra_env=None):
        env = {**self.env, **(extra_env or {})}
        return subprocess.run([PY, "-I", str(REPO / "akyl" / script), *map(str, args)], capture_output=True,
                              text=True, env=env, cwd=cwd or self.tmp, timeout=120)

    def git(self, repo, *args, extra_env=None):
        env = {**self.env, **(extra_env or {})}
        return subprocess.run(["git", "-C", str(repo), "-c", "user.name=test", "-c", "user.email=test@example.com",
                               *args], capture_output=True, text=True, env=env, timeout=60)


# ------------------------------------------------------------------ настройки

class TestConfig(unittest.TestCase):
    def test_yaml_subset(self):
        text = (
            "# комментарий\n"
            "name: \"Имя # не комментарий\"\n"
            "tz: Europe/Moscow  # комментарий\n"
            "n: 5\nf: 1.5\nyes_: true\nno_: false\nempty:\n"
            "quiet:\n  hours: \"23:00-08:00\"\n  lat:\n  deep:\n    x: 1\n"
            "list_deep:\n  - a\n  - \"b c\"\n"
            "list_same:\n- one\n- two\n"
            "inline: [x, 'y z', 3]\n"
            "after: ok\n"
        )
        d = config.parse_yaml(text)
        self.assertEqual(d["name"], "Имя # не комментарий")
        self.assertEqual(d["tz"], "Europe/Moscow")
        self.assertEqual((d["n"], d["f"], d["yes_"], d["no_"], d["empty"]), (5, 1.5, True, False, None))
        self.assertEqual(d["quiet"], {"hours": "23:00-08:00", "lat": None, "deep": {"x": 1}})
        self.assertEqual(d["list_deep"], ["a", "b c"])
        self.assertEqual(d["list_same"], ["one", "two"])
        self.assertEqual(d["inline"], ["x", "y z", 3])
        self.assertEqual(d["after"], "ok")

    def test_yaml_errors(self):
        with self.assertRaises(config.ConfigError):
            config.parse_yaml("a:\n\tb: 1\n")
        with self.assertRaises(config.ConfigError):
            config.parse_yaml("just text\n")

    def test_env(self):
        e = config.parse_env("# c\nexport A=1\nB=\"two words\"\nC='x'\nD=v # comment\nE=\n")
        self.assertEqual(e, {"A": "1", "B": "two words", "C": "x", "D": "v", "E": ""})

    def test_example_config(self):
        c = config.load(REPO / "config.example.yaml", fresh=True)
        self.assertIn("chat_id", c["telegram"])
        self.assertIs(c["quiet"]["namaz"], False)
        self.assertIsNone(c["quiet"]["lat"])
        self.assertEqual(c["launchd"]["prefix"], "com.akyl")
        self.assertEqual(c["notify"]["repeat"], 2)

    def test_env_example_has_only_names(self):
        e = config.parse_env((REPO / ".env.example").read_text(encoding="utf-8"))
        self.assertIn("TELEGRAM_BOT_TOKEN", e)
        self.assertTrue(all(v == "" for v in e.values()), "в .env.example не должно быть значений")


# ------------------------------------------------------------------ установка

class TestInstall(Env):
    def test_install_offline_no_launchd(self):
        r = subprocess.run(["bash", str(REPO / "install.sh"), "--offline"], capture_output=True, text=True,
                           env=self.env, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((self.akyl / "core" / "akyl" / "notify.py").exists())
        self.assertTrue((self.akyl / "config.yaml").exists())
        self.assertEqual((self.akyl / ".env").stat().st_mode & 0o777, 0o600)
        self.assertTrue(os.access(self.akyl / "bin" / "akyl", os.X_OK))
        self.assertTrue((self.akyl / "venv" / "bin" / "python3").exists())
        self.assertFalse((self.home / "Library" / "LaunchAgents").exists(), "без --launchd автозапуск не ставится")
        self.assertIn("Что заполнить", r.stdout)
        # повторная установка не затирает настройки
        (self.akyl / "config.yaml").write_text("owner_name: Тест\n", encoding="utf-8")
        r2 = subprocess.run(["bash", str(REPO / "install.sh"), "--offline"], capture_output=True, text=True,
                            env=self.env, timeout=300)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual((self.akyl / "config.yaml").read_text(encoding="utf-8"), "owner_name: Тест\n")
        # установленная команда работает
        r3 = subprocess.run([str(self.akyl / "bin" / "akyl"), "notify", "из установки", "--dry-run"],
                            capture_output=True, text=True, env=self.env, timeout=60)
        self.assertIn("[dry-run] текст: из установки", r3.stdout)


# ------------------------------------------------------------------ уведомления и тишина

class TestNotify(Env):
    def setUp(self):
        super().setUp()
        self.cfg("tz: UTC\ntelegram:\n  chat_id: 12345\nquiet:\n  hours: \"\"\n")
        (self.akyl / ".env").write_text("TELEGRAM_BOT_TOKEN=" + fake_tg_token() + "\n", encoding="utf-8")

    def test_dry_run_text(self):
        r = self.run_py("notify.py", "привет", "--tag", "тест", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("sendMessage", r.stdout)
        self.assertIn("🎬 тест · привет", r.stdout)
        self.assertIn("mac: звук", r.stdout)
        self.assertIn("без звука: нет", r.stdout)
        self.assertNotIn(fake_tg_token(), r.stdout, "ключ бота нельзя печатать")
        self.assertFalse((self.akyl / "data" / "outbox.jsonl").exists(), "dry-run ничего не пишет в журнал")

    def test_dry_run_photo(self):
        img = self.tmp / "кадр.jpg"
        img.write_bytes(b"\xff\xd8\xff" + b"0" * 100)
        r = self.run_py("notify.py", "кадр", "--file", img, "--dry-run")
        self.assertIn("sendPhoto", r.stdout)

    def test_quiet_hours_silent(self):
        self.cfg("tz: UTC\ntelegram:\n  chat_id: 12345\nquiet:\n  hours: \"00:00-23:59\"\n")
        r = self.run_py("notify.py", "ночью", "--dry-run")
        self.assertIn("тихо: тихие часы", r.stdout)
        self.assertIn("без звука: да", r.stdout)
        self.assertNotIn("mac: звук", r.stdout)

    def test_manual_quiet(self):
        self.assertIn("тишина до", self.run_py("quiet.py", "on", "2").stdout)
        self.assertIn("тишина до", self.run_py("notify.py", "x", "--dry-run").stdout)
        self.run_py("quiet.py", "off")
        self.assertNotIn("тихо:", self.run_py("notify.py", "x", "--dry-run").stdout)

    def test_not_configured(self):
        (self.akyl / ".env").unlink()
        r = self.run_py("notify.py", "x", "--dry-run")
        self.assertEqual(r.returncode, 1)
        self.assertIn("не настроен", r.stdout)


class TestNamaz(unittest.TestCase):
    CFG = {"tz": "Europe/London", "quiet": {"namaz": True, "lat": 51.48, "lon": 0.0, "before_min": 5,
                                            "after_min": 30, "friday_after_min": 90, "asr": "hanafi"}}

    def test_order_and_noon(self):
        t = namaz.times_for(date(2027, 6, 21), self.CFG)
        order = [t[k] for k in ("fajr", "dhuhr", "asr", "maghrib", "isha")]
        self.assertEqual(order, sorted(order))
        self.assertEqual(t["dhuhr"].hour, 13)  # летнее время Лондона: солнечный полдень ≈ 13:02

    def test_window_and_plugin_off(self):
        dh = namaz.times_for(date(2027, 6, 22), self.CFG)["dhuhr"]
        self.assertEqual(namaz.window_now(dh + timedelta(minutes=10), self.CFG), "зухр")
        self.assertIsNone(namaz.window_now(dh + timedelta(minutes=50), self.CFG))
        off = {**self.CFG, "quiet": {**self.CFG["quiet"], "namaz": False}}
        self.assertIsNone(namaz.window_now(dh, off), "выключенный плагин молчит")
        nocoord = {**self.CFG, "quiet": {"namaz": True, "lat": None, "lon": None}}
        self.assertIsNone(namaz.window_now(dh, nocoord))

    def test_default_off(self):
        self.assertIs(config.DEFAULTS["quiet"]["namaz"], False)
        self.assertIsNone(config.DEFAULTS["quiet"]["lat"])


# ------------------------------------------------------------------ напоминания

class TestNapomni(Env):
    def setUp(self):
        super().setUp()
        self.cfg("tz: UTC\nquiet:\n  hours: \"\"\n")

    def test_add_list_remove(self):
        r = self.run_py("napomni.py", "add", "2030-01-01 10:00", "тест один")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("напомню 2030-01-01 10:00", r.stdout)
        r = self.run_py("napomni.py", "add", "завтра 09:00", "тест два", "--repeat", "day")
        self.assertIn("каждый день", r.stdout)
        r = self.run_py("napomni.py", "dobav", "21:00", "старое имя", "--povtor", "nedelya")
        self.assertEqual(r.returncode, 0, r.stderr)
        lst = self.run_py("napomni.py", "list").stdout
        self.assertEqual(len([ln for ln in lst.splitlines() if ln[:2] in ("1.", "2.", "3.")]), 3, lst)
        self.assertIn("тест один", lst)
        r = self.run_py("napomni.py", "remove", "3")
        self.assertIn("убрал: 2030-01-01 10:00 — тест один", r.stdout)
        lst = self.run_py("napomni.py", "list").stdout
        self.assertNotIn("тест один", lst)
        self.assertNotEqual(self.run_py("napomni.py", "remove", "9").returncode, 0)
        data = json.loads((self.akyl / "data" / "reminders.json").read_text(encoding="utf-8"))
        self.assertEqual(len(data), 2)

    def test_tick_dry_run(self):
        past = (datetime.utcnow() - timedelta(minutes=2)).strftime("%Y-%m-%d %H:%M")
        self.run_py("napomni.py", "add", past, "свежее")
        self.run_py("napomni.py", "add", "2020-01-01 10:00", "давнее")
        before = (self.akyl / "data" / "reminders.json").read_text(encoding="utf-8")
        r = self.run_py("napomni.py", "tick", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("отправил бы: ⏰ свежее", r.stdout)
        self.assertNotIn("давнее", r.stdout, "старше late_limit_hours — не шлём")
        self.assertEqual(before, (self.akyl / "data" / "reminders.json").read_text(encoding="utf-8"))

    def test_done_nothing(self):
        r = self.run_py("napomni.py", "done")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("ничего не звонит", r.stderr)


# ------------------------------------------------------------------ уборка

class TestUborka(Env):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / "Projects"
        self.f = self.root / "proekt" / "rolik1"
        (self.f / "out").mkdir(parents=True)
        (self.f / "kadry").mkdir()
        (self.f / "Архив").mkdir()
        for n in ("final.mp4", "golos.wav", "out/a.mp4", "Архив/b.mp4"):
            (self.f / n).write_bytes(b"0" * 2048)
        for i in range(1, 31):
            (self.f / "kadry" / f"{i:04d}.png").write_bytes(b"p")
        (self.f / "scene.py").write_text("print(1)\n")
        (self.f / "notes.md").write_text("заметки\n")
        (self.f / ".env").write_text("X=1\n")
        self.cfg(f"cleanup:\n  root: {self.root}\n  protected_names: [Архив]\n")

    def test_show_only(self):
        r = self.run_py("uborka.py", "folder", self.f)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        for n in ("final.mp4", "golos.wav", "rolik1/out", "rolik1/kadry"):
            self.assertIn(n, out)
        for n in ("scene.py", "notes.md", ".env", "b.mp4"):
            self.assertNotIn(n, out)
        self.assertIn("Ничего не удалено", out)
        self.assertTrue((self.f / "final.mp4").exists() and (self.f / "kadry").exists())

    def test_yes_deletes_heavy_keeps_rest(self):
        r = self.run_py("uborka.py", "rolik", self.f, "--da")  # старые имена тоже работают
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.f / "final.mp4").exists())
        self.assertFalse((self.f / "out").exists())
        self.assertFalse((self.f / "kadry").exists())
        for n in ("scene.py", "notes.md", ".env", "Архив/b.mp4"):
            self.assertTrue((self.f / n).exists(), n)
        self.assertIn("final.mp4", (self.f / "_удалено.txt").read_text(encoding="utf-8"))
        self.assertTrue((self.akyl / "data" / "cleanup-journal.txt").exists())

    def test_frames_only(self):
        self.run_py("uborka.py", "folder", self.f, "--frames", "--yes")
        self.assertFalse((self.f / "kadry").exists())
        self.assertTrue((self.f / "final.mp4").exists())

    def test_protection(self):
        outside = self.tmp / "chuzhoe"
        outside.mkdir()
        self.assertNotEqual(self.run_py("uborka.py", "folder", outside).returncode, 0)
        lst = self.tmp / "spisok.txt"
        lst.write_text(f"{self.f / '.env'}\n{self.f / 'scene.py'}\n{self.root / 'proekt'}\n{outside}\n")
        r = self.run_py("uborka.py", "list", lst, "--yes")
        self.assertIn("ключи", r.stdout)
        self.assertIn("не тяжёлый тип", r.stdout)
        self.assertIn("папка проекта целиком", r.stdout)
        self.assertIn("вне", r.stdout)
        self.assertTrue((self.f / ".env").exists() and (self.f / "scene.py").exists() and outside.exists())


# ------------------------------------------------------------------ проверка на секреты

class TestSecrets(Env):
    def setUp(self):
        super().setUp()
        self.d = self.tmp / "files"
        self.d.mkdir()

    def scan(self, *paths, words=None):
        args = ["scan", *paths] + (["--words", words] if words else [])
        return self.run_py("secrets_check.py", *args)

    def test_finds_token(self):
        f = self.d / "bad.py"
        f.write_text(f'BOT = "{fake_tg_token()}"\n')
        r = self.scan(f)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("токен Telegram-бота", r.stdout)
        self.assertNotIn(fake_tg_token(), r.stdout, "значение ключа нельзя печатать целиком")

    def test_finds_phone_path_email_chat(self):
        f = self.d / "lichnoe.md"
        f.write_text(f"звонить {fake_phone()}\nпуть /Users/" + "someone/Projects\nпочта kto" + "@mail.ru\n"
                     "chat_id: " + "70012345678\n", encoding="utf-8")
        r = self.scan(f)
        self.assertEqual(r.returncode, 1)
        for kind in ("номер телефона", "личный путь", "e-mail", "chat_id"):
            self.assertIn(kind, r.stdout)

    def test_other_keys(self):
        f = self.d / "keys.txt"
        f.write_text("a = " + "sk-" + "ant-" + "x" * 30 + "\n" + "b = " + "AI" + "za" + "Q" * 35 + "\n"
                     + "c = " + "gh" + "p_" + "Z" * 36 + "\n")
        r = self.scan(f)
        for kind in ("ключ Anthropic", "ключ Google", "токен GitHub"):
            self.assertIn(kind, r.stdout)

    def test_clean_file_passes(self):
        f = self.d / "clean.py"
        f.write_text("print('привет')\nAPI = config.secret('TELEGRAM_BOT_TOKEN')\nmail = 'noreply@example.com'\n")
        r = self.scan(f)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("чисто", r.stdout)

    def test_stop_words_from_user(self):
        words = self.tmp / "words.txt"
        words.write_text("Секретноеимя\n", encoding="utf-8")
        f = self.d / "text.md"
        f.write_text("тут секретноеимя упоминается\n", encoding="utf-8")
        self.assertEqual(self.scan(f).returncode, 0, "без списка слово не ищется")
        r = self.scan(f, words=words)
        self.assertEqual(r.returncode, 1)
        self.assertIn("стоп-слово", r.stdout)
        (self.akyl / "config.yaml").write_text("secrets:\n  stop_words: [секретноеимя]\n", encoding="utf-8")
        self.assertEqual(self.scan(f).returncode, 1, "слово из config.yaml")

    def test_allow_mark(self):
        f = self.d / "doc.md"
        f.write_text(f"пример: {fake_phone()}  <!-- secrets: allow -->\n", encoding="utf-8")
        self.assertEqual(self.scan(f).returncode, 0)

    def test_git_hook_and_history(self):
        repo = self.tmp / "repo"
        repo.mkdir()
        self.git(repo, "init", "-q")
        env = {"AKYL_SECRETS_CHECK": str(REPO / "akyl" / "secrets_check.py")}
        r = self.run_py("secrets_check.py", "install-hook", repo, cwd=repo)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        (repo / "ok.txt").write_text("чисто\n")
        self.git(repo, "add", "ok.txt")
        r = self.git(repo, "commit", "-qm", "чистый коммит", extra_env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        (repo / "bad.txt").write_text(fake_tg_token() + "\n")
        self.git(repo, "add", "bad.txt")
        r = self.git(repo, "commit", "-qm", "с токеном", extra_env=env)
        self.assertNotEqual(r.returncode, 0, "хук должен остановить коммит")
        self.assertIn("Коммит остановлен", r.stdout + r.stderr)
        (repo / ".env").write_text("A=1\n")
        self.git(repo, "add", "-f", ".env")
        r = self.git(repo, "commit", "-qm", "env", extra_env=env)
        self.assertNotEqual(r.returncode, 0, ".env в коммит нельзя")
        # протащили в обход хука, потом удалили — история всё помнит
        self.git(repo, "commit", "-qm", "в обход", "--no-verify")
        self.git(repo, "rm", "-q", "bad.txt", ".env")
        self.git(repo, "commit", "-qm", "убрал", "--no-verify")
        self.assertEqual(self.run_py("secrets_check.py", "scan", repo, cwd=repo).returncode, 0)
        r = self.run_py("secrets_check.py", "history", repo, cwd=repo)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("токен Telegram-бота", r.stdout)
        self.assertIn(".env (в истории)", r.stdout)


# ------------------------------------------------------------------ автозапуск

class TestLaunchd(Env):
    def test_render_valid_plists(self):
        tmpl = sorted((REPO / "launchd").glob("*.plist.tmpl"))
        self.assertGreaterEqual(len(tmpl), 3)
        for t in tmpl:
            name = t.name[: -len(".plist.tmpl")]
            out = self.tmp / f"{name}.plist"
            r = self.run_py("launchd.py", "render", name, "--out", out)
            self.assertEqual(r.returncode, 0, r.stderr)
            text = out.read_text(encoding="utf-8")
            self.assertNotIn("{{", text)
            pl = plistlib.loads(text.encode())
            self.assertEqual(pl["Label"], f"com.akyl.{name}")
            self.assertTrue(pl["ProgramArguments"][-1].endswith((".py", "tick")))
            self.assertTrue(all(str(self.home) in pl[k] for k in ("StandardOutPath", "StandardErrorPath")))
            if shutil.which("plutil"):
                lint = subprocess.run(["plutil", "-lint", str(out)], capture_output=True, text=True)
                self.assertEqual(lint.returncode, 0, lint.stdout)
        self.assertFalse((self.home / "Library" / "LaunchAgents").exists(), "render ничего не ставит")

    def test_napomni_args(self):
        r = self.run_py("launchd.py", "render", "napomni")
        pl = plistlib.loads(r.stdout.encode())
        args = pl["ProgramArguments"]
        self.assertEqual(args[1:2], ["-I"])
        self.assertTrue(args[2].endswith("akyl/napomni.py") and args[3] == "tick")
        self.assertEqual(pl["StartInterval"], 60)

    def test_install_dry_run(self):
        r = self.run_py("launchd.py", "install", "napomni", "--dry-run")
        self.assertIn("[dry-run]", r.stdout)
        self.assertFalse((self.home / "Library" / "LaunchAgents").exists())


# ------------------------------------------------------------------ остальное

class TestMisc(Env):
    def test_tg_send_help_without_telethon(self):
        r = self.run_py("tg_send.py", "--help")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("login", r.stdout)

    def test_sluh_files_compile_on_39(self):
        for f in (REPO / "akyl" / "sluh").glob("*.py"):
            r = subprocess.run([PY, "-I", "-c", "import sys; compile(open(sys.argv[1]).read(), sys.argv[1], 'exec')",
                                str(f)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"{f.name}: {r.stderr}")

    def test_cli_help(self):
        r = subprocess.run([str(REPO / "bin" / "akyl")], capture_output=True, text=True, env=self.env)
        self.assertIn("akyl notify", r.stdout)

    def test_doctor_runs(self):
        self.cfg("tz: UTC\n")
        r = self.run_py("doctor.py")
        self.assertIn("настройки читаются", r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
