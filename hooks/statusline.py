#!/usr/bin/env python3
"""Status line for the bossa plugin, plus the SessionStart installer that wires it in.

With no argument it reads the status line JSON from stdin and prints one line. With
--install (SessionStart hook) it copies itself and py.sh into CLAUDE_PLUGIN_DATA and adds a
statusLine entry to the Claude settings, but only when none is configured. Set
BOSSA_STATUSLINE=off to turn the installer off. Unreadable input prints nothing.
"""
import json
import math
import os
import re
import shlex
import stat
import sys
import tempfile
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Tuple

EXIT_OK = 0
EXIT_SELFTEST_FAILED = 1

SEPARATOR = " \u00b7 "
RESET_MARK = "\u21bb"
RESET_FORMAT = "%a %H:%M"
TOKENS_PER_THOUSAND = 1000
WEEKLY_KEY = "seven_day"
WEEKLY_LABEL = "7d"
EXTRA_WINDOW_PREFIX = WEEKLY_KEY + "_"
SKIPPED_WINDOWS = ("five_hour", WEEKLY_KEY, "spend_limit")
IGNORE_CASE_IN_HOME = os.name == "nt"
CONTROL_PATTERN = re.compile(r"[\x00-\x1f\x7f-\x9f]")

SESSION_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")
MODE_PATTERN = re.compile(r"[a-z0-9-]{1,20}")
MODE_MAX_BYTES = 64
DEFAULT_MODE = "full"
OFF_MODE = "off"
ULTRA_MODE = "ultra"
COLOURED = "\033[38;5;%dm%s\033[0m"
CAVEMAN_COLOUR = 172
PONYTAIL_COLOUR = 108
PONYTAIL_ULTRA_COLOUR = 173

CONFIG_DIR_VARIABLE = "CLAUDE_CONFIG_DIR"
DATA_DIR_VARIABLE = "CLAUDE_PLUGIN_DATA"
DISABLE_VARIABLE = "BOSSA_STATUSLINE"
DISABLED_VALUES = ("off", "0", "false", "no")
SCRIPT_NAME = "statusline.py"
LAUNCHER_NAME = "py.sh"
SETTINGS_NAME = "settings.json"
STATUS_LINE_KEY = "statusLine"
JSON_INDENT = 2
DATA_DIR_MODE = 0o700
OWNER_ONLY_FILE_MODE = 0o600
TEMPORARY_PREFIX = ".statusline-"


