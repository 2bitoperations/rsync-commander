"""Route ssh's interactive prompts (password, key passphrase, new host key) to
our UI, for the GUI and TUI where there is no terminal to type into.

ssh runs $SSH_ASKPASS with the prompt text as argv[1] and reads the answer from
its stdout. Our askpass is a tiny script that runs `main()` below. main() relays
the prompt over a private Unix socket to the AskpassServer in the app, which
asks the user and sends back the answer. The socket lives in a 0700 temp dir
and is removed once authentication is done.

Prompt kinds sent to the UI's prompter(prompt, kind) -> str | None:
  "secret"   password / passphrase (input should be masked)
  "text"     free text, e.g. a "(yes/no/[fingerprint])" host-key question
  "confirm"  yes/no (SSH_ASKPASS_PROMPT=confirm); a truthy answer means yes
  "info"     a message to show (SSH_ASKPASS_PROMPT=none)
"""

import json
import os
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading

SOCK_ENV = "RC_ASKPASS_SOCK"
PORT_ENV = "RC_ASKPASS_PORT"
TOKEN_ENV = "RC_ASKPASS_TOKEN"


def _is_msix():
    """Return True when running inside a packaged MSIX container on Windows."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        length = ctypes.c_uint32(0)
        rc = ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(length), None)
        return rc != 15700  # APPMODEL_ERROR_NO_PACKAGE
    except Exception:
        return False


def prompt_kind(prompt, env=os.environ):
    p = env.get("SSH_ASKPASS_PROMPT", "")
    if p == "confirm":
        return "confirm"
    if p == "none":
        return "info"
    if "(yes/no" in prompt:
        return "text"
    return "secret"


class AskpassServer:
    def __init__(self, prompter):
        self.prompter = prompter
        self.prompts = 0
        self._closed = False
        self._win = sys.platform == "win32"
        if self._win:
            if _is_msix():
                # External ssh.exe cannot read MSIX VFS-redirected %TEMP%; use a real user dir.
                base = os.path.join(os.path.expanduser("~"), ".rcommander", "tmp")
                os.makedirs(base, exist_ok=True)
                self.dir = tempfile.mkdtemp(prefix="rc-", dir=base)
            else:
                self.dir = tempfile.mkdtemp(prefix="rc-")
            self.sock_path = None
            self._token = secrets.token_hex(16)
            self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self._srv.bind(("127.0.0.1", 0))
            self._port = self._srv.getsockname()[1]
            self.script = os.path.join(self.dir, "askpass.cmd")
            if getattr(sys, "frozen", False):
                cmd = f'{subprocess.list2cmdline([sys.executable, "askpass"])} %*'
            else:
                cmd = f'{subprocess.list2cmdline([sys.executable, "-m", "rcommander.askpass"])} %*'
            with open(self.script, "w") as f:
                f.write("@echo off\r\n" + cmd + "\r\n")
        else:
            self.dir = tempfile.mkdtemp(prefix="rc-", dir="/tmp")   # 0700
            self.sock_path = os.path.join(self.dir, "a")
            self._token = None
            self._port = None
            self.script = os.path.join(self.dir, "askpass")
            self._srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self._srv.bind(self.sock_path)
            if getattr(sys, "frozen", False):
                cmd = f"exec {shlex.quote(sys.executable)} askpass \"$@\""
            else:
                cmd = f"exec {shlex.quote(sys.executable)} -m rcommander.askpass \"$@\""
            with open(self.script, "w") as f:
                f.write("#!/bin/sh\n" + cmd + "\n")
            os.chmod(self.script, 0o700)
        self._srv.listen(4)
        threading.Thread(target=self._serve, daemon=True, name="askpass").start()

    def env(self):
        e = {"SSH_ASKPASS": self.script, "SSH_ASKPASS_REQUIRE": "force",
             "DISPLAY": os.environ.get("DISPLAY") or ":0"}
        if self._win:
            e[PORT_ENV] = str(self._port)
            e[TOKEN_ENV] = self._token
        else:
            e[SOCK_ENV] = self.sock_path
        return e

    def _serve(self):
        while not self._closed:
            try:
                conn, _ = self._srv.accept()
            except OSError:
                return
            with conn:
                try:
                    req = json.loads(conn.makefile("r").readline())
                    if self._token is not None and req.get("token") != self._token:
                        continue
                    self.prompts += 1
                    ans = self.prompter(req["prompt"], req["kind"])
                except Exception:
                    ans = None
                try:
                    conn.sendall((json.dumps({"answer": ans}) + "\n").encode())
                except OSError:
                    pass

    def close(self):
        self._closed = True
        try:
            self._srv.close()
        except OSError:
            pass
        shutil.rmtree(self.dir, ignore_errors=True)


def main(argv=None):
    """The askpass program itself (run by ssh)."""
    argv = sys.argv[1:] if argv is None else argv
    prompt = argv[0] if argv else ""
    kind = prompt_kind(prompt)
    port = os.environ.get(PORT_ENV)
    path = os.environ.get(SOCK_ENV)
    if not port and not path:
        return 1
    try:
        if port:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.connect(("127.0.0.1", int(port)))
            payload = {"prompt": prompt, "kind": kind, "token": os.environ.get(TOKEN_ENV)}
        else:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.connect(path)
            payload = {"prompt": prompt, "kind": kind}
        with s:
            s.sendall((json.dumps(payload) + "\n").encode())
            ans = json.loads(s.makefile("r").readline()).get("answer")
    except (OSError, ValueError):
        return 1
    if ans is None or (kind == "confirm" and not ans):
        return 1
    if kind not in ("confirm", "info"):
        sys.stdout.write(str(ans) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
