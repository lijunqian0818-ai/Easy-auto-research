"""Tests for tools/notify.py and the "notify" settings in tools/team_config.py.

No network and no real notification: the function that posts and the one that launches the desktop command
are replaced. Each test works in a throw-away project folder with its own "home" for the channel secrets.

    python -m unittest tests.test_notify -v
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import ckpt  # noqa: E402
import dashboard_hook  # noqa: E402
import notify  # noqa: E402
import savepoint  # noqa: E402
import team_config  # noqa: E402

TOPIC, KEY, SPT = "tp-SECRETtopic0123456789", "barkKEYsecret0123456789", "SPT_secretsecret0123456789"
FEISHU, SIGN = "https://open.feishu.cn/open-apis/bot/v2/hook/feishu-secret-id-0001", "feishuSIGNsecret"
HOOK = "https://hooks.example.com/services/T000/B000/hooksecretXYZ"
SECRETS = (TOPIC, KEY, SPT, FEISHU, "feishu-secret-id-0001", SIGN, HOOK, "hooksecretXYZ")
STATUS = """# 研究进度

**当前阶段：** 秘密想法：用量子退火证明 P=NP

| 阶段 | 状态 | 关卡 |
|---|---|---|
| 0 澄清想法 | ✅ 完成 | — |
| 1 秘密题目 | {one} | 🚦 关卡 1 |
| 2 理论建模 + 实验方案 | {two} | 🚦 关卡 2 |
"""
REPLACED = ("ROOT", "CONFIG", "_post", "_launch", "_beep", "_spawn", "_now", "_sleep", "_desktop_command",
            "PHONE_CAP", "LOCK_WAIT_S")


class Sandbox(unittest.TestCase):
    """A fake project (its path has a space and Chinese in it) and a fake home; nothing real is touched or sent."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ear-notify-")).resolve()
        self.root = self.tmp / "my proj 项目"
        self.root.mkdir()
        self._saved = [(notify, name, getattr(notify, name)) for name in REPLACED]
        self._saved += [(team_config, "PATH", team_config.PATH), (team_config, "ROOT", team_config.ROOT),
                        (dashboard_hook, "ROOT", dashboard_hook.ROOT), (dashboard_hook, "LOG", dashboard_hook.LOG),
                        (dashboard_hook, "LOG_DIR", dashboard_hook.LOG_DIR), (savepoint, "ROOT", savepoint.ROOT),
                        (ckpt, "ROOT", ckpt.ROOT)]
        notify.ROOT = team_config.ROOT = dashboard_hook.ROOT = ckpt.ROOT = self.root
        team_config.PATH = self.root / "team.json"
        dashboard_hook.LOG_DIR = self.root / ".dashboard"
        dashboard_hook.LOG = dashboard_hook.LOG_DIR / "events.jsonl"
        notify.CONFIG = self.tmp / "home" / ".easy-auto-research" / "notify.json"
        self.posts: list[tuple[str, dict]] = []
        self.toasts: list[list[str]] = []
        self.spawned: list[list[str]] = []
        self.beeps: list[int] = []
        self.reply: bytes | Exception | None = None  # None: the answer each service gives on success
        self.clock = [self.at(12)]
        notify._post = self.post
        notify._launch = lambda argv, timeout=8: (self.toasts.append(argv), (0, "0"))[1]
        notify._desktop_command = lambda title, body, sound=True, platform=None: ["show", title, body]
        notify._beep = lambda: self.beeps.append(1)
        notify._spawn = self.spawned.append
        notify._now = lambda: self.clock[0]
        notify._sleep = lambda seconds: self.clock.__setitem__(0, self.clock[0] + seconds)

    def tearDown(self):
        for module, name, value in self._saved:
            setattr(module, name, value)
        shutil.rmtree(self.tmp, ignore_errors=True)

    @staticmethod
    def at(hour: int, minute: int = 0, day: int = 5) -> float:
        return time.mktime((2026, 1, day, hour, minute, 0, 0, 0, -1))  # local time, whatever the zone

    def post(self, url: str, obj: dict, timeout: float = 8) -> bytes:
        self.posts.append((url, obj))
        if isinstance(self.reply, Exception):
            raise self.reply
        if self.reply is None:  # what each service really answers when it took the message
            if "wxpusher" in url:
                return b'{"code":1000,"msg":"\xe5\xa4\x84\xe7\x90\x86\xe6\x88\x90\xe5\x8a\x9f","success":true}'
            if url.endswith("/push"):
                return b'{"code":200,"message":"success","timestamp":1}'
            if "feishu" in url:
                return b'{"StatusCode":0,"StatusMessage":"success","code":0}'
            return b'{"errcode":0,"errmsg":"ok"}' if "hooks" in url else b'{"id":"x","event":"message"}'
        return self.reply

    def phone(self, **more) -> None:
        notify.save_channels({"ntfy": {"enabled": True, "topic": TOPIC}, **more})

    def switches(self, language: str = "", **changes) -> None:
        cfg = team_config.defaults()
        cfg["language"] = language
        cfg["notify"].update(changes)
        team_config.save(cfg)

    def status(self, one: str = "🔄 进行中", two: str = "⬜ 未开始") -> None:
        (self.root / "STATUS.md").write_text(STATUS.format(one=one, two=two), encoding="utf-8")

    def state(self) -> dict:
        return json.loads((self.root / ".dashboard" / "notify_state.json").read_text(encoding="utf-8"))

    def everything_written(self) -> str:
        """All text in the project folder, to prove that something is not in it."""
        return "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in self.root.rglob("*") if p.is_file())