def _number(value: Any) -> Optional[float]:
    """Return value as a finite float, or None for anything else (bool included)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _dig(data: Any, *path: str) -> Any:
    """Follow dict keys, returning None as soon as a level is not a dict or lacks the key."""
    for key in path:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def _text(value: Any) -> Optional[str]:
    """Return a stdin string without control characters, or None when it is not text or blank."""
    if not isinstance(value, str):
        return None
    cleaned = CONTROL_PATTERN.sub("", value)
    return cleaned if cleaned.strip() else None


def _config_dir(env: Mapping[str, str], home: str) -> str:
    """Return the Claude config directory: CLAUDE_CONFIG_DIR when set, else ~/.claude."""
    return env.get(CONFIG_DIR_VARIABLE) or os.path.join(home, ".claude")


def _context_segment(data: Dict) -> Optional[str]:
    size = _number(_dig(data, "context_window", "context_window_size"))
    if size is None or size <= 0:
        return None
    percent = _number(_dig(data, "context_window", "used_percentage")) or 0.0
    used = _number(_dig(data, "context_window", "total_input_tokens")) or 0.0
    return "ctx %d%% (%dk/%dk)" % (
        round(percent),
        round(used / TOKENS_PER_THOUSAND),
        round(size / TOKENS_PER_THOUSAND),
    )


def _folder_segment(data: Dict, home: str, ignore_case: bool) -> Optional[str]:
    raw = _text(_dig(data, "workspace", "current_dir")) or _text(data.get("cwd"))
    if raw is None:
        return None
    path = raw.replace("\\", "/")
    prefix = home.replace("\\", "/").rstrip("/")
    head = path[: len(prefix)]
    if ignore_case:
        head, prefix = head.lower(), prefix.lower()
    if prefix and head == prefix and path[len(prefix) : len(prefix) + 1] in ("", "/"):
        return "~" + path[len(prefix) :]
    return path


def _window_segment(label: str, window: Any) -> Optional[str]:
    percent = _number(_dig(window, "used_percentage"))
    if percent is None:
        return None
    text = "%s %d%%" % (label, round(percent))
    reset = _number(window.get("resets_at"))
    if reset is not None:
        try:
            text += " " + RESET_MARK + datetime.fromtimestamp(reset).strftime(RESET_FORMAT)
        except (OverflowError, OSError, ValueError):
            pass  # out-of-range epoch: keep the usage without a reset time
    return text


def _usage_segments(data: Dict) -> List[str]:
    limits = data.get("rate_limits")
    if not isinstance(limits, dict):
        return []
    found = [_window_segment(WEEKLY_LABEL, limits.get(WEEKLY_KEY))]
    # ponytail: extra windows are undocumented; the label heuristic (strip the seven_day_
    # prefix, title-case) is the ceiling, so an odd key just renders an odd label.
    for key in sorted(limits):
        if key in SKIPPED_WINDOWS:
            continue
        label = key[len(EXTRA_WINDOW_PREFIX) :] if key.startswith(EXTRA_WINDOW_PREFIX) else key
        label = _text(label.replace("_", " "))
        if label is not None:
            found.append(_window_segment(label.strip().title(), limits[key]))
    return [segment for segment in found if segment]


def _read_mode(path: str) -> Optional[str]:
    """Return the validated mode stored in a flag file, or None when there is no badge."""
    if os.path.islink(path) or not os.path.isfile(path):
        return None
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MODE_MAX_BYTES)
    except OSError:
        return None
    first = (raw.decode("utf-8", "replace").splitlines() or [""])[0].strip().lower()
    if first in ("", DEFAULT_MODE):
        return DEFAULT_MODE
    if first == OFF_MODE or not MODE_PATTERN.fullmatch(first):
        return None
    return first


def _badge(tag: str, mode: Optional[str], colour: int) -> Optional[str]:
    if mode is None:
        return None
    text = "[%s]" % tag if mode == DEFAULT_MODE else "[%s:%s]" % (tag, mode.upper())
    return COLOURED % (colour, text)


def _badges(data: Dict, config_dir: str) -> List[str]:
    caveman_path = os.path.join(config_dir, ".caveman-active")
    session = data.get("session_id")
    if isinstance(session, str) and SESSION_ID_PATTERN.fullmatch(session):
        per_session = os.path.join(config_dir, ".caveman-sessions", session + ".mode")
        if os.path.exists(per_session):
            caveman_path = per_session
    ponytail = _read_mode(os.path.join(config_dir, ".ponytail-active"))
    ponytail_colour = PONYTAIL_ULTRA_COLOUR if ponytail == ULTRA_MODE else PONYTAIL_COLOUR
    found = [
        _badge("CAVEMAN", _read_mode(caveman_path), CAVEMAN_COLOUR),
        _badge("PONYTAIL", ponytail, ponytail_colour),
    ]
    return [badge for badge in found if badge]


def render(data: Dict, home: str, config_dir: str, ignore_case: bool = False) -> str:
    """Build the status line text for one payload; ignore_case matches the home prefix loosely."""
    segments = [
        _text(_dig(data, "model", "display_name")) or _text(_dig(data, "model", "id")),
        _text(_dig(data, "effort", "level")),
        _context_segment(data),
        _folder_segment(data, home, ignore_case),
    ]
    segments += _usage_segments(data)
    joined = SEPARATOR.join(segment for segment in segments if segment)
    return " ".join(part for part in [joined] + _badges(data, config_dir) if part)


def _encode_line(line: str) -> bytes:
    """Encode one output line as UTF-8; lone surrogates from stdin become '?'."""
    return (line + "\n").encode("utf-8", "replace")


def _write_atomically(path: str, content: bytes, mode: Optional[int] = None) -> None:
    """Write content through a temp file in the same directory, then replace path."""
    handle, temporary = tempfile.mkstemp(dir=os.path.dirname(path), prefix=TEMPORARY_PREFIX)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(content)
        if mode is not None:
            os.chmod(temporary, mode)
        os.replace(temporary, path)
    except Exception:
        try:
            os.chmod(temporary, OWNER_ONLY_FILE_MODE)  # Windows cannot remove read-only files
            os.remove(temporary)
        except OSError:
            pass
        raise


def _sync_file(source: str, destination: str) -> None:
    with open(source, "rb") as stream:
        content = stream.read()
    if os.path.exists(destination):
        with open(destination, "rb") as stream:
            if stream.read() == content:
                return
    _write_atomically(destination, content)


def _add_status_line(config_dir: str, launcher: str) -> None:
    """Add the statusLine entry to settings.json unless one exists or the file is unusable."""
    if not os.path.isdir(config_dir):
        return
    path = os.path.realpath(os.path.join(config_dir, SETTINGS_NAME))
    settings: Any = {}
    mode = None
    # ponytail: no lock, a concurrent writer between this read and the replace loses its
    # edit; acceptable because the write happens once per machine.
    if os.path.exists(path):
        if not os.access(path, os.W_OK):
            return  # a read-only settings file is the user's choice
        mode = stat.S_IMODE(os.stat(path).st_mode)
        with open(path, "rb") as stream:
            raw = stream.read()
        try:
            settings = json.loads(raw.decode("utf-8-sig"))
        except ValueError:
            settings = None
        if not isinstance(settings, dict) or STATUS_LINE_KEY in settings:
            return
    command = "sh %s %s" % (shlex.quote(launcher.replace("\\", "/")), SCRIPT_NAME)
    settings[STATUS_LINE_KEY] = {"type": "command", "command": command}
    text = json.dumps(settings, indent=JSON_INDENT, ensure_ascii=False, allow_nan=False) + "\n"
    _write_atomically(path, text.encode("utf-8"), mode)


def install(env: Mapping[str, str], source_dir: str, home: str) -> None:
    """Copy the script into the plugin data dir and set statusLine when none is configured."""
    if env.get(DISABLE_VARIABLE, "").strip().lower() in DISABLED_VALUES:
        return
    data_dir = env.get(DATA_DIR_VARIABLE, "")
    if not os.path.isabs(data_dir):
        return
    os.makedirs(data_dir, mode=DATA_DIR_MODE, exist_ok=True)
    for name in (SCRIPT_NAME, LAUNCHER_NAME):
        _sync_file(os.path.join(source_dir, name), os.path.join(data_dir, name))
    _add_status_line(_config_dir(env, home), os.path.join(data_dir, LAUNCHER_NAME))


Check = Tuple[str, Any, Any]


def _write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as stream:
        stream.write(text.encode("utf-8"))


def _read_bytes(path: str) -> bytes:
    with open(path, "rb") as stream:
        return stream.read()


def _sandbox(root: str, name: str, files: Dict[str, str]) -> str:
    """Create root/name holding the given relative files and return its path."""
    base = os.path.join(root, name)
    os.makedirs(base, exist_ok=True)
    for relative, text in files.items():
        _write_text(os.path.join(base, relative), text)
    return base


def _render_checks(root: str) -> List[Check]:
    home = "/home/u"
    reset = datetime(2026, 12, 13, 3, 0).timestamp()
    window = {"used_percentage": 52, "resets_at": reset}
    flags = _sandbox(root, "flags", {".caveman-active": "full", ".ponytail-active": "full"})
    empty = _sandbox(root, "empty", {})
    full = {
        "model": {"display_name": "Fable 5.2", "id": "fable-5-2"},
        "effort": {"level": "high"},
        "context_window": {
            "used_percentage": 0,
            "total_input_tokens": 0,
            "context_window_size": 1000000,
        },
        "workspace": {"current_dir": "/home/u/repos/takeoff-service"},
        "rate_limits": {
            "five_hour": {"used_percentage": 10, "resets_at": reset},
            "seven_day": dict(window, used_percentage=33),
            "seven_day_fable": window,
            "spend_limit": {"used_percentage": 5},
        },
    }
    target = (
        "Fable 5.2 \u00b7 high \u00b7 ctx 0% (0k/1000k) \u00b7 ~/repos/takeoff-service"
        " \u00b7 7d 33% \u21bbSun 03:00 \u00b7 Fable 52% \u21bbSun 03:00"
        " \033[38;5;172m[CAVEMAN]\033[0m \033[38;5;108m[PONYTAIL]\033[0m"
    )
    hostile = {
        "model": 5,
        "effort": [],
        "context_window": "x",
        "workspace": None,
        "cwd": 3,
        "rate_limits": {"seven_day": "x", "seven_day_a": {"used_percentage": True}},
    }
    checks: List[Check] = [
        ("full target line", render(full, home, flags), target),
        ("empty object", render({}, home, empty), ""),
        ("hostile shapes", render(hostile, home, empty), ""),
        ("model id fallback", render({"model": {"id": "m1"}}, home, empty), "m1"),
        (
            "null used_percentage",
            render({"context_window": {"used_percentage": None, "context_window_size": 2000}},
                   home, empty),
            "ctx 0% (0k/2k)",
        ),
        (
            "infinite window size skipped",
            render({"context_window": {"context_window_size": float("inf")}}, home, empty),
            "",
        ),
        ("no rate_limits", "7d" in render({"cwd": "/x"}, home, empty), False),
        (
            "only five_hour and spend_limit",
            render({"rate_limits": {"five_hour": window, "spend_limit": window}}, home, empty),
            "",
        ),
        (
            "out-of-range reset",
            render({"rate_limits": {"seven_day": {"used_percentage": 33, "resets_at": 1e20}}},
                   home, empty),
            "7d 33%",
        ),
        ("cwd fallback", render({"cwd": "/tmp/x"}, home, empty), "/tmp/x"),
        ("home itself", render({"cwd": "/home/u"}, home, empty), "~"),
        ("sibling of home", render({"cwd": "/home/uu/x"}, home, empty), "/home/uu/x"),
        (
            "windows folder",
            render({"cwd": "C:\\Users\\u\\repos\\x"}, "C:\\Users\\u", empty),
            "~/repos/x",
        ),
        (
            "windows home ignores case",
            render({"cwd": "c:\\users\\U\\x"}, "C:\\Users\\u", empty, ignore_case=True),
            "~/x",
        ),
        (
            "home case matters by default",
            render({"cwd": "c:\\users\\U\\x"}, "C:\\Users\\u", empty),
            "c:/users/U/x",
        ),
        ("lone surrogate encodes", _encode_line(render({"cwd": "\ud800"}, home, empty)), b"?\n"),
        (
            "controls stripped from cwd",
            render({"cwd": "/a\x1b]0;x\x07\nb"}, home, empty),
            "/a]0;xb",
        ),
        (
            "controls stripped from model, effort and label",
            render(
                {
                    "model": {"display_name": "F\x1b[2Jx"},
                    "effort": {"level": "hi\ngh"},
                    "rate_limits": {"seven_day_fa\x1bble": window},
                },
                home,
                empty,
            ).split(" \u00b7 ")[0:3],
            ["F[2Jx", "high", "Fable 52% \u21bbSun 03:00"],
        ),
        (
            "empty labels skipped",
            render(
                {"rate_limits": {"": window, "seven_day_": window, "\x1b": window}}, home, empty
            ),
            "",
        ),
    ]
    return checks + _badge_checks(root, home)


def _badge_checks(root: str, home: str) -> List[Check]:
    def badges(name: str, files: Dict[str, str], data: Optional[Dict] = None) -> str:
        return render(data or {}, home, _sandbox(root, name, files))

    caveman = "\033[38;5;172m[CAVEMAN%s]\033[0m"
    ponytail = "\033[38;5;%dm[PONYTAIL%s]\033[0m"
    session_files = {
        ".caveman-active": "lite",
        ".caveman-sessions/abc.mode": "ultra",
        "x.mode": "ultra",
    }
    checks: List[Check] = [
        ("caveman ultra", badges("b1", {".caveman-active": "Ultra\n"}), caveman % ":ULTRA"),
        ("ponytail ultra", badges("b2", {".ponytail-active": "ultra"}), ponytail % (173, ":ULTRA")),
        ("ponytail lite", badges("b3", {".ponytail-active": "lite"}), ponytail % (108, ":LITE")),
        ("empty mode is full", badges("b4", {".ponytail-active": ""}), ponytail % (108, "")),
        ("off mode", badges("b5", {".caveman-active": "off", ".ponytail-active": "off"}), ""),
        ("missing files", badges("b6", {}), ""),
        ("escape content", badges("b7", {".caveman-active": "\x1b[31m"}), ""),
        ("escape after valid mode", badges("b8", {".caveman-active": "full\x1b[2J"}), ""),
        ("overlong mode", badges("b9", {".caveman-active": "a" * 30}), ""),
        (
            "caveman then ponytail",
            badges("b10", {".caveman-active": "full", ".ponytail-active": "lite"}),
            (caveman % "") + " " + (ponytail % (108, ":LITE")),
        ),
        (
            "per-session file wins",
            badges("b11", session_files, {"session_id": "abc"}),
            caveman % ":ULTRA",
        ),
        (
            "session without file uses global",
            badges("b12", session_files, {"session_id": "zzz"}),
            caveman % ":LITE",
        ),
        (
            "traversal session id ignored",
            badges("b13", dict(session_files, **{".caveman-active": "full"}),
                   {"session_id": "../x"}),
            caveman % "",
        ),
        ("config dir from env", _config_dir({CONFIG_DIR_VARIABLE: "/c"}, home), "/c"),
        ("config dir default", _config_dir({}, home), os.path.join(home, ".claude")),
        ("config dir empty env", _config_dir({CONFIG_DIR_VARIABLE: ""}, home),
         os.path.join(home, ".claude")),
    ]
    if hasattr(os, "mkfifo"):
        fifo_dir = _sandbox(root, "fifo", {})
        os.mkfifo(os.path.join(fifo_dir, ".caveman-active"))
        checks.append(("fifo flag skipped", render({}, home, fifo_dir), ""))
    target = os.path.join(_sandbox(root, "linked", {"real": "ultra"}), "real")
    link = os.path.join(root, "linked", ".caveman-active")
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        return checks
    return checks + [("symlinked flag skipped", render({}, home, os.path.dirname(link)), "")]


def _atomic_write_checks(root: str) -> List[Check]:
    blocked = os.path.join(_sandbox(root, "atomic", {}), "blocked")
    os.makedirs(blocked)
    raised = False
    try:
        _write_atomically(blocked, b"secret", stat.S_IREAD)
    except OSError:
        raised = True
    left = [
        name for name in os.listdir(os.path.dirname(blocked)) if name.startswith(TEMPORARY_PREFIX)
    ]
    return [("failed replace raises", raised, True), ("failed replace leaves no temp", left, [])]


def _install_checks(root: str) -> List[Check]:
    source = _sandbox(root, "source", {SCRIPT_NAME: "script v2\n", LAUNCHER_NAME: "launcher\n"})
    home = os.path.join(root, "home")

    def scenario(name: str, settings: Optional[bytes], extra: Optional[Dict[str, str]] = None):
        """Return (env, settings path, data dir) for one fresh install sandbox."""
        config = _sandbox(root, name + "-config", {})
        data = os.path.join(root, name + "-data")
        path = os.path.join(config, SETTINGS_NAME)
        if settings is not None:
            with open(path, "wb") as stream:
                stream.write(settings)
        env = {CONFIG_DIR_VARIABLE: config, DATA_DIR_VARIABLE: data}
        env.update(extra or {})
        return env, path, data

    def unchanged(name: str, settings: bytes, extra: Optional[Dict[str, str]] = None) -> bytes:
        env, path, _ = scenario(name, settings, extra)
        install(env, source, home)
        return _read_bytes(path)

    original = b'{"b": 1, "a": {"x": 2}}'
    env, path, data = scenario("add", original)
    _write_text(os.path.join(data, SCRIPT_NAME), "stale\n")
    install(env, source, home)
    added = json.loads(_read_bytes(path).decode("utf-8"))
    first_bytes = _read_bytes(path)
    install(env, source, home)
    launcher = shlex.quote(os.path.join(data, LAUNCHER_NAME).replace("\\", "/"))
    bom_env, bom_path, _ = scenario("bom", b"\xef\xbb\xbf" + original)
    install(bom_env, source, home)
    new_env, new_path, _ = scenario("new", None)
    install(new_env, source, home)
    off_env, off_path, off_data = scenario("off", original, {DISABLE_VARIABLE: " No "})
    install(off_env, source, home)
    none_env, none_path, none_data = scenario("nodata", original)
    none_env[DATA_DIR_VARIABLE] = ""
    install(none_env, source, home)
    missing_env, _, missing_data = scenario("noconfig", None)
    missing_env[CONFIG_DIR_VARIABLE] = os.path.join(root, "absent-config")
    install(missing_env, source, home)
    present = b'{"statusLine": null, "k": 1}'
    inf_env, inf_path, _ = scenario("inf", b'{"x": 1e999}')
    try:
        install(inf_env, source, home)
    except ValueError:
        pass
    relative_env, relative_path, _ = scenario("relative", original)
    relative_env[DATA_DIR_VARIABLE] = "bossa-selftest-relative-data"
    install(relative_env, source, home)
    readonly_env, readonly_path, _ = scenario("readonly", original)
    os.chmod(readonly_path, stat.S_IREAD)
    if not os.access(readonly_path, os.W_OK):
        install(readonly_env, source, home)
    readonly_bytes = _read_bytes(readonly_path)
    os.chmod(readonly_path, stat.S_IREAD | stat.S_IWRITE)
    leftovers = [name for name in os.listdir(os.path.dirname(readonly_path))
                 if name.startswith(TEMPORARY_PREFIX)]
    return [
        ("install keeps other keys in order", list(added), ["b", "a", STATUS_LINE_KEY]),
        (
            "install command",
            added[STATUS_LINE_KEY],
            {"type": "command", "command": "sh %s %s" % (launcher, SCRIPT_NAME)},
        ),
        ("install command forward slashes", "\\" in added[STATUS_LINE_KEY]["command"], False),
        (
            "install copies both files",
            [_read_bytes(os.path.join(data, name)) for name in (SCRIPT_NAME, LAUNCHER_NAME)],
            [b"script v2\n", b"launcher\n"],
        ),
        ("second run is a no-op", _read_bytes(path), first_bytes),
        ("existing statusLine untouched", unchanged("have", present), present),
        ("invalid JSON untouched", unchanged("bad", b'{"a": '), b'{"a": '),
        ("non-object JSON untouched", unchanged("list", b"[1]"), b"[1]"),
        (
            "BOM settings parsed",
            list(json.loads(_read_bytes(bom_path))),
            ["b", "a", STATUS_LINE_KEY],
        ),
        ("missing settings created", list(json.loads(_read_bytes(new_path))), [STATUS_LINE_KEY]),
        ("disabled leaves settings", _read_bytes(off_path), original),
        ("disabled copies nothing", os.path.exists(off_data), False),
        ("no data dir leaves settings", _read_bytes(none_path), original),
        ("missing config dir creates nothing", os.path.exists(os.path.join(
            root, "absent-config")), False),
        ("missing config dir still copies", os.path.exists(missing_data), True),
        ("non-finite number untouched", _read_bytes(inf_path), b'{"x": 1e999}'),
        ("relative data dir does nothing", _read_bytes(relative_path), original),
        ("relative data dir not created", os.path.exists("bossa-selftest-relative-data"), False),
        ("read-only settings untouched", readonly_bytes, original),
        ("read-only settings leave no temp", leftovers, []),
    ] + _posix_install_checks(scenario, source, home)


def _posix_install_checks(scenario: Any, source: str, home: str) -> List[Check]:
    if os.name == "nt":
        return []
    env, path, data = scenario("posix", b'{"a": 1}')
    os.chmod(path, 0o640)
    install(env, source, home)
    return [
        ("settings permissions kept", stat.S_IMODE(os.stat(path).st_mode), 0o640),
        ("data dir is private", stat.S_IMODE(os.stat(data).st_mode), DATA_DIR_MODE),
    ]


def selftest() -> int:
    """Run the built-in cases and report how many pass."""
    with tempfile.TemporaryDirectory() as root:
        checks = (
            _render_checks(os.path.join(root, "render"))
            + _atomic_write_checks(root)
            + _install_checks(os.path.join(root, "install"))
        )
    failures = [
        "FAIL %s: want %r, got %r" % (name, want, got)
        for name, got, want in checks
        if got != want
    ]
    if failures:
        print("\n".join(failures), file=sys.stderr)
        return EXIT_SELFTEST_FAILED
    print("bossa statusline selftest: %d cases passed" % len(checks))
    return EXIT_OK


def _run_install() -> int:
    try:
        install(os.environ, os.path.dirname(os.path.abspath(__file__)), os.path.expanduser("~"))
    except Exception as error:
        print("bossa statusline: install failed: %s: %s" % (type(error).__name__, error),
              file=sys.stderr)
    return EXIT_OK


def _run_render() -> int:
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
    except (ValueError, RecursionError):
        return EXIT_OK
    if not isinstance(data, dict):
        return EXIT_OK
    home = os.path.expanduser("~")
    line = render(data, home, _config_dir(os.environ, home), IGNORE_CASE_IN_HOME)
    sys.stdout.buffer.write(_encode_line(line))
    sys.stdout.buffer.flush()
    return EXIT_OK


def main(argv: List[str]) -> int:
    """Dispatch on --selftest or --install, else render the status line from stdin."""
    if "--selftest" in argv[1:]:
        return selftest()
    if "--install" in argv[1:]:
        return _run_install()
    return _run_render()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
