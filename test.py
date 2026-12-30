#!/usr/bin/env python3
"""Tests install.sh: python3 test.py [-v] [name]

Everything runs on a copy of this repo with a temporary home folder and a fake
git, so your real home is never touched and no network is used.
"""
import fcntl
import os
import pty
import re
import select
import shutil
import signal
import struct
import subprocess
import tempfile
import termios
import time
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
BASH = "/bin/bash"  # 3.2 on macOS, the oldest version we support
MAC = os.uname().sysname == "Darwin"
GHOSTTY = (
    "Library/Application Support/com.mitchellh.ghostty/config.ghostty"
    if MAC
    else ".config/ghostty/config.ghostty"
)
LINKS = {
    ".zshrc": "zsh/.zshrc",
    ".tmux.conf": "tmux/.tmux.conf",
    ".wezterm.lua": "wezterm/.wezterm.lua",
    ".config/nvim": "nvim",
    GHOSTTY: "ghostty/config.ghostty",
}
ALL = set(LINKS)
UP, DOWN, ENTER, ESC = "\x1b[A", "\x1b[B", "\r", "\x1b"
NAMES = ["zsh", "tmux", "wezterm", "nvim", "ghostty"]

FAKE_GIT = """#!/bin/sh
# git clone --quiet URL DIR
echo "$@" >> "$HOME/git.log"
mkdir -p "$4/custom/plugins"
[ "$FAKE_GIT" = slow ] && { touch "$HOME/git.started"; sleep 20; }
[ "$FAKE_GIT" = fail ] && { echo "fatal: no network" >&2; exit 128; }
touch "$4/oh-my-zsh.sh" "$4/zsh-autosuggestions.zsh"
"""


def strip(text):
    return re.sub(r"\x1b(\[[0-9;?]*[A-Za-z]|[78])", "", text).replace("\r", "")