class Channels(Sandbox):
    def all_on(self) -> None:
        notify.save_channels({"ntfy": {"enabled": True, "topic": TOPIC}, "bark": {"enabled": True, "key": KEY},
                              "wxpusher": {"enabled": True, "spt": SPT}, "feishu": {"enabled": True, "url": FEISHU, "secret": SIGN},
                              "webhook": {"enabled": True, "url": HOOK, "preset": "msgtype-text"}})

    def test_each_channel_gets_the_request_its_service_documents(self):
        self.all_on()
        result = notify.send("other", "Title", "Body", desktop=False)
        self.assertEqual(result["phone"], "send")
        self.assertEqual({name: r["ok"] for name, r in result["channels"].items()},
                         {"ntfy": True, "bark": True, "wxpusher": True, "feishu": True, "webhook": True})
        stamp = str(int(self.clock[0]))
        sign = base64.b64encode(hmac.new(f"{stamp}\n{SIGN}".encode(), b"", hashlib.sha256).digest()).decode()
        self.assertEqual(dict(self.posts), {
            "https://ntfy.sh/": {"topic": TOPIC, "title": "Title", "message": "Body", "priority": 4},
            "https://api.day.app/push": {"device_key": KEY, "title": "Title", "body": "Body", "group": "research"},
            "https://wxpusher.zjiecode.com/api/send/message/simple-push": {"spt": SPT, "summary": "Title", "content": "Body"},
            FEISHU: {"timestamp": stamp, "sign": sign, "msg_type": "text", "content": {"text": "Title\nBody"}},
            HOOK: {"msgtype": "text", "text": {"content": "Title\nBody"}}})

    def test_feishu_without_signature_and_the_other_webhook_presets(self):
        ch = {"url": FEISHU, "secret": ""}
        self.assertEqual(notify._request("feishu", ch, "T", "B"), (FEISHU, {"msg_type": "text", "content": {"text": "T\nB"}}))
        self.assertEqual(notify._request("webhook", {"url": HOOK, "preset": "text"}, "T", "B"), (HOOK, {"text": "T\nB"}))
        self.assertEqual(notify._request("webhook", {"url": HOOK, "preset": "content"}, "T", "B"), (HOOK, {"content": "T\nB"}))
        long = "A very long title, longer than WeChat shows"
        self.assertEqual(notify._request("wxpusher", {"spt": SPT}, long, "B")[1],
                         {"spt": SPT, "summary": long[:20], "content": long + "\nB"})
        own = {"topic": TOPIC, "server": "https://ntfy.example.org/"}
        self.assertEqual(notify._request("ntfy", own, "T", "B")[0], "https://ntfy.example.org/")

    def test_the_low_level_post_is_json_with_a_time_limit_and_only_goes_to_the_web(self):
        seen = {}

        class Reply:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, n=-1): return b"ok"

        def fake(request, timeout=None):
            seen.update(url=request.full_url, data=request.data, method=request.get_method(), timeout=timeout,
                        kind=request.get_header("Content-type"))
            return Reply()
        real, urllib.request.urlopen = urllib.request.urlopen, fake
        self.addCleanup(setattr, urllib.request, "urlopen", real)
        post = dict((name, value) for _, name, value in self._saved)["_post"]  # the real one
        self.assertEqual(post("https://ntfy.sh/", {"title": "关卡"}), b"ok")
        self.assertEqual((seen["url"], seen["method"], seen["timeout"], seen["kind"]), ("https://ntfy.sh/", "POST", 8, "application/json"))
        self.assertEqual(json.loads(seen["data"]), {"title": "关卡"})
        for bad in ("file:///etc/passwd", "ftp://x/y", "http://example.com/hook", "https://", "javascript:alert(1)"):
            with self.assertRaises(ValueError, msg=bad):
                post(bad, {})
        self.assertEqual(post("http://192.168.1.5:8080/ntfy", {}), b"ok", "a server on the home network may be plain http")

    def test_a_service_that_answers_no_is_a_failure_in_plain_words(self):
        for name, ch, reply, ok in (
                ("feishu", {"url": FEISHU, "secret": SIGN}, b'{"code":19021,"msg":"sign match fail"}', False),
                ("feishu", {"url": FEISHU, "secret": ""}, b'{"code":19024,"msg":"Key Words Not Found"}', False),
                ("feishu", {"url": FEISHU, "secret": ""}, b'{"StatusCode":0,"StatusMessage":"success"}', True),
                ("wxpusher", {"spt": SPT}, b'{"code":1001,"msg":"bad spt ' + SPT.encode() + b'"}', False),
                ("wxpusher", {"spt": SPT}, b'{"code":1000,"msg":"ok"}', True),
                ("bark", {"key": KEY, "server": notify.BARK}, b'{"code":200,"message":"success"}', True),
                ("bark", {"key": KEY, "server": notify.BARK}, b'{"code":400,"message":"no device"}', False),
                ("webhook", {"url": HOOK, "preset": "msgtype-text"}, b'{"errcode":93000,"errmsg":"invalid webhook url"}', False),
                ("webhook", {"url": HOOK, "preset": "msgtype-text"}, b'{"errcode":0,"errmsg":"ok"}', True),
                ("webhook", {"url": HOOK, "preset": "text"}, b"ok", True),
                ("webhook", {"url": HOOK, "preset": "content"}, b"", True),
                ("ntfy", {"topic": TOPIC, "server": notify.NTFY}, b'{"id":"x","event":"message"}', True)):
            self.reply = reply
            r = notify._send_one(name, ch, "T", "B")
            self.assertEqual(r["ok"], ok, (name, reply))
            self.assertTrue(r["why"])
            for secret in SECRETS:
                self.assertNotIn(secret, r["why"])

    def test_failures_are_one_plain_sentence_without_address_or_secret(self):
        self.status("🚦 等待用户")
        Channels.all_on(self)
        for error in (urllib.error.HTTPError(HOOK, 403, f"Forbidden for {TOPIC}", {}, None),
                      urllib.error.URLError(f"cannot reach {FEISHU} with {KEY}"), TimeoutError(f"timed out {HOOK}"),
                      ConnectionResetError(SPT), ValueError(f"unknown url type: {HOOK}"), RuntimeError(SIGN), KeyError(TOPIC)):
            self.reply = error
            for language in ("", "en"):
                self.switches(language)
                results = notify.test()
                self.assertEqual(set(results), {"desktop", "ntfy", "bark", "wxpusher", "feishu", "webhook"})
                for name, r in results.items():
                    self.assertEqual(r["ok"], name == "desktop", (name, error))
                    text = json.dumps(r, ensure_ascii=False)
                    self.assertFalse(any(s in text for s in SECRETS) or "http" in text.replace("HTTP", ""), text)
                    self.assertNotIn("Traceback", text)
        self.assertIn("403", notify.test()["ntfy"]["why"] if not setattr(self, "reply", urllib.error.HTTPError(HOOK, 403, "x", {}, None)) else "")
        self.reply = RuntimeError(SIGN)
        sent = notify.check("Stop", "s1")  # a gate, with every phone channel failing: nothing raises
        self.assertEqual([n["kind"] for n in sent], ["gate"])
        self.assertTrue(sent[0]["channels"]["desktop"]["ok"])
        written = self.everything_written() + json.dumps(sent, ensure_ascii=False)
        for secret in SECRETS:
            self.assertNotIn(secret, written)

    def test_masked_shows_only_the_last_four_characters(self):
        self.assertEqual(notify.masked()["ntfy"], {"enabled": False, "configured": False, "hint": ""})
        Channels.all_on(self)
        notify.save_channels({"bark": {"enabled": False, "key": "shortkey"}})
        m = notify.masked()
        self.assertEqual(m["desktop"], {"enabled": True, "configured": True, "hint": ""})
        self.assertEqual(m["ntfy"], {"enabled": True, "configured": True, "hint": "…6789"})
        self.assertEqual(m["bark"], {"enabled": False, "configured": True, "hint": "…"}, "a short secret shows nothing of itself")
        self.assertEqual(m["feishu"], {"enabled": True, "configured": True, "hint": "…0001", "signed": True})
        self.assertEqual(m["webhook"], {"enabled": True, "configured": True, "hint": "…tXYZ", "preset": "msgtype-text"})
        text = json.dumps([m, notify.settings()], ensure_ascii=False)
        for secret in SECRETS + ("shortkey",):
            self.assertNotIn(secret, text)

    def test_save_channels_keeps_what_is_left_out_and_takes_a_pasted_address_apart(self):
        self.phone()
        saved = json.loads(notify.CONFIG.read_text(encoding="utf-8"))["channels"]
        self.assertEqual(saved["ntfy"], {"enabled": True, "topic": TOPIC, "server": "https://ntfy.sh"})
        notify.save_channels({"ntfy": {"enabled": False}})  # the dashboard flips the switch without knowing the topic
        self.assertEqual(notify._channels()["ntfy"], {"enabled": False, "topic": TOPIC, "server": "https://ntfy.sh"})
        notify.save_channels({"ntfy": {"topic": None, "enabled": True}, "bark": {"key": f"https://bark.example.org/{KEY}/hello"}})
        chans = notify._channels()
        self.assertEqual(chans["ntfy"]["topic"], TOPIC)
        self.assertEqual(chans["bark"], {"enabled": False, "key": KEY, "server": "https://bark.example.org"})
        notify.save_channels({"ntfy": {"topic": " https://ntfy.sh/" + TOPIC + " ", "server": ""}})
        self.assertEqual(notify._channels()["ntfy"], {"enabled": True, "topic": TOPIC, "server": "https://ntfy.sh"})
        self.assertEqual(notify.save_channels({"ntfy": {"topic": ""}})["ntfy"], {"enabled": True, "configured": False, "hint": ""})
        self.assertEqual(notify._ready(), [], "switched on but not filled in is not ready")
        if os.name == "posix":
            self.assertEqual(notify.CONFIG.stat().st_mode & 0o777, 0o600)
        self.assertEqual([p.name for p in notify.CONFIG.parent.iterdir()], ["notify.json"], "no temp file left")

    def test_save_channels_refuses_bad_values_without_repeating_them(self):
        self.phone()
        before = notify.CONFIG.read_bytes()
        for bad in ({"ntfy": {"topic": "has space " + SIGN}}, {"ntfy": {"topic": "x" * 65}}, {"feishu": {"url": "http://evil.example/" + SIGN}},
                    {"feishu": {"url": "file:///c:/" + SIGN}}, {"webhook": {"preset": "xml"}}, {"webhook": {"url": 5}},
                    {"telegram": {"token": SIGN}}, {"ntfy": "on"}, {"ntfy": {"enabled": "yes"}}, {"ntfy": {"password": SIGN}},
                    {"feishu": {"secret": "two words"}}, [1], "x", None):
            for language in ("", "en"):
                self.switches(language)
                with self.assertRaises(ValueError, msg=bad) as caught:
                    notify.save_channels(bad)
                self.assertTrue(str(caught.exception))
                self.assertNotIn(SIGN, str(caught.exception))
            self.assertEqual(notify.CONFIG.read_bytes(), before, "nothing is written when something is wrong")

    def test_an_unreadable_settings_file_is_kept_as_a_backup(self):
        notify.CONFIG.parent.mkdir(parents=True)
        notify.CONFIG.write_text("{ my own notes, not JSON", encoding="utf-8")
        self.assertEqual(notify._ready(), [])
        self.assertIn(notify.TEXT["zh"]["unreadable"], notify._status_text())
        self.phone()
        self.assertEqual(notify.CONFIG.with_name("notify.json.bak").read_text(encoding="utf-8"), "{ my own notes, not JSON")
        self.assertEqual(notify._ready(), ["ntfy"])

    def test_hand_edited_nonsense_in_the_settings_file_is_ignored(self):
        notify.CONFIG.parent.mkdir(parents=True)
        notify.CONFIG.write_text(json.dumps({"channels": {
            "ntfy": {"enabled": "yes", "topic": TOPIC, "server": "ftp://x"}, "feishu": {"enabled": True, "url": "file:///x"},
            "webhook": {"enabled": True, "url": HOOK, "preset": "weird"}, "bark": [1], "more": {}}}), encoding="utf-8")
        chans = notify._channels()
        self.assertEqual(chans["ntfy"], {"enabled": False, "topic": TOPIC, "server": "https://ntfy.sh"})
        self.assertEqual((chans["feishu"]["url"], chans["webhook"]["preset"]), ("", "text"))
        self.assertEqual(notify._ready(), ["webhook"])

    def test_the_secrets_file_must_be_outside_the_project(self):
        inside = self.root / ".dashboard" / "notify.json"
        inside.parent.mkdir()
        inside.write_text(json.dumps({"channels": {"ntfy": {"enabled": True, "topic": TOPIC}}}), encoding="utf-8")
        for place in (inside, self.root / "notify.json", self.root / "sub" / ".." / "x.json"):
            notify.CONFIG = place
            for language in ("", "en"):
                self.switches(language)
                with self.assertRaises(ValueError) as caught:
                    notify.save_channels({"ntfy": {"enabled": True, "topic": TOPIC}})
                self.assertEqual(str(caught.exception), notify.TEXT[language or "zh"]["inside"])
            self.assertEqual(notify._ready(), [], "a file inside the project is not even read")
            self.assertFalse(notify.masked()["ntfy"]["configured"])
            self.assertIn(notify.TEXT["en"]["inside"], notify._status_text())
        self.assertFalse((self.root / "notify.json").exists())
        self.status("🚦 等待用户")
        self.assertEqual(notify.check("Stop")[0]["phone"], "off")
        self.assertEqual(self.posts, [])

    def test_the_environment_can_point_the_secrets_file_elsewhere(self):
        saved = os.environ.get("EAR_NOTIFY_CONFIG")
        self.addCleanup(lambda: os.environ.pop("EAR_NOTIFY_CONFIG", None) if saved is None
                        else os.environ.__setitem__("EAR_NOTIFY_CONFIG", saved))
        os.environ["EAR_NOTIFY_CONFIG"] = str(self.tmp / "elsewhere" / "n.json")
        self.assertEqual(notify._home_config(), self.tmp / "elsewhere" / "n.json")
        del os.environ["EAR_NOTIFY_CONFIG"]
        default = notify._home_config()  # only computed, never opened
        self.assertEqual((default.parent.name, default.name), (".easy-auto-research", "notify.json"))
        self.assertFalse(notify._inside(default, ROOT), "the default place is not inside the project")

    def test_a_new_topic_is_random_and_usable(self):
        topics = {notify.new_topic() for _ in range(20)}
        self.assertEqual(len(topics), 20)
        for topic in topics:
            self.assertRegex(topic, r"^ear-[A-Za-z0-9_-]{32}$")
        notify.save_channels({"ntfy": {"enabled": True, "topic": topics.pop()}})
        self.assertEqual(notify._ready(), ["ntfy"])


