"""Local setup and exclusive access to the separate AI Caller Bluetooth runtime."""

import fcntl
import hashlib
import os
import platform
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .queue import RequestError

# Public upstream revision and GitHub source archive checksum.
REVISION = "312e6dad79655f6e538c914c399475a2cdec4555"  # pragma: allowlist secret
ARCHIVE_URL = f"https://codeload.github.com/lzsnolimit/ai-caller/tar.gz/{REVISION}"
ARCHIVE_SHA256 = (
    "ca50240ee182978c34c2e97d764659f3b7d16345713ec47b6d39e07ac52a5e77"  # pragma: allowlist secret
)
ADDRESS = re.compile(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}")


def root():
    data = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    return data / "agent-phone-bridge" / "mac"


def private(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RequestError("The Bluetooth data directory must be local and private (0700).")
    return directory


def require_mac():
    if platform.system() != "Darwin":
        raise RequestError("The mac-bluetooth backend requires a Mac with a supported built-in controller.")
    blueutil = shutil.which("blueutil")
    if not blueutil:
        raise RequestError("Install blueutil with Homebrew before setting up mac-bluetooth.")
    return blueutil


def execute(args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def install():
    require_mac()
    if not (3, 11) <= sys.version_info[:2] < (3, 13):
        raise RequestError("Use Python 3.11 or 3.12 for the Mac Bluetooth backend.")
    if sys.prefix == sys.base_prefix:
        raise RequestError("Install the Mac backend from the project's Python virtual environment.")
    base = private(root())
    source = base / f"ai-caller-{REVISION}"
    execute(["xcode-select", "-p"], capture_output=True)
    if not source.exists():
        with tempfile.TemporaryDirectory(dir=base) as temporary:
            download = Path(temporary) / "ai-caller.tar.gz"
            execute(
                [
                    "curl",
                    "--fail",
                    "--silent",
                    "--show-error",
                    "--location",
                    "--proto",
                    "=https",
                    "--max-time",
                    "45",
                    "--output",
                    str(download),
                    ARCHIVE_URL,
                ],
                timeout=50,
            )
            with download.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if digest != ARCHIVE_SHA256:
                raise RequestError("The AI Caller archive does not match the pinned release digest.")
            with tarfile.open(download, "r:gz") as archive:
                archive.extractall(temporary, filter="data")
            (Path(temporary) / source.name).rename(source)
    verify_source(source)
    execute(
        [sys.executable, "-m", "pip", "install", "-r", str(source / "server/requirements-mac.txt")],
        timeout=180,
    )
    execute(
        [sys.executable, str(source / "server/mac/native/build.py")],
        env={**os.environ, "PHONE_MAC_NATIVE_DIR": str(base / "native")},
        timeout=60,
    )
    return {"mac_runtime": "installed"}


def verify_source(source):
    if not (source / "server/mac/native/acipc_pair.py").is_file():
        raise RequestError("Run agent-phone setup-mac to install the pinned Bluetooth runtime.")


def configure():
    require_mac()
    base = private(root())
    source = base / f"ai-caller-{REVISION}"
    verify_source(source)
    if not (base / "native/libacipc_bridge.dylib").is_file():
        raise RequestError("Run agent-phone setup-mac to build the Bluetooth library.")
    os.environ["PHONE_MAC_NATIVE_DIR"] = str(base / "native")
    os.environ["PHONE_DATA_DIR"] = str(private(base / "pairing"))
    sys.path.insert(0, str(source))


def selected_address():
    address = os.environ.get("PHONE_BRIDGE_ANDROID_ADDRESS", "").strip().upper()
    if not ADDRESS.fullmatch(address):
        raise RequestError("Set PHONE_BRIDGE_ANDROID_ADDRESS to the Android Bluetooth address.")
    return address


@contextmanager
def exclusive_controller():
    blueutil = require_mac()
    base = private(root())
    fd = os.open(base / "radio.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RequestError("Another local phone operation holds the Bluetooth controller.") from exc

        def power(*args):
            return execute(
                [blueutil, "--power", *args], capture_output=True, text=True, timeout=8
            ).stdout.strip()

        initial = power()
        if initial != "1":
            raise RequestError(
                "Turn macOS Bluetooth on and stop other Bluetooth gateway applications first."
            )
        if execute([blueutil, "--connected"], capture_output=True, text=True, timeout=8).stdout.strip():
            raise RequestError(
                "Disconnect active macOS Bluetooth accessories first. Use a wired or built-in input device."
            )
        # SIGTERM follows the same restoration path as Ctrl-C. Force-kill cannot run cleanup.
        original = signal.getsignal(signal.SIGTERM)

        def interrupted(*_):
            raise KeyboardInterrupt

        signal.signal(signal.SIGTERM, interrupted)
        try:
            power("0")
            if power() != "0":
                raise RequestError("macOS did not release the Bluetooth controller.")
            yield
        finally:
            try:
                power("1")
                if power() != "1":
                    raise RequestError("Bluetooth restore failed. Turn Bluetooth on in macOS Settings.")
            except subprocess.SubprocessError:
                raise RequestError(
                    "Bluetooth restore failed. Turn Bluetooth on in macOS Settings."
                ) from None
            finally:
                signal.signal(signal.SIGTERM, original)