class Terminal:
    """Runs install.sh in a pseudo-terminal and reads the frames it draws."""

    def __init__(self, test, args=(), rows=30, cols=80, early="", env=None, wait=True):
        self.master, self.slave = pty.openpty()
        self.resize(rows, cols)
        # Read through the master: macOS closes the slave when the program exits.
        self.before = termios.tcgetattr(self.master)
        self.raw = b""
        if early:
            os.write(self.master, early.encode())

        def setup():
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        self.proc = subprocess.Popen(
            [BASH, test.script, *args],
            stdin=self.slave, stdout=self.slave, stderr=self.slave,
            env=test.env(**(env or {})), cwd="/", preexec_fn=setup,
        )
        test.addCleanup(self.close)
        if wait:
            self.wait(lambda: self.frames() >= 1)

    def resize(self, rows, cols):
        fcntl.ioctl(self.slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def close(self):
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()
        for fd in (self.master, self.slave):
            os.close(fd)

    def pump(self, seconds=0.02):
        while select.select([self.master], [], [], seconds)[0]:
            try:
                data = os.read(self.master, 65536)
            except OSError:  # how Linux reports that the program has exited
                data = b""
            if not data:
                time.sleep(0.01)
                return
            self.raw += data

    def wait(self, ready, timeout=8):
        end = time.time() + timeout
        while not ready():
            exited = self.proc.poll() is not None
            if time.time() > end or (exited and not ready()):
                raise AssertionError("gave up waiting; output:\n" + strip(self.text()))
            self.pump()

    def text(self):
        return self.raw.decode("utf-8", "replace")

    def frames(self):
        return self.raw.count(b"\x1b[J")

    def press(self, *keys):
        """Sends keys together and waits until each one has been handled."""
        target = self.frames() + len(keys)
        os.write(self.master, "".join(keys).encode())
        self.wait(lambda: self.frames() >= target)
        return self

    def finish(self, *keys):
        """Sends keys that end the program. Returns (exit code, final output)."""
        os.write(self.master, "".join(keys).encode())
        self.wait(lambda: self.proc.poll() is not None, 15)
        self.pump(0.1)
        return self.proc.returncode, strip(self.text().split("\x1b[?1049l")[-1])

    def screen(self):
        return strip(self.text().split("\x1b[H")[-1])

    def cursor(self):
        return re.search(r"^  > .{3} (\w+)", self.screen(), re.M).group(1)

    def picked(self):
        return re.findall(r"\[x\] (\w+)", self.screen())

    def restored(self):
        text = self.text()
        return (
            termios.tcgetattr(self.master) == self.before
            and text.rfind("\x1b[?1049l") > text.rfind("\x1b[?1049h")
            and text.rfind("\x1b[?25h") > text.rfind("\x1b[?25l")
            and text.rfind("\x1b[?7h") > text.rfind("\x1b[?7l")
        )


class Base(unittest.TestCase):
    home_name = "home"

    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="dotverse-test-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.repo = self.root + "/repo"
        shutil.copytree(HERE, self.repo, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        self.script = self.repo + "/install.sh"
        self.home = f"{self.root}/{self.home_name}"
        os.makedirs(self.home)
        self.write(self.root + "/bin/git", FAKE_GIT)
        os.chmod(self.root + "/bin/git", 0o755)
        self.omz = self.home + "/.oh-my-zsh"
        self.write(self.omz + "/oh-my-zsh.sh")
        self.write(self.omz + "/custom/plugins/zsh-autosuggestions/zsh-autosuggestions.zsh")

    def env(self, **extra):
        env = {
            "HOME": self.home,
            "PATH": self.root + "/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            "TERM": "xterm-256color",
            "LANG": "en_US.UTF-8",
        }
        env.update(extra)
        return {k: v for k, v in env.items() if v is not None}

    def run_script(self, *args, cmd=None, cwd="/", stdin=subprocess.DEVNULL, **env):
        done = subprocess.run(
            [*(cmd or [BASH, self.script]), *args], env=self.env(**env), cwd=cwd,
            stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30,
        )
        self.out = done.stdout.decode()
        return done.returncode

    def write(self, path, text=""):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def read(self, path):
        with open(path) as f:
            return f.read()

    def at(self, target):
        return f"{self.home}/{target}"

    def link(self, dest, target):
        os.makedirs(os.path.dirname(self.at(target)), exist_ok=True)
        os.symlink(dest, self.at(target))

    def linked(self):
        """Targets that are links to exactly the right file."""
        return {
            t for t, s in LINKS.items()
            if os.path.islink(self.at(t)) and os.readlink(self.at(t)) == f"{self.repo}/{s}"
        }

    def ok(self, code, want=0):
        self.assertEqual(code, want, self.out)


class LinkTest(Base):
    def test_link_and_unlink_twice(self):
        for _ in range(2):
            self.ok(self.run_script("--yes"))
            self.assertEqual(self.linked(), ALL, self.out)
            self.assertTrue(all(os.path.exists(self.at(t)) for t in ALL))
            self.assertIn("5 linked", self.out)
            self.ok(self.run_script("--yes"))
            self.assertEqual(self.linked(), ALL)
            self.assertIn("Everything is already linked", self.out)
            self.ok(self.run_script("--unlink", "--yes"))
            self.assertFalse([t for t in ALL if os.path.lexists(self.at(t))])
            self.assertIn("5 unlinked", self.out)
            self.assertIn("oh-my-zsh is still in ~/.oh-my-zsh", self.out)
            self.ok(self.run_script("--uninstall", "-y"))
            self.assertIn("Nothing to unlink", self.out)
        self.assertTrue(all(os.path.exists(f"{self.repo}/{s}") for s in LINKS.values()))

    def test_real_files_and_folders_are_kept(self):
        self.write(self.at(".zshrc"), "mine")
        self.write(self.at(".config/nvim/init.lua"), "mine")
        os.makedirs(self.at(".tmux.conf"))  # an empty folder counts too
        self.ok(self.run_script("--yes"), 1)
        self.assertEqual(self.linked(), {".wezterm.lua", GHOSTTY})
        self.assertIn("a real file is already there:\n", self.out)
        self.assertIn("a real folder is already there:\n", self.out)
        self.assertIn("2 linked, 3 need your attention", self.out)
        self.assertNotIn("Zsh plugins", self.out)
        self.ok(self.run_script("--unlink", "--yes"))
        self.assertEqual(self.read(self.at(".zshrc")), "mine")
        self.assertEqual(self.read(self.at(".config/nvim/init.lua")), "mine")
        self.assertTrue(os.path.isdir(self.at(".tmux.conf")))
        self.assertFalse(self.linked())

    def test_other_links(self):
        os.makedirs(self.at("other"))
        self.link(self.at("other"), ".config/nvim")
        self.link("/gone", ".zshrc")
        self.link(".tmux.conf", ".tmux.conf")  # a loop
        self.ok(self.run_script("--unlink", "--yes"))
        self.assertIn("not ours: link to ~/other", self.out)
        self.assertIn("not ours: broken link to /gone", self.out)
        self.assertEqual(os.readlink(self.at(".config/nvim")), self.at("other"))
        self.assertEqual(os.readlink(self.at(".zshrc")), "/gone")
        self.assertEqual(os.readlink(self.at(".tmux.conf")), ".tmux.conf")
        self.ok(self.run_script("--yes"))
        self.assertEqual(self.linked(), ALL)
        self.assertEqual(os.listdir(self.at("other")), [], "linked inside the old folder")
        self.assertIn("(was: ~/other)", self.out)

    def test_our_link_through_other_paths(self):
        self.link("../repo/zsh/.zshrc", ".zshrc")
        self.link(self.repo, "alias")
        self.link(self.at("alias/nvim"), ".config/nvim")
        self.ok(self.run_script("--unlink", "--yes"))
        self.assertIn("2 unlinked", self.out)
        self.assertFalse(os.path.lexists(self.at(".zshrc")))
        self.assertFalse(os.path.lexists(self.at(".config/nvim")))

    def test_parent_folder_links_into_repo(self):
        os.makedirs(self.repo + "/cfg")
        os.rename(self.repo + "/nvim", self.repo + "/cfg/nvim")
        os.symlink("cfg/nvim", self.repo + "/nvim")
        self.link(self.repo + "/cfg", ".config")
        self.ok(self.run_script("--yes"))
        self.ok(self.run_script("--unlink", "--yes"))
        self.assertTrue(os.path.isfile(self.repo + "/cfg/nvim/init.lua"))

    def test_bad_parent_folder_does_not_stop_the_rest(self):
        for broken in (False, True):
            with self.subTest(broken=broken):
                if broken:
                    os.remove(self.at(".config"))
                    self.link("/gone/x", ".config")
                else:
                    self.write(self.at(".config"), "a file")
                self.ok(self.run_script("--yes"), 1)
                self.assertIn("could not create", self.out)
                self.assertEqual(self.linked() | {".config/nvim", GHOSTTY}, ALL)

    @unittest.skipIf(os.geteuid() == 0, "root can write anywhere")
    def test_unwritable_folder(self):
        self.link("/gone", ".config/nvim")
        os.chmod(self.at(".config"), 0o555)
        self.addCleanup(os.chmod, self.at(".config"), 0o755)
        self.ok(self.run_script("--yes"), 1)
        self.assertIn("could not replace ~/.config/nvim", self.out)
        self.assertEqual(os.readlink(self.at(".config/nvim")), "/gone")
        self.assertIn(".tmux.conf", self.linked())
        os.chmod(self.at(".config"), 0o755)
        self.run_script("--yes")
        os.chmod(self.at(".config"), 0o555)
        self.ok(self.run_script("--unlink", "--yes"), 1)
        self.assertIn("could not remove ~/.config/nvim", self.out)
        self.assertLessEqual(self.linked(), {".config/nvim", GHOSTTY})

    def test_old_link_comes_back_when_linking_fails(self):
        self.link("/gone", ".zshrc")
        real = shutil.which("ln", path="/bin:/usr/bin")
        self.write(self.root + "/bin/ln", f'#!/bin/sh\ncase "$2" in */repo/*) exit 1;; esac\nexec {real} "$@"\n')
        os.chmod(self.root + "/bin/ln", 0o755)
        self.ok(self.run_script("--yes"), 1)
        self.assertEqual(os.readlink(self.at(".zshrc")), "/gone")
        self.assertIn("0 linked, 5 need your attention", self.out)

    def test_file_missing_from_repo(self):
        self.ok(self.run_script("--yes"))
        os.remove(self.repo + "/tmux/.tmux.conf")
        os.remove(self.at(".zshrc"))
        self.ok(self.run_script("--yes"), 1)
        self.assertIn("missing from repo", self.out)
        self.assertIn(".zshrc", self.linked())
        self.ok(self.run_script("--unlink", "--yes"))
        self.assertFalse(os.path.lexists(self.at(".tmux.conf")))

    def test_moved_repo(self):
        self.ok(self.run_script("--yes"))
        os.rename(self.repo, self.root + "/moved")
        self.repo = self.root + "/moved"
        self.script = self.repo + "/install.sh"
        self.ok(self.run_script("--unlink", "--yes"))
        self.assertIn("not ours: broken link", self.out)
        self.ok(self.run_script("--yes"))
        self.assertEqual(self.linked(), ALL)

    def test_deprecated_link(self):
        old = ".config/ghostty/config"
        self.link("/tmp/not-ours", old)
        self.ok(self.run_script("--yes"))
        self.assertTrue(os.path.islink(self.at(old)))
        for mode in ([], ["--unlink"]):
            os.path.lexists(self.at(old)) and os.remove(self.at(old))
            self.link(self.repo + "/ghostty/config", old)
            self.ok(self.run_script("--yes", *mode))
            self.assertFalse(os.path.lexists(self.at(old)))


class OddHomeTest(LinkTest):
    """The same link tests with spaces and Thai letters in the path."""

    home_name = "my home บ้าน"


class CommandTest(Base):
    def test_arguments(self):
        for args, code, text in (
            (["--help"], 0, "Usage"), (["-h"], 0, "Usage"),
            (["--unlnk"], 2, "unknown option: --unlnk"), (["zsh"], 2, "unknown option: zsh"),
            ([], 2, "add --yes"), (["--unlink"], 2, "add --yes"),
        ):
            with self.subTest(args=args):
                self.ok(self.run_script(*args), code)
                self.assertIn(text, self.out)
                self.assertFalse(self.linked())

    def test_bad_environment(self):
        for env, text in (
            ({"HOME": ""}, "HOME is not set"), ({"HOME": None}, "HOME is not set"),
            ({"HOME": "/gone"}, "HOME is not set"), ({"DOTVERSE": "/gone"}, "not found: /gone"),
            ({"DOTVERSE": self.home}, "no configs found"),
        ):
            with self.subTest(env=env):
                self.ok(self.run_script("--yes", **env), 1)
                self.assertIn(text, self.out)
                self.assertFalse(self.linked())

    def test_config_folder(self):
        self.ok(self.run_script("--yes", XDG_CONFIG_HOME="relative", cwd=self.root))
        self.assertFalse(os.path.exists(self.root + "/relative"))
        self.assertEqual(self.linked(), ALL)
        self.ok(self.run_script("--yes", XDG_CONFIG_HOME=self.root + "/xdg"))
        self.assertTrue(os.path.islink(self.root + "/xdg/nvim"))

    def test_ways_to_start(self):
        self.link(self.script, "bin/dotverse")
        self.link("../bin/dotverse", "bin2/again")
        dash = shutil.which("dash")
        ways = {
            "relative with CDPATH": dict(cmd=[BASH, "repo/install.sh"], cwd=self.root, CDPATH=self.root),
            "through links": dict(cmd=[BASH, self.at("bin2/again")]),
            "directly": dict(cmd=[self.script]),
            "sh": dict(cmd=["sh", self.script]),
            "DOTVERSE": dict(cmd=[BASH, self.script], DOTVERSE=self.repo + "/"),
        }
        if dash:
            ways["dash"] = dict(cmd=[dash, self.script])
        for name, way in ways.items():
            with self.subTest(way=name):
                self.ok(self.run_script("--yes", **way))
                self.assertEqual(self.linked(), ALL, self.out)
                self.ok(self.run_script("--unlink", "--yes", **way))
                self.assertFalse(self.linked())

    def test_piped_into_bash(self):
        os.rename(self.repo, self.at(".dotverse"))
        self.repo = self.at(".dotverse")
        shutil.rmtree(self.omz)
        with open(self.repo + "/install.sh") as script:
            self.ok(self.run_script("-s", "--", "--yes", cmd=[BASH], stdin=script))
        self.assertEqual(self.linked(), ALL)
        self.assertTrue(os.path.exists(self.omz + "/oh-my-zsh.sh"))


class ZshTest(Base):
    def leftovers(self):
        found = [d for d in os.listdir(self.home) if "partial" in d]
        plugins = self.omz + "/custom/plugins"
        return found + ([d for d in os.listdir(plugins) if "partial" in d] if os.path.isdir(plugins) else [])

    def test_downloads_both(self):
        for empty in (False, True):
            with self.subTest(empty_folder=empty):
                shutil.rmtree(self.omz)
                if empty:
                    os.makedirs(self.omz)
                self.ok(self.run_script("--yes"))
                self.assertTrue(os.path.exists(self.omz + "/oh-my-zsh.sh"))
                self.assertTrue(os.path.exists(
                    self.omz + "/custom/plugins/zsh-autosuggestions/zsh-autosuggestions.zsh"))
                self.assertFalse(self.leftovers())

    def test_incomplete_copy_is_kept(self):
        os.remove(self.omz + "/oh-my-zsh.sh")
        self.ok(self.run_script("--yes"), 1)
        self.assertIn("incomplete", self.out)
        self.assertTrue(os.path.isdir(self.omz + "/custom"))
        shutil.rmtree(self.omz)
        self.link("/gone", ".oh-my-zsh")
        self.ok(self.run_script("--yes"), 1)
        self.assertEqual(os.readlink(self.omz), "/gone")

    def test_failed_download(self):
        shutil.rmtree(self.omz)
        self.ok(self.run_script("--yes", FAKE_GIT="fail"), 1)
        self.assertIn("download failed", self.out)
        self.assertEqual(self.linked(), ALL)
        self.assertFalse(self.leftovers())
        self.assertFalse(os.path.exists(self.omz))
        self.ok(self.run_script("--yes"))

    def test_without_git(self):
        shutil.rmtree(self.omz)
        tools = self.root + "/tools"
        os.makedirs(tools)
        for tool in "bash dirname readlink uname mkdir rm ln sed tr ls mv rmdir cat".split():
            os.symlink(shutil.which(tool, path="/bin:/usr/bin"), f"{tools}/{tool}")
        self.ok(self.run_script("--yes", PATH=tools), 1)
        self.assertIn("git is not installed", self.out)
        self.assertEqual(self.linked(), ALL)

    def test_ctrl_c_during_download(self):
        shutil.rmtree(self.omz)
        term = Terminal(self, ["--yes"], env={"FAKE_GIT": "slow"}, wait=False)
        term.wait(lambda: os.path.exists(self.at("git.started")))
        code, _ = term.finish("\x03")
        self.assertEqual(code, 130)
        self.assertFalse(self.leftovers())
        self.ok(self.run_script("--yes"))
        self.assertTrue(os.path.exists(self.omz + "/oh-my-zsh.sh"))


class PickerTest(Base):
    def expect(self, term, steps):
        for keys, cursor, picked in steps:
            term.press(*([keys] if isinstance(keys, str) else keys))
            self.assertEqual((term.cursor(), term.picked()), (cursor, picked), repr(keys))
        self.assertNotIn("invalid", term.text())
        self.assertNotIn("line ", term.text())

    def test_move(self):
        for up, down in ((UP, DOWN), ("\x1bOA", "\x1bOB"), ("k", "j"), ("K", "J"), ("า", "่")):
            with self.subTest(down=down):
                self.expect(Terminal(self), [
                    (up, "zsh", NAMES), (down, "tmux", NAMES), (down, "wezterm", NAMES),
                    ([down] * 5, "ghostty", NAMES), (up, "nvim", NAMES),
                    ([up, up, down, up, up, up], "zsh", NAMES),
                ])

    def test_select(self):
        for a in "aAฟ":
            with self.subTest(a=a):
                self.expect(Terminal(self), [
                    (" ", "zsh", NAMES[1:]), (" ", "zsh", NAMES), (a, "zsh", []),
                    (a, "zsh", NAMES), (" ", "zsh", NAMES[1:]), (a, "zsh", NAMES),
                ])

    def test_mode(self):
        self.link(self.repo + "/tmux/.tmux.conf", ".tmux.conf")
        for m in "mMท":
            with self.subTest(m=m):
                term = Terminal(self)
                self.expect(term, [
                    (m, "zsh", ["tmux"]), (" ", "zsh", ["tmux"]), ("a", "zsh", []),
                    ("a", "zsh", ["tmux"]), (m, "zsh", ["zsh", "wezterm", "nvim", "ghostty"]),
                ])

    def test_other_keys_do_nothing(self):
        term = Terminal(self)
        for key in ("\x1b[C", "\x1b[D", "\x1b[3~", "\x1b[5~", "\x1b[15~", "\x1bOP", "x", "1", "\t",
                    "\x7f", "\x04", "\x00", "ก", "é"):
            self.expect(term, [(key, "zsh", NAMES)])
        os.write(term.master, b"\x1a")  # ctrl-z
        term.press("j")
        self.assertEqual(term.cursor(), "tmux")

    def test_cancel(self):
        self.link(self.repo + "/ghostty/config", ".config/ghostty/config")
        for key, want in (("q", 0), ("Q", 0), ("ๆ", 0), (ESC, 0), ("\x03", 130), ("\x1c", 131)):
            with self.subTest(key=key):
                term = Terminal(self)
                code, out = term.finish(key)
                self.assertEqual(code, want)
                if want == 0:
                    self.assertIn("Cancelled, nothing changed", out)
                self.assertTrue(term.restored())
                self.assertFalse(self.linked())
                self.assertTrue(os.path.islink(self.at(".config/ghostty/config")))

    def test_killed(self):
        for sig, want in ((signal.SIGTERM, 143), (signal.SIGHUP, 129)):
            with self.subTest(sig=sig):
                term = Terminal(self)
                term.proc.send_signal(sig)
                self.assertEqual(term.finish()[0], want)
                self.assertTrue(term.restored())

    def test_enter_applies_only_the_selection(self):
        self.write(self.at(".tmux.conf"), "mine")
        term = Terminal(self).press(" ")
        self.assertIn("Enter  link 3 configs", term.screen())
        code, out = term.finish(ENTER)
        self.assertEqual((code, self.linked()), (1, {".wezterm.lua", ".config/nvim", GHOSTTY}))
        self.assertIn("3 linked, 1 skipped, 1 needs your attention", out)
        self.assertNotIn("Zsh plugins", out)
        self.assertTrue(term.restored())

        term = Terminal(self).press("m", "j", "j", " ")
        self.assertIn("Enter  remove 2 links", term.screen())
        code, out = term.finish(ENTER)
        self.assertEqual((code, self.linked()), (0, {".wezterm.lua"}), out)
        self.assertEqual(self.read(self.at(".tmux.conf")), "mine")

        term = Terminal(self, ["--unlink"])
        self.assertIn("Enter  remove 1 link\n", term.screen())
        self.assertEqual(term.finish(ENTER)[0], 0)
        self.assertFalse(self.linked())

    def test_enter_with_nothing_to_do(self):
        term = Terminal(self).press("a")
        self.assertIn("nothing selected", term.screen())
        code, out = term.finish(ENTER)
        self.assertEqual(code, 0)
        self.assertIn("Nothing selected, nothing changed", out)
        self.assertFalse(self.linked())
        self.run_script("--yes")
        term = Terminal(self)
        self.assertIn("nothing to do", term.screen())
        code, out = term.finish(ENTER)
        self.assertEqual(code, 0)
        self.assertIn("Everything is already linked", out)

    def test_early_enter_is_ignored(self):
        term = Terminal(self, early="\n\n")
        time.sleep(0.3)
        term.pump()
        self.assertIsNone(term.proc.poll())
        self.assertFalse(self.linked())
        self.assertEqual(term.press("j").cursor(), "tmux")

    def test_change_while_open(self):
        term = Terminal(self)
        self.write(self.at(".zshrc"), "new")
        code, _ = term.finish(ENTER)
        self.assertEqual((code, self.linked()), (1, ALL - {".zshrc"}))
        self.assertEqual(self.read(self.at(".zshrc")), "new")

    def test_output_to_pipe(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        self.ok(self.run_script(stdin=slave), 2)
        self.assertNotIn("\x1b", self.out)

    def test_screens(self):
        self.link(self.at("old/wezterm.lua"), ".wezterm.lua")
        self.link(self.repo + "/nvim", ".config/nvim")
        self.write(self.at(GHOSTTY))
        repo = self.repo
        for env in ({}, {"NO_COLOR": "1"}):
            with self.subTest(env=env):
                term = Terminal(self, env=env, cols=200).press("j", " ", "k")
                self.assertEqual("\x1b[32m" in term.text(), not env)
                self.assertEqual(term.screen().split("\n"), [
                    "",
                    "  dotverse    [ INSTALL ]  unlink",
                    "",
                    "  Choose what to link into your home folder.",
                    "",
                    "  > [x] zsh        will link",
                    "    [ ] tmux       skip",
                    "    [x] wezterm    will replace a broken link to ~/old/wezterm.lua",
                    "     ✓  nvim       already linked",
                    "     !  ghostty    can't link: a real file is already there",
                    "",
                    f"  zsh:  ~/.zshrc  →  {repo}/zsh/.zshrc",
                    "",
                    "  Enter  link 2 configs",
                    "  ↑ ↓ move    Space select    A all    M switch to unlink    Q quit",
                ])
                self.assertEqual(term.press("m").screen().split("\n"), [
                    "",
                    "  dotverse    install  [ UNLINK ]",
                    "",
                    f"  Choose which links to remove. Your configs stay in {repo}.",
                    "",
                    "  >  -  zsh        not linked",
                    "     -  tmux       not linked",
                    "     -  wezterm    not ours: broken link to ~/old/wezterm.lua",
                    "    [x] nvim       will remove link",
                    "     -  ghostty    not ours: a real file",
                    "",
                    f"  zsh:  ~/.zshrc  →  {repo}/zsh/.zshrc",
                    "",
                    "  Enter  remove 1 link",
                    "  ↑ ↓ move    Space select    A all    M switch to install    Q quit",
                ])

    def test_window_sizes(self):
        for rows in (24, 17, 16, 10, 8, 7, 5, 4):
            with self.subTest(rows=rows):
                term = Terminal(self, rows=rows, cols=40)
                for key, name in (("j", "tmux"), ("jjj", "ghostty"), ("kkkk", "zsh")):
                    term.press(*key)
                    self.assertEqual(term.cursor(), name)
                    self.assertLessEqual(len(term.screen().split("\n")), rows)
                    self.assertIn("Enter", term.screen())
        term = Terminal(self)
        term.resize(8, 40)
        self.assertLessEqual(len(term.press("j").screen().split("\n")), 8)


if __name__ == "__main__":
    unittest.main()