class Desktop(Sandbox):
    def setUp(self):
        super().setUp()
        self.command = dict((name, value) for _, name, value in self._saved)["_desktop_command"]  # the real one

    def test_windows_command_is_an_encoded_powershell_toast(self):
        argv = self.command("研究项目：关卡 it's", "阶段 1 <b> & \"q\" 'x'", True, "win32")
        self.assertTrue(argv[0].lower().endswith("powershell.exe"))
        self.assertEqual(argv[1:6], ["-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-EncodedCommand"])
        script = base64.b64decode(argv[6]).decode("utf-16-le")
        self.assertIn("<text>研究项目：关卡 it&apos;s</text><text>阶段 1 &lt;b&gt; &amp; &quot;q&quot; &apos;x&apos;</text>", script)
        self.assertIn("CreateToastNotifier('{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe')", script)
        self.assertIn("[int]$n.Setting", script)
        self.assertNotIn("audio", script)
        self.assertIn('<audio silent="true"/>', base64.b64decode(self.command("t", "b", False, "win32")[6]).decode("utf-16-le"))

    def test_mac_and_linux_commands(self):
        self.assertEqual(self.command('T "x"', "B \\ \"q\"", True, "darwin"),
                         ["osascript", "-e", 'display notification "B \\\\ \\"q\\"" with title "T \\"x\\"" sound name "Glass"'])
        self.assertNotIn("sound name", self.command("T", "B", False, "darwin")[2])
        real = shutil.which
        self.addCleanup(setattr, shutil, "which", real)
        shutil.which = lambda name, *a, **k: "/usr/bin/notify-send"
        self.assertEqual(self.command("-T", "B", True, "linux"), ["notify-send", "--", "-T", "B"])
        shutil.which = lambda name, *a, **k: None
        self.assertEqual(self.command("T", "B", True, "linux"), [])

    def test_a_notification_that_cannot_show_falls_back_to_a_sound(self):
        self.assertEqual(notify._desktop("T", "B"), {"ok": True, "why": "已发送"})
        self.assertEqual(self.toasts, [["show", "T", "B"]])
        notify._desktop_command = lambda *a, **k: ["C:/x/PowerShell.exe", "-EncodedCommand", "x"]
        notify._launch = lambda argv, timeout=8: (0, "1")  # Windows: notifications are switched off for the app
        self.assertEqual(notify._desktop("T", "B"), {"ok": False, "why": notify.TEXT["zh"]["deskoff"]})
        notify._launch = lambda argv, timeout=8: (1, "")
        self.assertEqual(notify._desktop("T", "B")["why"], notify.TEXT["zh"]["deskfail"])
        notify._launch = lambda argv, timeout=8: (_ for _ in ()).throw(FileNotFoundError("no powershell"))
        self.assertFalse(notify._desktop("T", "B")["ok"])
        notify._desktop_command = lambda *a, **k: []
        self.assertEqual(notify._desktop("T", "B")["why"], notify.TEXT["zh"]["nodesk"])
        self.assertEqual(len(self.beeps), 4)
        self.assertFalse(notify._desktop("T", "B", sound=False)["ok"])
        self.assertEqual(len(self.beeps), 4, "no sound when the user switched sound off")

    def test_desktop_switch_off_shows_nothing(self):
        self.switches(desktop=False)
        self.phone()
        self.status("🚦 等待用户")
        sent = notify.check("Stop")
        self.assertEqual((sent[0]["desktop"], list(sent[0]["channels"]), self.toasts), (False, ["ntfy"], []))


class Gates(Sandbox):
    def test_one_message_per_gate_and_again_after_the_row_left_it(self):
        self.phone()
        self.status()
        self.assertEqual(notify.check("Stop", "s1"), [])
        self.status("🚦 等待用户")
        sent = notify.check("Stop", "s1")
        self.assertEqual([(n["kind"], n["key"], n["desktop"], n["phone"]) for n in sent], [("gate", "gate:1:1", True, "send")])
        self.assertEqual((len(self.toasts), len(self.posts)), (1, 1))
        for event in ("", "Stop", "Notification", "PreToolUse", "SessionEnd"):
            self.assertEqual(notify.check(event, "s1", "idle_prompt"), [], event)
        (self.root / "STATUS.md").write_text("half written", encoding="utf-8")  # the lead is rewriting the file
        self.assertEqual(notify.check("Stop"), [])
        os.remove(self.root / "STATUS.md")
        self.assertEqual(notify.check("Stop"), [])
        self.status("🚦 等待用户")
        self.assertEqual(notify.check("Stop"), [], "a file that was unreadable for a moment does not ring twice")
        self.status("↺ 返工中")
        self.assertEqual(notify.check("Stop"), [])
        self.status("🚦 等待用户")
        self.assertEqual([n["key"] for n in notify.check("Stop")], ["gate:1:2"])
        self.status("✅ 完成", "🚦 等待用户")
        self.assertEqual([n["key"] for n in notify.check("Stop")], ["gate:2:1"])
        self.assertEqual((len(self.toasts), len(self.posts)), (3, 3))

    def test_the_message_says_only_the_neutral_name_the_stage_and_the_event(self):
        self.phone()
        self.status("🚦 等待用户")
        sent = notify.check("Stop")[0]
        self.assertEqual(sent["title"], "研究项目：关卡 1 在等你决定")
        self.assertEqual(sent["body"], "阶段 1（文献与新颖性）做到了关卡 1。请回到 Claude Code 看组长的汇报：同意就输入 /next，要返工就输入“/next 不通过：”再写上要改什么。")
        self.assertEqual(self.posts, [("https://ntfy.sh/", {"topic": TOPIC, "title": sent["title"], "message": sent["body"], "priority": 4})])
        self.assertEqual(self.toasts, [["show", sent["title"], sent["body"]]])
        out = json.dumps([sent, self.posts, self.toasts], ensure_ascii=False)
        # a doubled backslash is a Windows path written into JSON; on other systems "//" is in every https:// address
        for private in ("my proj", "项目”", self.root.name, str(self.tmp), "秘密", "量子", "P=NP", "STATUS",
                        *(["\\\\"] if os.sep == "\\" else [])):
            self.assertNotIn(private, out)

    def test_english_and_a_nickname(self):
        self.switches("en", nickname="Thesis")
        self.status("⬜ 未开始", "🚦 等待用户")
        sent = notify.check("Stop")[0]
        self.assertEqual(sent["title"], "Thesis: gate 2 is waiting for your decision")
        self.assertEqual(sent["body"], 'Stage 2 (Theory + experiment plan) has reached gate 2. Go back to Claude Code and read the lead\'s report: '
                                       'type /next to approve, or type "/next not approved:" followed by what to change.')
        self.assertEqual(sent["phone"], "off", "no phone channel is set up")
        self.switches("en")
        self.assertEqual(notify.settings()["nickname"], "Research project")
        self.assertNotRegex(json.dumps(notify.TEXT["en"], ensure_ascii=False), r"[\u4e00-\u9fff]")
        self.assertEqual(set(notify.TEXT["zh"]), set(notify.TEXT["en"]))

    def test_the_message_names_the_gate_not_only_the_stage(self):
        """Stage 4 (writing) has no gate, so stages 5 and 6 stop at gates 4 and 5; the guides and /next speak of gates."""
        rows = "\n".join(f"| {n} s{n} | {{s{n}}} | — |" for n in range(7))
        for language in ("zh", "en"):
            for stage, gate in ((1, 1), (2, 2), (3, 3), (5, 4), (6, 5), (0, None), (4, None)):
                self.switches(language)
                states = {f"s{n}": "✅ 完成" if n < stage else "🚦 等待用户" if n == stage else "⬜ 未开始" for n in range(7)}
                (self.root / "STATUS.md").write_text("| 阶段 | 状态 | 关卡 |\n|---|---|---|\n" + rows.format(**states), encoding="utf-8")
                (self.root / ".dashboard" / "notify_state.json").unlink(missing_ok=True)
                sent = notify.check("Stop")
                self.assertEqual([n["kind"] for n in sent], ["gate"], (language, stage))
                title, body = sent[0]["title"], sent[0]["body"]
                name = notify.TEXT[language]["stages"][stage]
                if language == "zh":
                    self.assertIn(f"阶段 {stage}（{name}）", body)
                    self.assertIn("Claude Code", body)
                    self.assertIn("/next", body)
                    self.assertIn("/next 不通过：", body)
                    self.assertNotIn("“通过”", body)
                    if gate is None:
                        self.assertEqual(title, "研究项目：在等你决定")
                        self.assertNotIn("关卡", title + body.split("。")[0])
                    else:
                        self.assertEqual(title, f"研究项目：关卡 {gate} 在等你决定")
                        self.assertIn(f"关卡 {gate}。", body)
                else:
                    self.assertIn(f"Stage {stage} ({name})", body)
                    self.assertIn("Claude Code", body)
                    self.assertIn("type /next to approve", body)
                    self.assertIn('"/next not approved:"', body)
                    if gate is None:
                        self.assertEqual(title, "Research project: waiting for your decision")
                        self.assertNotIn("gate", title.lower() + body.split(".")[0].lower())
                    else:
                        self.assertEqual(title, f"Research project: gate {gate} is waiting for your decision")
                        self.assertIn(f"has reached gate {gate}.", body)

    def test_gate_news_switched_off(self):
        self.switches(events={"gate": False, "permission": True, "run": True, "lead_error": True})
        self.status("🚦 等待用户")
        self.assertEqual(notify.check("Stop"), [])
        self.switches()
        self.assertEqual(notify.check("Stop"), [], "switching it on later does not bring up the old gate")


