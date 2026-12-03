"""The `lighthouse` command."""

import argparse
import os
import shutil
import subprocess
import sys
import urllib.request

from . import VERSION

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UNIT = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                    "systemd", "user", "lighthouse.service")
PORT = int(os.environ.get("LIGHTHOUSE_PORT", "7788"))


def has_service():
    return os.path.exists(UNIT) and shutil.which("systemctl") is not None


def systemctl(*args):
    return subprocess.call(["systemctl", "--user", *args])


def cmd_start(a):
    from .server import serve
    serve(a.port, a.lan)


def _token():
    from .server import access_token, home_dir
    return access_token(home_dir())


def cmd_status(a):
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{PORT}/api/state", headers={"Authorization": f"Bearer {_token()}"})
        with urllib.request.urlopen(req, timeout=3) as r:
            print(f"Lighthouse is running: http://127.0.0.1:{PORT}")
            return 0
    except OSError as e:
        if "403" in str(e):  # LAN mode answers 403 without the token, which still means it is up
            print(f"Lighthouse is running: http://127.0.0.1:{PORT}")
            return 0
        print("Lighthouse is not running." + (" Start it with: lighthouse restart" if has_service() else
                                            " Start it with: lighthouse start"))
        return 1


def cmd_service(action):
    def run(a):
        if not has_service():
            print("Lighthouse is not installed as a service. Run the installer, or use: lighthouse start")
            return 1
        return systemctl(action, "lighthouse")
    return run


def cmd_logs(a):
    if not has_service():
        print("Logs are shown in the terminal where you ran `lighthouse start`.")
        return 1
    return subprocess.call(["journalctl", "--user", "-u", "lighthouse", "-n", "100", "-f"])


def cmd_update(a):
    if not os.path.isdir(os.path.join(REPO_DIR, ".git")):
        print("This copy was not installed with git, so it cannot update itself.")
        return 1
    if subprocess.call(["git", "-C", REPO_DIR, "pull", "--ff-only"]) != 0:
        print("Update failed. Your data in ~/.lighthouse is untouched.")
        return 1
    if has_service():
        systemctl("restart", "lighthouse")
        print("Updated and restarted.")
    else:
        print("Updated. Restart Lighthouse to use the new version.")
    return 0


def cmd_token(a):
    from .server import access_token, home_dir, lan_ip
    code = access_token(home_dir())
    print(f"Open Lighthouse from any device on your network:  http://{lan_ip()}:{PORT}/?token={code}")
    print(f"Or go to http://{lan_ip()}:{PORT} and enter this access code:  {code}")
    print("On this computer itself: http://127.0.0.1:" + str(PORT) + "  (no code needed)")
    if has_service() and "--lan" not in open(UNIT).read():
        print("Note: Lighthouse is set to this computer only. Re-run the installer with --lan to open it to the network.")


def cmd_password(a):
    """Create the account or set a new password, from the Lighthouse computer itself."""
    import getpass

    from .server import hash_password, home_dir
    from .store import Store
    store = Store(os.path.join(home_dir(), "lighthouse.db"))
    acc = store.get("account")
    user = input(f"Username [{acc['username']}]: " if acc else "Username: ").strip() or (acc or {}).get("username", "")
    if not user:
        print("No username given.")
        return 1
    pw = getpass.getpass("New password (8+ characters): ")
    if len(pw) < 8 or pw != getpass.getpass("Again: "):
        print("Too short, or the two didn't match. Nothing changed.")
        return 1
    store.set("account", {"username": user, **hash_password(pw)})
    store.drop_session()
    print(f"Done. Sign in as {user}. Other devices have been signed out.")


def cmd_uninstall(a):
    if has_service():
        systemctl("disable", "--now", "lighthouse")
        os.remove(UNIT)
        systemctl("daemon-reload")
    link = os.path.expanduser("~/.local/bin/lighthouse")
    if os.path.islink(link):
        os.remove(link)
    if a.purge:
        shutil.rmtree(os.environ.get("LIGHTHOUSE_HOME") or os.path.expanduser("~/.lighthouse"), ignore_errors=True)
    shutil.rmtree(REPO_DIR, ignore_errors=True)
    print("Lighthouse is removed." + ("" if a.purge else " Your data is kept in ~/.lighthouse (use --purge to delete it)."))


def main(argv=None):
    p = argparse.ArgumentParser(prog="lighthouse", description="A small team of AI agents, run from your browser.")
    p.add_argument("--version", action="version", version=f"lighthouse {VERSION}")
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("start", help="run in this terminal (the service uses this)")
    s.add_argument("--lan", action="store_true", help="reachable from other devices, with the access code")
    s.add_argument("--local-only", action="store_true", help="only this computer (the default for `start`)")
    s.add_argument("--port", type=int, default=PORT)
    sub.add_parser("status", help="is it running?").set_defaults(fn=cmd_status)
    sub.add_parser("restart", help="restart the service").set_defaults(fn=cmd_service("restart"))
    sub.add_parser("stop", help="stop the service").set_defaults(fn=cmd_service("stop"))
    sub.add_parser("logs", help="follow the service log").set_defaults(fn=cmd_logs)
    sub.add_parser("update", help="get the newest version and restart").set_defaults(fn=cmd_update)
    sub.add_parser("token", help="show the link and access code for other devices").set_defaults(fn=cmd_token)
    sub.add_parser("password", help="set the username and password for signing in").set_defaults(fn=cmd_password)
    u = sub.add_parser("uninstall", help="remove Lighthouse (keeps your data unless --purge)")
    u.add_argument("--purge", action="store_true")
    u.set_defaults(fn=cmd_uninstall)
    s.set_defaults(fn=cmd_start)
    a = p.parse_args(argv)
    if not a.cmd:  # plain `lighthouse` starts it
        a = p.parse_args(["start", *(argv or sys.argv[1:])])
    return a.fn(a) or 0