class Waiting(Sandbox):
    def test_permission_shows_on_the_computer_at_once_and_reaches_the_phone_only_if_nobody_comes(self):
        self.phone()
        sent = notify.check("Notification", "s1", "permission_prompt")
        self.assertEqual([(n["kind"], n["title"], n["desktop"], n["phone"]) for n in sent], [("permission", "研究项目：等你批准", True, "no")])
        self.assertEqual((len(self.toasts), self.posts), (1, []))
        self.assertTrue((self.root / ".dashboard" / "notify_pending").exists())
        self.assertEqual(notify.check("Notification", "s1", "permission_prompt"), [], "the same prompt again")
        self.clock[0] += 60
        self.assertEqual(notify.check(), [])
        self.clock[0] += 31
        late = notify.check()
        self.assertEqual([(n["desktop"], n["phone"], list(n["channels"])) for n in late], [(False, "send", ["ntfy"])])
        self.assertEqual(late[0]["body"], "组长等你批准已经 2 分钟，工作停在这里。")
        self.assertEqual((len(self.toasts), len(self.posts)), (1, 1))
        self.clock[0] += 600
        self.assertEqual(notify.check(), [], "one phone message per wait")

    def test_the_next_tool_use_or_prompt_clears_it(self):
        self.phone()
        for clears in ("PreToolUse", "UserPromptSubmit", "Stop", "SessionEnd"):
            self.clock[0] += 1000
            self.assertEqual(len(notify.check("Notification", "s1", "permission")), 1, clears)
            self.assertEqual(notify.check(clears, "another-session"), [])
            self.assertIn("s1", self.state()["waiting"])
            self.assertEqual(notify.check(clears, "s1"), [])
            self.assertEqual(self.state()["waiting"], {})
            self.assertFalse((self.root / ".dashboard" / "notify_pending").exists())
            self.clock[0] += 200
            self.assertEqual(notify.check(), [])
        self.assertEqual(self.posts, [])

    def test_five_minute_cooldown(self):
        self.assertEqual(len(notify.check("Notification", "s1", "permission_prompt")), 1)
        notify.check("PreToolUse", "s1")
        self.clock[0] += 120
        self.assertEqual(notify.check("Notification", "s1", "permission_prompt"), [])
        self.assertEqual(len(notify.check("Notification", "s2", "permission_prompt")), 1, "another session has its own")
        self.clock[0] += 181
        self.assertEqual(len(notify.check("Notification", "s1", "permission_prompt")), 1)
        self.assertEqual(len(self.toasts), 3)

    def test_idle_lead_and_other_notices(self):
        self.assertEqual(notify.check("Notification", "s1", "auth_success"), [])
        self.assertEqual(notify.check("Notification", "s1", ""), [])
        sent = notify.check("Notification", "s1", "idle_prompt")
        self.assertEqual([(n["title"], n["body"]) for n in sent], [("研究项目：等你回复", "组长这一轮做完了，在等你说下一步。")])
        notify.check("UserPromptSubmit", "s1")
        self.status("🚦 等待用户")
        self.clock[0] += 1000
        self.assertEqual([n["kind"] for n in notify.check("Stop", "s1")], ["gate"])
        self.assertEqual(notify.check("Notification", "s1", "idle_prompt"), [], "the gate message already said so")
        self.assertEqual(len(notify.check("Notification", "s1", "permission_prompt")), 1, "a permission is still news")

    def test_notification_types_are_matched_exactly(self):
        """The types Claude Code sends (hooks reference, Notification matcher) map to one meaning each; a dialog that is
        already answered or closed, a sign-in or a quota note is no reason to ask the user to come back."""
        expect = {"permission_prompt": "permission", "elicitation_dialog": "permission", "elicitation_url_dialog": "permission",
                  "idle_prompt": "idle", "agent_needs_input": "idle",
                  "permission": "permission", "idle": "idle",  # what on_hook passes on to check, and what Codex events become
                  "elicitation_complete": "", "elicitation_response": "", "auth_success": "", "auth_storage_failure": "",
                  "agent_completed": "", "quota_auto_resume_fired": "", "quota_auto_resume_stale": "",
                  "quota_auto_resume_disabled": "", "plugin_notification": "", "permission_prompt_v2": "", "my_idle_thing": ""}
        for kind, meaning in expect.items():
            self.assertEqual(notify._waiting_kind(kind, "Claude needs your permission"), meaning, kind)
        self.assertEqual(notify._waiting_kind("Permission_Prompt"), "permission", "case does not matter")
        self.assertEqual(notify._waiting_kind("", "Claude is waiting for your input"), "idle", "an older Claude Code sends only the sentence")
        notify.on_hook({"session": "s1", "event": "Notification", "kind": "elicitation_complete"})
        notify.on_hook({"session": "s1", "event": "Notification", "kind": "agent_needs_input"})
        self.assertEqual(self.spawned, [["check", "--wait", "--event=Notification", "--session=s1", "--kind=idle"]])
        self.assertEqual(notify.check("Notification", "s1", "elicitation_response"), [])
        self.assertEqual([n["title"] for n in notify.check("Notification", "s1", "agent_needs_input")], ["研究项目：等你回复"])

    def test_switched_off(self):
        self.switches(events={"gate": True, "permission": False, "run": True, "lead_error": True})
        self.assertEqual(notify.check("Notification", "s1", "permission_prompt"), [])
        self.assertEqual(self.toasts, [])

    def test_held_at_night_and_dropped_once_answered(self):
        self.phone()
        self.clock[0] = self.at(2)
        notify.check("Notification", "s1", "permission_prompt")
        self.clock[0] += 100
        self.assertEqual([n["phone"] for n in notify.check()], ["held"])
        notify.check("PreToolUse", "s1")
        self.clock[0] = self.at(9)
        self.assertEqual(notify.check(), [])
        self.assertEqual(self.posts, [])


class Runs(Sandbox):
    def test_units_that_finish_together_make_one_message(self):
        self.phone()
        notify.run_event("sgd-vs-adam", "lr=0.1_seed=0", "done")
        notify.run_event("sgd-vs-adam", "lr=0.1_seed=1", "done")
        notify.run_event("sgd-vs-adam", "lr=0.1_seed=2", "failed")
        notify.run_event("sgd-vs-adam", "x", "running")  # not something to tell
        self.assertEqual(self.spawned, [["check", "--wait", "--event=run"]], "one background process for the burst")
        self.assertEqual(notify.check("run"), [], "wait for the others to finish")
        self.assertFalse((self.root / ".dashboard" / "notify_queue.jsonl").exists())
        self.clock[0] += 30
        notify.run_event("sgd-vs-adam", "lr=0.01_seed=0", "done")
        self.assertEqual(notify.check(), [])
        self.clock[0] += 31
        sent = notify.check()
        self.assertEqual([(n["kind"], n["title"], n["body"], n["desktop"], n["phone"]) for n in sent], [
            ("run", "研究项目：实验需要你看一下", "实验单元：3 个完成，1 个失败。失败或中断的单元，用同一条命令可以接着跑。", True, "send")])
        self.assertEqual((len(self.toasts), len(self.posts)), (1, 1))
        self.assertNotIn("sgd", json.dumps([sent, self.posts, self.toasts]))
        self.assertEqual(notify.check(), [])

    def test_two_events_in_one_clock_tick_are_both_kept(self):
        self.phone()
        from unittest import mock
        with mock.patch.object(notify.time, "time_ns", return_value=1_797_000_000_000_000_000):  # a clock standing still
            notify.run_event("e", "u1", "done")
            notify.run_event("e", "u2", "done")
        self.assertEqual(len(list((self.root / ".dashboard").glob("notify_queue.ev-*.jsonl"))), 2)
        self.assertEqual(self.spawned, [["check", "--wait", "--event=run"]])

    def test_detail_names_the_units_and_a_single_unit_gets_its_duration(self):
        self.switches("en", detail=True)
        unit = self.root / "experiments" / "results" / "exp A" / "u 1"
        unit.mkdir(parents=True)
        (unit / "state.json").write_text(json.dumps({"started": 100, "updated": 99999, "active_seconds": 7500}), encoding="utf-8")
        notify.run_event("exp A", "u 1", "done")
        self.clock[0] += 61
        sent = notify.check()[0]
        self.assertEqual(sent["title"], "Research project: experiment progress")
        self.assertEqual(sent["body"], "Experiment units: 1 finished. Took 2 h 5 min.\nFinished: exp A/u 1")
        self.clock[0] += 5
        notify.run_event("../../etc", "passwd", "failed")  # not a unit name: ignored
        notify.run_event("e", "u2", "failed")
        self.clock[0] += 61
        self.assertEqual(notify.check(), [], "two summaries are at least ten minutes apart")
        self.clock[0] += 540
        self.assertEqual(notify.check()[0]["body"], "Experiment units: 1 failed. A failed or interrupted unit continues when the same "
                                                    "command is run again.\nFailed: e/u2")

    def test_interrupted_units_come_from_the_run_records(self):
        savepoint.ROOT = self.root

        def unit(name: str, status: str, age: float) -> None:
            folder = self.root / "experiments" / "results" / "e1" / name
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "state.json").write_text(json.dumps({"exp": "e1", "unit": name, "status": status,
                                                           "updated": time.time() - age, "started": 0}), encoding="utf-8")
        unit("old", "running", 5000)  # was already interrupted before notifications existed
        self.assertEqual(notify.check("Stop"), [])
        self.clock[0] += 3600
        self.assertEqual(notify.check("Stop"), [], "what was interrupted long ago is not news")
        unit("new", "running", 4000)
        unit("alive", "running", 1)
        self.assertEqual(notify.check("Stop"), [])
        self.assertEqual([(i["unit"], i["status"]) for i in self.state()["runs"]], [("new", "interrupted")])
        self.clock[0] += 61
        sent = notify.check("PreToolUse")
        self.assertEqual([n["body"] for n in sent], ["实验单元：1 个中断。失败或中断的单元，用同一条命令可以接着跑。"])
        self.clock[0] += 3600
        self.assertEqual(notify.check("Stop"), [], "told once")
        unit("new", "running", 3000)  # continued, and interrupted again
        notify.check("Stop")
        self.assertEqual(len(self.state()["runs"]), 1)

    def test_another_projects_run_records_are_not_read(self):
        folder = self.root / "experiments" / "results" / "e1" / "u"
        folder.mkdir(parents=True)
        (folder / "state.json").write_text(json.dumps({"status": "running", "updated": 1}), encoding="utf-8")
        notify.check("Stop")  # savepoint.ROOT still points at the real project: nothing may be taken from there
        self.assertNotIn("cut", self.state())

    def test_run_news_switched_off(self):
        self.switches(events={"gate": True, "permission": True, "run": False, "lead_error": True})
        notify.run_event("e", "u", "failed")
        self.clock[0] += 100
        self.assertEqual(notify.check(), [])
        self.assertEqual(self.state()["runs"], [])


class LeadError(Sandbox):
    def test_the_lead_stopped_on_an_error(self):
        self.phone()
        sent = notify.check("StopFailure", "s1", error="rate_limit")
        self.assertEqual([(n["kind"], n["title"], n["body"], n["desktop"], n["phone"]) for n in sent],
                         [("lead_error", "研究项目：组长停下了", "组长因为用量到了上限停下了，工作没有继续。", True, "send")])
        self.assertEqual(notify.check("StopFailure", "s1", error="rate_limit"), [], "not again within ten minutes")
        self.assertEqual(notify.check("StopFailure", "s1", error="billing_error")[0]["body"], "组长因为账单问题停下了，工作没有继续。")
        self.clock[0] += 601
        self.switches("en")
        raw = "something odd: prompt was 'prove P=NP' at C:/Users/me"
        self.assertEqual(notify.check("StopFailure", "s1", error=raw)[0]["body"], "The lead stopped because of an error. Work is not continuing.")
        self.assertEqual([notify._error_kind(e) for e in ("rate_limit", "billing_error", "authentication_failed", "server_error", "overloaded", "", None, 5)],
                         ["rate_limit", "billing", "auth", "server", "server", "other", "other", "other"])


class Quiet(Sandbox):
    def test_quiet_hours(self):
        cfg = {"quiet": [23, 8]}
        self.assertEqual([notify._quiet(cfg, self.at(h, m)) for h, m in ((22, 59), (23, 0), (3, 0), (7, 59), (8, 0), (12, 0))],
                         [False, True, True, True, False, False])
        self.assertEqual([notify._quiet({"quiet": [9, 17]}, self.at(h)) for h in (8, 9, 16, 17)], [False, True, True, False])
        self.assertFalse(any(notify._quiet({"quiet": [5, 5]}, self.at(h)) for h in range(24)))
        self.assertEqual(notify._quiet_end(cfg, self.at(23, 30)), self.at(8, day=6))
        self.assertEqual(notify._quiet_end(cfg, self.at(2)), self.at(8))

    def test_phone_messages_wait_for_the_morning_and_arrive_as_one(self):
        self.phone()
        self.status("🚦 等待用户")
        self.clock[0] = self.at(2)
        sent = notify.check("Stop", "s1")
        self.assertEqual([(n["kind"], n["desktop"], n["phone"]) for n in sent], [("gate", True, "held")])
        self.clock[0] = self.at(3, 30)
        self.assertEqual([n["phone"] for n in notify.check("StopFailure", "s1", error="rate_limit")], ["held"])
        self.assertEqual((len(self.toasts), self.posts), (2, []), "the computer still shows them")
        self.clock[0] = self.at(7, 59)
        self.assertEqual(notify.check(), [])
        self.clock[0] = self.at(8, 1)
        sent = notify.check()
        self.assertEqual([(n["kind"], n["desktop"], n["phone"]) for n in sent], [("digest", False, "send")])
        self.assertEqual(self.posts, [("https://ntfy.sh/", {"topic": TOPIC, "priority": 4, "title": "研究项目：免打扰期间有 2 条提醒", "message":
                                      "02:00 阶段 1（文献与新颖性）做到了关卡 1。请回到 Claude Code 看组长的汇报：同意就输入 /next，要返工就输入“/next 不通过：”再写上要改什么。\n03:30 组长因为用量到了上限停下了，工作没有继续。"})])
        self.assertEqual(len(self.toasts), 2)
        self.assertEqual(notify.check(), [])

    def test_one_held_message_goes_out_as_itself_and_a_settled_gate_is_dropped(self):
        self.phone()
        self.status("🚦 等待用户", "🚦 等待用户")
        self.clock[0] = self.at(23, 30)
        self.assertEqual([n["phone"] for n in notify.check("Stop")], ["held", "held"])
        self.status("✅ 完成", "🚦 等待用户")  # the user came back at night and passed gate 1
        self.clock[0] = self.at(1, day=6)
        notify.check("Stop")
        self.clock[0] = self.at(9, day=6)
        sent = notify.check()
        self.assertEqual([(n["kind"], n["key"], n["title"], n["phone"]) for n in sent], [("gate", "gate:2:1", "研究项目：关卡 2 在等你决定", "send")])
        self.assertEqual(len(self.posts), 1)

    def test_no_phone_channel_means_nothing_is_held(self):
        self.status("🚦 等待用户")
        self.clock[0] = self.at(2)
        self.assertEqual([n["phone"] for n in notify.check("Stop")], ["off"])
        self.assertEqual(self.state()["held"], [])

    def test_at_most_so_many_phone_messages_a_day(self):
        self.phone()
        notify.PHONE_CAP = 3
        got = [notify.send("other", f"t{i}", "b") for i in range(5)]
        self.assertEqual([g["phone"] for g in got], ["send", "send", "send", "capped", "capped"])
        self.assertEqual([p[1]["message"] for p in self.posts], ["b", "b", "b\n（今天的手机提醒已到 3 条上限，之后只在电脑上提醒。）"])
        self.assertEqual(len(self.toasts), 5, "the computer is not limited")
        self.clock[0] += 86400
        self.assertEqual(notify.send("other", "t", "b")["phone"], "send")
        self.assertEqual(notify.PHONE_CAP * 0 + dict((n, v) for _, n, v in self._saved)["PHONE_CAP"], 20)


class Send(Sandbox):
    def test_send_and_the_switches(self):
        self.phone()
        r = notify.send("other", "T", "B")
        self.assertEqual((r["desktop"], r["phone"], sorted(r["channels"])), (True, "send", ["desktop", "ntfy"]))
        r = notify.send("other", "T", "B", phone=False)
        self.assertEqual((r["desktop"], r["phone"], list(r["channels"])), (True, "no", ["desktop"]))
        self.switches(phone=False, desktop=False)
        r = notify.send("other", "T", "B")
        self.assertEqual((r["desktop"], r["phone"], r["channels"]), (False, "off", {}))
        self.switches(events={"gate": False, "permission": True, "run": True, "lead_error": True})
        self.assertEqual(notify.send("gate", "T", "B")["channels"], {})
        self.assertEqual((len(self.toasts), len(self.posts)), (2, 1))

    def test_test_message_goes_to_every_channel_that_is_on(self):
        self.assertEqual(notify.test(), {"desktop": {"ok": True, "why": "已发送"}})
        notify.save_channels({"ntfy": {"enabled": True, "topic": TOPIC}, "bark": {"enabled": True}, "wxpusher": {"spt": SPT}})
        self.clock[0] = self.at(3)  # a test is sent whatever the hour
        self.switches("en", phone=False)
        self.assertEqual(notify.test(), {"desktop": {"ok": True, "why": "sent"}, "ntfy": {"ok": True, "why": "sent"},
                                         "bark": {"ok": False, "why": "not filled in yet"}})
        self.assertEqual(self.posts, [("https://ntfy.sh/", {"topic": TOPIC, "title": "Research project: test message",
                                                            "message": "If you can read this, the channel works.", "priority": 4})])


class Hooks(Sandbox):
    def test_on_hook_starts_a_background_check_only_when_the_event_can_matter(self):
        s = {"session": "s1"}
        for ev in ({**s, "event": "PreToolUse", "tool": "Bash"}, {**s, "event": "UserPromptSubmit"}, {**s, "event": "SubagentStop"},
                   {**s, "event": "SubagentStart"}, {**s, "event": "PostToolUse"}, {**s, "event": "Notification", "kind": "auth_success"},
                   {**s, "event": "Notification", "message": ""}, {**s, "event": ""}, {}):
            notify.on_hook(ev)
        self.assertEqual(self.spawned, [])
        notify.on_hook({**s, "event": "Stop"})
        notify.on_hook({**s, "event": "Notification", "kind": "permission_prompt", "message": "Claude needs your permission to use Bash"})
        notify.on_hook({"session_id": "s2", "hook_event_name": "Notification", "message": "Claude is waiting for your input"})
        notify.on_hook({**s, "event": "Notification", "kind": "permission", "message": "Codex 在等你批准：Bash rm -rf secret-folder"})
        notify.on_hook({**s, "event": "StopFailure", "error": "rate_limit: you said 'prove P=NP'"})
        notify.on_hook({"session": "-rf\n--evil", "event": "SessionEnd"})
        self.assertEqual(self.spawned, [
            ["check", "--wait", "--event=Stop", "--session=s1"],
            ["check", "--wait", "--event=Notification", "--session=s1", "--kind=permission"],
            ["check", "--wait", "--event=Notification", "--session=s2", "--kind=idle"],
            ["check", "--wait", "--event=Notification", "--session=s1", "--kind=permission"],
            ["check", "--wait", "--event=StopFailure", "--session=s1", "--error=rate_limit"],
            ["check", "--wait", "--event=SessionEnd", "--session=-rf--evil"]])
        self.assertNotIn("secret", json.dumps(self.spawned))
        del self.spawned[:]
        notify.check("Notification", "s1", "permission_prompt")  # now a click is awaited: the next tool use matters
        notify.on_hook({**s, "event": "PreToolUse"})
        notify.on_hook({**s, "event": "UserPromptSubmit"})
        self.assertEqual([a[2] for a in self.spawned], ["--event=PreToolUse", "--event=UserPromptSubmit"])

    def test_the_command_line_takes_what_on_hook_passes(self):
        self.phone()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(notify.main(["check", "--event=Notification", "--session=-rf--evil", "--kind=permission"]), 0)
            self.assertEqual(list(self.state()["waiting"]), ["-rf--evil"])
            self.clock[0] += 1
            self.assertEqual(notify.main(["check", "--wait", "--event=PreToolUse", "--session=-rf--evil"]), 0)
        self.assertEqual(self.state()["waiting"], {})

    def test_on_hook_and_run_event_never_raise_and_return_at_once_even_when_everything_is_broken(self):
        def broken(*a, **k):
            raise RuntimeError("everything is broken")
        (self.root / "team.json").write_text("{ not json", encoding="utf-8")
        (self.root / "STATUS.md").write_bytes(b"\xff\xfe\x00")
        notify.CONFIG = self.root  # a folder, and inside the project
        roots = [self.root, self.tmp / "gone" / "deeper", self.root / "STATUS.md"]
        for root in roots:
            notify.ROOT = dashboard_hook.ROOT = ckpt.ROOT = root
            for spawn in (broken, self.spawned.append):
                notify._spawn = spawn
                start = time.perf_counter()
                for ev in (None, 5, "Stop", [], {"event": object()}, {"event": "Stop"}, {"event": "Notification", "kind": 7, "message": None},
                           {"event": "StopFailure", "error": {"a": 1}}, {"event": "PreToolUse", "session": b"\xff"},
                           {"hook_event_name": "SessionEnd", "session_id": "x" * 10000}):
                    self.assertIsNone(notify.on_hook(ev))
                for args in (("e", "u", "done"), (None, None, "failed"), (5, object(), "done"), ("e", "u", None), ("e" * 9999, "u", "failed")):
                    self.assertIsNone(notify.run_event(*args))
                self.assertLess(time.perf_counter() - start, 1.0, "15 calls")
            notify._post = notify._launch = broken
            self.assertIsInstance(notify.check("Stop", "s1"), list)
            self.assertIsInstance(notify.check("Notification", "s1", "permission_prompt"), list)
            self.assertIsInstance(notify.send("other", "t", "b"), dict)
            self.assertIsInstance(notify.settings(), dict)
            self.assertIsInstance(notify.masked(), dict)
            self.assertIsNone(notify._wait(5))

    def test_events_of_another_project_are_none_of_our_business(self):
        """Other tests point dashboard_hook or ckpt at a throw-away folder without knowing about notify:
        that must not ring anything in the project notify belongs to."""
        dashboard_hook.ROOT = ckpt.ROOT = self.tmp / "another project"
        notify.on_hook({"event": "Stop", "session": "s"})
        notify.on_hook({"event": "Notification", "kind": "permission_prompt"})
        notify.run_event("e", "u", "done")
        self.assertEqual(self.spawned, [])
        self.assertFalse((self.root / ".dashboard").exists())

    def test_the_hook_script_records_and_then_calls_the_notifier(self):
        dashboard_hook.record({"hook_event_name": "Stop", "session_id": "s1", "last_assistant_message": "秘密结论"}, "claude")
        dashboard_hook.record({"hook_event_name": "StopFailure", "session_id": "s1", "error": "billing_error",
                               "last_assistant_message": "秘密结论"}, "claude")
        dashboard_hook.record({"hook_event_name": "SessionEnd", "session_id": "s1", "reason": "logout"}, "claude")
        dashboard_hook.record({"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Bash",
                               "tool_input": {"command": "rm secret"}}, "claude")
        events = [json.loads(line) for line in dashboard_hook.LOG.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(e["event"], e.get("error"), e.get("reason")) for e in events],
                         [("Stop", None, None), ("StopFailure", "billing_error", None), ("SessionEnd", None, "logout"), ("PreToolUse", None, None)])
        self.assertEqual(self.spawned, [["check", "--wait", "--event=Stop", "--session=s1"],
                                        ["check", "--wait", "--event=StopFailure", "--session=s1", "--error=billing"],
                                        ["check", "--wait", "--event=SessionEnd", "--session=s1"]])
        self.assertNotIn("秘密", json.dumps(self.spawned, ensure_ascii=False) + dashboard_hook.LOG.read_text(encoding="utf-8"))
        saved, notify.on_hook = notify.on_hook, lambda ev: 1 / 0
        self.addCleanup(setattr, notify, "on_hook", saved)
        dashboard_hook.record({"hook_event_name": "Stop", "session_id": "s1"}, "claude")  # a notifier that fails is not the hook's problem
        self.assertEqual(len(dashboard_hook.LOG.read_text(encoding="utf-8").splitlines()), 5)

    def test_the_background_process_is_detached_and_silent(self):
        import subprocess
        calls = []
        spawn = dict((name, value) for _, name, value in self._saved)["_spawn"]  # the real one
        real, subprocess.Popen = subprocess.Popen, lambda cmd, **kw: calls.append((cmd, kw))
        self.addCleanup(setattr, subprocess, "Popen", real)
        spawn(["check", "--wait", "--event=Stop"])
        cmd, kw = calls[0]
        self.assertEqual(cmd, [sys.executable, str(ROOT / "tools" / "notify.py"), "check", "--wait", "--event=Stop"])
        self.assertEqual((kw["stdin"], kw["stdout"], kw["stderr"], kw["cwd"]), (subprocess.DEVNULL,) * 3 + (str(self.root),))
        if os.name == "nt":
            self.assertTrue(kw["creationflags"] & subprocess.CREATE_NO_WINDOW)
            del calls[:]
            def refuse_breakaway(cmd, **kw):  # the job the hook runs in may not allow leaving it
                calls.append(kw)
                if kw["creationflags"] & subprocess.CREATE_BREAKAWAY_FROM_JOB:
                    raise OSError("access denied")
            subprocess.Popen = refuse_breakaway
            spawn(["check"])
            self.assertEqual(len(calls), 2, "tried again without leaving the job")
            self.assertFalse(calls[1]["creationflags"] & subprocess.CREATE_BREAKAWAY_FROM_JOB)
            self.assertTrue(calls[1]["creationflags"] & subprocess.CREATE_NO_WINDOW)
        else:
            self.assertTrue(kw["start_new_session"])


class Waiter(Sandbox):
    def test_it_waits_until_the_phone_message_is_due_and_then_ends(self):
        self.phone()
        notify.check("Notification", "s1", "permission_prompt")
        start = self.clock[0]
        notify._wait()
        self.assertEqual(len(self.posts), 1)
        self.assertLessEqual(90, self.clock[0] - start)
        self.assertLess(self.clock[0] - start, 130)
        self.assertNotIn("waiter", self.state())

    def test_it_ends_at_once_when_nothing_is_waiting_or_another_one_waits_already(self):
        start = self.clock[0]
        notify._wait()
        notify.check("Notification", "s1", "permission_prompt")
        notify._wait()  # no phone channel: the permission will never go to a phone, so there is nothing to wait for
        self.phone()
        with notify._State() as st:
            st["waiter"] = {"pid": -1, "until": self.clock[0] + 50}
        notify._wait()
        self.assertEqual((self.clock[0], self.posts), (start, []))
        self.clock[0] += 51  # the other one is gone (its lease ran out)
        notify._wait()
        self.assertEqual(len(self.posts), 1)

    def test_it_stays_through_the_night_for_held_messages_and_for_the_run_summary(self):
        self.phone()
        self.status("🚦 等待用户")
        self.clock[0] = self.at(23, 30)
        notify.check("Stop")
        notify.run_event("e", "u", "done")
        notify.check("run")
        notify._wait()
        self.assertEqual([p[1]["title"] for p in self.posts], ["研究项目：免打扰期间有 2 条提醒"])
        self.assertLessEqual(self.at(8, day=6), self.clock[0])
        self.assertLess(self.clock[0], self.at(8, 2, day=6))

    def test_a_busy_or_stale_lock(self):
        lock = self.root / ".dashboard" / "notify_state.lock"
        lock.parent.mkdir()
        lock.write_bytes(b"")
        notify.LOCK_WAIT_S = 0.1
        self.status("🚦 等待用户")
        self.assertEqual(notify.check("Stop"), [], "another process is at it: send nothing now, and nothing twice")
        self.assertEqual(self.toasts, [])
        old = time.time() - 120
        os.utime(lock, (old, old))  # left behind by a process that was killed
        self.assertEqual(len(notify.check("Stop")), 1)
        self.assertFalse(lock.exists())


class TeamSettings(Sandbox):
    def test_defaults_and_old_files(self):
        want = {"desktop": True, "phone": True, "sound": True, "quiet": [23, 8], "nickname": "",
                "events": {"gate": True, "permission": True, "run": True, "lead_error": True}, "detail": False}
        self.assertEqual(team_config.defaults()["notify"], want)
        self.assertEqual(team_config.load()["notify"], want)
        old = team_config.defaults()
        del old["notify"]  # a team.json from before notifications existed
        (self.root / "team.json").write_text(json.dumps({"_说明": "x", **old, "language": "en"}, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(team_config.clean(json.loads((self.root / "team.json").read_text(encoding="utf-8")))[1], [])
        self.assertEqual((team_config.load()["notify"], team_config.load()["language"]), (want, "en"))
        self.assertEqual(notify.settings(), {**want, "nickname": "Research project", "language": "en"})
        self.assertIsNot(team_config.defaults()["notify"]["events"], team_config.defaults()["notify"]["events"])

    def test_valid_settings_are_kept(self):
        mine = {"desktop": False, "phone": False, "sound": False, "quiet": [0, 0], "nickname": " 张三的课题 ",
                "events": {"run": False}, "detail": True}
        cfg, problems = team_config.clean({"notify": mine})
        self.assertEqual(problems, [])
        self.assertEqual(cfg["notify"], {**mine, "nickname": "张三的课题",
                                         "events": {"gate": True, "permission": True, "run": False, "lead_error": True}})
        saved, _ = team_config.save({**team_config.defaults(), "notify": cfg["notify"]})
        self.assertEqual(team_config.load()["notify"], cfg["notify"])
        self.assertEqual(notify.settings(), {**cfg["notify"], "language": "zh"})

    def test_bad_settings_are_ignored_with_a_note(self):
        default = team_config.defaults()["notify"]
        for bad in ({"quiet": [25, 8]}, {"quiet": [-1, 8]}, {"quiet": [1]}, {"quiet": [1, 2, 3]}, {"quiet": ["1", 2]}, {"quiet": [True, 2]},
                    {"quiet": [1.5, 2]}, {"quiet": "23-8"}, {"desktop": "yes"}, {"phone": 1}, {"sound": None}, {"detail": "no"},
                    {"nickname": "x" * 41}, {"nickname": "two\nlines"}, {"nickname": 5}, {"events": {"gate": "on"}},
                    {"events": {"everything": True}}, {"events": [1]}, {"topic": TOPIC}, {"ntfy": {"topic": TOPIC}}):
            cfg, problems = team_config.clean({"notify": bad})
            self.assertEqual(cfg["notify"], default, bad)
            self.assertEqual(len(problems), 1, bad)
            with self.assertRaises(ValueError):
                team_config.save({**team_config.defaults(), "notify": bad})
        for bad in ("on", [1], None, 5):
            cfg, problems = team_config.clean({"notify": bad})
            self.assertEqual((cfg["notify"], len(problems)), (default, 1), bad)
        cfg, problems = team_config.clean({"notify": {"sound": False, "color": "red"}, "lead": "codex"})
        self.assertEqual((cfg["notify"]["sound"], cfg["lead"], len(problems)), (False, "codex", 1), "the rest is still read")

    def test_settings_without_a_team_config_that_knows_notify(self):
        saved, team_config.load = team_config.load, lambda: {"language": "en", "lead": "claude"}
        self.addCleanup(setattr, team_config, "load", saved)
        self.assertEqual(notify.settings()["quiet"], [23, 8])
        team_config.load = lambda: {"language": "zh", "notify": {"quiet": [99, 1], "desktop": "x", "events": {"gate": 0, "run": False}}}
        s = notify.settings()
        self.assertEqual((s["quiet"], s["desktop"], s["events"]["gate"], s["events"]["run"]), ([23, 8], True, True, False))


class CommandLine(Sandbox):
    def run_cli(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = notify.main(list(argv))
        return code, out.getvalue()

    def test_status_shows_switches_and_masked_channels(self):
        Channels.all_on(self)
        for language, word in (("", "已填写 (…6789)"), ("en", "filled in (…6789)")):
            self.switches(language, quiet=[22, 7])
            code, out = self.run_cli("status")
            self.assertEqual(code, 0)
            self.assertIn(word, out)
            self.assertIn("22:00-07:00", out)
            for secret in SECRETS:
                self.assertNotIn(secret, out)
        code, out = self.run_cli("status", "--json")
        self.assertEqual(json.loads(out)["channels"]["ntfy"]["hint"], "…6789")
        self.assertFalse(any(secret in out for secret in SECRETS))

    def test_test_send_check_and_topic(self):
        self.phone()
        self.assertEqual(self.run_cli("test"), (0, "电脑通知：已发送\nntfy：已发送\n"))
        self.reply = urllib.error.URLError(f"no route to {TOPIC}")
        code, out = self.run_cli("test")
        self.assertEqual((code, out), (1, "电脑通知：已发送\nntfy：连不上（网络不通或超时）\n"))
        self.reply = b"{}"
        self.switches("en", phone=False)
        self.assertIn("switched off for this project", self.run_cli("test")[1])
        self.switches("en")
        self.assertEqual(self.run_cli("check"), (0, "Nothing to send right now.\n"))
        self.assertEqual(self.run_cli("send", "Hello", "World"), (0, "1 notice(s) went out.\ncomputer: sent\nntfy: sent\n"))
        self.assertEqual(self.posts[-1][1]["title"], "Hello")
        self.clock[0] = self.at(2)
        code, out = self.run_cli("send", "Hello", "World", "--no-desktop")
        self.assertEqual((code, out), (0, "Nothing went out this time.\nIt is quiet hours: the phone message will arrive afterwards.\n"))
        code, out = self.run_cli("topic")
        self.assertRegex(out.splitlines()[-1], r"^ear-[A-Za-z0-9_-]{32}$")
        with self.assertRaises(SystemExit) as usage:
            self.run_cli("explode")
        self.assertEqual(usage.exception.code, 2)

    def test_a_run_event_check_lets_the_burst_settle_first(self):
        start = self.clock[0]
        self.assertEqual(self.run_cli("check", "--event=run")[0], 0)
        self.assertEqual(self.clock[0] - start, notify.RUN_SETTLE_S)

    def test_check_with_wait_still_prints_valid_json_first(self):
        self.status("🚦 等待用户")
        code, out = self.run_cli("check", "--wait", "--json", "--event=Stop")
        self.assertEqual(code, 0)
        self.assertEqual([n["kind"] for n in json.loads(out)], ["gate"])


class Hardening(Sandbox):
    """Damaged files, a clock that jumps, threads at once, hostile text: the notifier keeps working."""

    def write_state(self, text: str) -> None:
        folder = self.root / ".dashboard"
        folder.mkdir(exist_ok=True)
        (folder / "notify_state.json").write_text(text, encoding="utf-8")

    def test_a_damaged_state_file_does_not_silence_the_notifier_for_good(self):
        self.status("🚦 等待用户")
        for bad in ("[" * 100000, '{"held": [1]}', '{"runs": [1]}', '{"waiting": {"a": 1}}', '{"gates": {"1": 5}}',
                    '{"gates": {"1": {"n": "x", "on": false}}}', '{"run_sent": "x", "runs": [{"exp": "a", "unit": "b", "status": "done", "ts": 1}]}',
                    '{"phone_n": "x"}', '{"held": [{"ts": 1e300, "body": "b", "key": "k", "kind": "gate", "title": "t"}]}',
                    '{"waiter": "x", "cool": {"a": "x"}, "cut": [1], "day": 5}', '{"waiting": {"s": {"since": "x"}}}',
                    '{"runs": [{"exp": "a", "unit": "b", "status": "done", "ts": NaN}], "run_sent": Infinity}'):
            self.write_state(bad)
            self.assertEqual([n["kind"] for n in notify.check("Stop")][:1], ["gate"], bad[:60])  # an old unit may come too
            self.assertFalse((self.root / ".dashboard" / "notify_state.lock").exists(), bad[:60])
            self.assertIsInstance(self.state(), dict)
        self.write_state('{"runs": [{"exp": "a", "unit": "b", "status": "done", "ts": NaN}], "run_sent": Infinity}')
        notify.check()
        self.clock[0] += notify.RUN_MERGE_S + 1
        self.assertEqual([n["kind"] for n in notify.check()], ["run"], "a unit with a nonsense time still gets reported")

    def test_a_clock_that_was_set_back_does_not_hold_messages_back(self):
        self.phone()
        now = self.clock[0]
        self.write_state(json.dumps({"cool": {"permission:s1": now + 86000}, "run_sent": now + 3e7,
                                     "waiting": {"s0": {"since": now + 5000, "what": "permission", "phone": False}},
                                     "runs": [{"exp": "a", "unit": "b", "status": "done", "ts": now + 9000}],
                                     "waiter": {"pid": -1, "until": now + 3e7}}))
        self.assertEqual([n["kind"] for n in notify.check("Notification", "s1", "permission_prompt")], ["permission"])
        self.assertNotIn("waiter", self.state(), "a waiter that claims to wait for a year is not believed")
        self.clock[0] += notify.PERM_DELAY_S + 1
        sent = notify.check()
        self.assertEqual(sorted((n["kind"], n["phone"]) for n in sent),
                         [("permission", "send"), ("permission", "send"), ("run", "send")])

    def test_a_wait_that_was_never_answered_is_forgotten_after_a_while(self):
        notify.check("Notification", "old-session", "permission_prompt")
        notify.check("Notification", "", "permission_prompt")  # an event without a session
        self.assertEqual(sorted(self.state()["waiting"]), ["-", "old-session"])
        notify.check("PreToolUse", "new-session")
        self.assertEqual(sorted(self.state()["waiting"]), ["old-session"], "any activity answers a wait nobody can place")
        self.clock[0] += notify.WAIT_FORGET_S + 1
        notify.check("PreToolUse", "new-session")
        self.assertEqual(self.state()["waiting"], {})
        self.assertFalse((self.root / ".dashboard" / "notify_pending").exists(), "or every tool use would start a process")

    def test_slow_looks_happen_outside_the_lock(self):
        lock = self.root / ".dashboard" / "notify_state.lock"
        seen = []
        for name in ("_gates", "_interrupted"):
            self.addCleanup(setattr, notify, name, getattr(notify, name))
        notify._gates = lambda: (seen.append(lock.exists()), {})[1]
        notify._interrupted = lambda: (seen.append(lock.exists()), {})[1]
        notify.check("Stop")
        self.assertEqual(seen, [False, False], "other hooks would find the state busy and lose their event")

    def test_unit_names_made_of_dots_are_not_paths(self):
        folder = self.root / ".dashboard"
        folder.mkdir()
        (folder / "notify_queue.jsonl").write_text(
            "".join(json.dumps({"exp": e, "unit": u, "status": "done", "ts": self.clock[0]}) + "\n"
                    for e, u in ((".", "x"), ("..", ".."), ("e", "..."))), encoding="utf-8")
        notify.check()
        self.clock[0] += 100
        self.assertEqual(notify.check(), [])

    def test_units_that_finish_at_the_same_moment_are_all_counted(self):
        import threading
        notify.save_channels({"ntfy": {"enabled": True, "topic": TOPIC}})

        def finish(k: int) -> None:  # parallel seeds end together; appending to one file loses lines on Windows
            for i in range(60):
                notify.run_event("sweep", f"seed={k}_{i}", "done")
        threads = [threading.Thread(target=finish, args=(k,)) for k in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertLess(len(self.spawned), 8, "a burst starts one background check (or a few), not one per unit")
        notify.check("run")
        self.clock[0] += notify.RUN_MERGE_S + 1
        sent = notify.check()
        self.assertEqual([n["body"] for n in sent], ["实验单元：480 个完成。"])
        self.assertEqual(sorted(p.name for p in (self.root / ".dashboard").iterdir() if "queue" in p.name or "event" in p.name), [])

    def test_every_unreadable_version_of_the_settings_file_is_kept(self):
        notify.CONFIG.parent.mkdir(parents=True)
        for text in ("first broken", "second broken", "third broken"):
            notify.CONFIG.write_text(text, encoding="utf-8")
            self.phone()
        kept = sorted(p.read_text(encoding="utf-8") for p in notify.CONFIG.parent.iterdir() if p.name != "notify.json")
        self.assertEqual(kept, ["first broken", "second broken", "third broken"])
        self.assertEqual(notify.CONFIG.with_name("notify.json.bak").read_text(encoding="utf-8"), "first broken")
        self.assertEqual(notify._ready(), ["ntfy"])

    def test_a_place_that_cannot_be_written_gives_a_plain_sentence(self):
        blocker = self.tmp / "home-is-a-file"
        blocker.write_text("x", encoding="utf-8")
        notify.CONFIG = blocker / "notify.json"
        for language in ("", "en"):
            self.switches(language)
            with self.assertRaises(ValueError) as caught:
                notify.save_channels({"ntfy": {"enabled": True, "topic": TOPIC}})
            self.assertEqual(str(caught.exception), notify.TEXT[language or "zh"]["nosave"])
            self.assertNotIn(TOPIC, str(caught.exception))

    def test_saving_from_several_threads_at_once(self):
        import threading
        errors: list[str] = []
        work = [{"ntfy": {"enabled": True, "topic": TOPIC}}, {"bark": {"enabled": True, "key": KEY}},
                {"wxpusher": {"enabled": True, "spt": SPT}}, {"feishu": {"enabled": True, "url": FEISHU}},
                {"webhook": {"enabled": True, "url": HOOK}}] * 3

        def save(data: dict) -> None:
            try:
                notify.save_channels(data)
            except Exception as e:  # the dashboard answers requests in threads
                errors.append(type(e).__name__)
        threads = [threading.Thread(target=save, args=(data,)) for data in work]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(sorted(notify._ready()), ["bark", "feishu", "ntfy", "webhook", "wxpusher"], "no change got lost")
        self.assertEqual([p.name for p in notify.CONFIG.parent.iterdir()], ["notify.json"], "no temp file left")

    def test_long_messages_fit_what_each_service_accepts(self):
        notify.save_channels({"ntfy": {"enabled": True, "topic": TOPIC}, "webhook": {"enabled": True, "url": HOOK, "preset": "msgtype-text"}})
        notify.send("other", "标题", "很长的消息" * 300, desktop=False)
        sent = {url: obj for url, obj in self.posts}
        self.assertLessEqual(len(sent[HOOK]["text"]["content"].encode("utf-8")), 2048, "WeCom and DingTalk refuse more")
        self.assertTrue(sent[HOOK]["text"]["content"].endswith("…"))
        self.assertLessEqual(len(sent["https://ntfy.sh/"]["message"].encode("utf-8")), 4096)
        notify.save_channels({"webhook": {"preset": "content"}})
        before = len(self.posts)
        notify.send("other", "t", "x" * 3000, desktop=False)
        # the channels are sent side by side, so the webhook's post is found by its address, not by its place
        hook = [obj for url, obj in self.posts[before:] if url == HOOK]
        self.assertEqual(len(hook), 1)
        self.assertLessEqual(len(hook[0]["content"]), 2000, "Discord refuses more")

    def test_curly_quotes_cannot_end_the_powershell_string(self):
        self.command = dict((name, value) for _, name, value in self._saved)["_desktop_command"]  # the real one
        # PowerShell takes ‘ ’ ‚ ‛ as single quotes too: "Bob’s" in a nickname would end the string and run the rest
        argv = self.command("Bob’s ‘x’", "a‚b‛c'); Remove-Item x; ('", True, "win32")
        script = base64.b64decode(argv[6]).decode("utf-16-le")
        start = script.index("$x.LoadXml('") + len("$x.LoadXml('")
        inner = script[start:script.index("');", start)]
        self.assertTrue(inner.endswith("</toast>"), "the string ends where it should")
        for quote in "'\u2018\u2019\u201a\u201b":
            self.assertNotIn(quote, inner)
        self.assertIn("Bob&#8217;s", inner)


if __name__ == "__main__":
    unittest.main()
