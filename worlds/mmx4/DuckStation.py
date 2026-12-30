"""Reads and writes PlayStation RAM through DuckStation's exported shared memory (Windows and Linux).

DuckStation creates a shared memory object called duckstation_<process id> when
ExportSharedMemory is enabled. PlayStation main RAM starts at offset 0.
"""
import logging
import mmap
import os
import subprocess
import sys

logger = logging.getLogger("Client")

RAM_SIZE = 0x200000


class RequestFailedError(Exception):
    pass


def _process_ids() -> list:
    """Process ids that may have a DuckStation shared memory object."""
    if sys.platform == "win32":
        output = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True,
                                errors="ignore", creationflags=subprocess.CREATE_NO_WINDOW).stdout
        rows = (line.strip('"').split('","') for line in output.splitlines())
        return [int(row[1]) for row in rows if len(row) > 1 and row[0].lower().startswith("duckstation")]
    # Linux: the object's name carries the pid, so there is no need to search processes.
    names = os.listdir("/dev/shm") if os.path.isdir("/dev/shm") else []
    pids = [name.rpartition("_")[2] for name in names if name.startswith("duckstation_")]
    return [int(pid) for pid in pids if pid.isdigit() and os.path.exists(f"/proc/{pid}")]


def is_running() -> bool:
    if sys.platform == "win32":
        return bool(_process_ids())
    for pid in os.listdir("/proc") if os.path.isdir("/proc") else []:
        try:
            # An AppImage runs as "AppRun" from a .mount_DuckSt... folder, so check the path.
            if pid.isdigit() and "duckst" in os.readlink(f"/proc/{pid}/exe").lower():
                return True
        except OSError:
            continue
    return False


class _WindowsMemory:
    def __init__(self, pid: int):
        import ctypes
        from ctypes import wintypes
        self.ctypes = ctypes
        kernel32 = self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenFileMappingW.restype = wintypes.HANDLE
        kernel32.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.MapViewOfFile.restype = ctypes.c_void_p
        kernel32.MapViewOfFile.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                                           wintypes.DWORD, ctypes.c_size_t]
        kernel32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]

        access = 0x0002 | 0x0004  # FILE_MAP_WRITE | FILE_MAP_READ
        self.mapping = kernel32.OpenFileMappingW(access, False, f"duckstation_{pid}")
        if not self.mapping:
            raise RequestFailedError("shared memory is not exported")
        self.view = kernel32.MapViewOfFile(self.mapping, access, 0, 0, RAM_SIZE)
        if not self.view:
            kernel32.CloseHandle(self.mapping)
            raise RequestFailedError("could not map shared memory")
        # Our handle keeps the memory around after DuckStation exits, so watch the process too.
        self.process = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION

    def alive(self) -> bool:
        from ctypes import wintypes
        code = wintypes.DWORD()
        return bool(self.kernel32.GetExitCodeProcess(self.process, self.ctypes.byref(code))) and code.value == 259

    def read(self, address: int, size: int) -> bytes:
        return self.ctypes.string_at(self.view + address, size)

    def write(self, address: int, data: bytes) -> None:
        self.ctypes.memmove(self.view + address, data, len(data))

    def close(self) -> None:
        self.kernel32.UnmapViewOfFile(self.view)
        self.kernel32.CloseHandle(self.mapping)
        self.kernel32.CloseHandle(self.process)


class _PosixMemory:
    def __init__(self, pid: int):
        self.pid = pid
        try:
            with open(f"/dev/shm/duckstation_{pid}", "r+b") as file:
                self.map = mmap.mmap(file.fileno(), RAM_SIZE)
        except (OSError, ValueError) as error:
            raise RequestFailedError("shared memory is not exported") from error

    def alive(self) -> bool:
        return os.path.exists(f"/dev/shm/duckstation_{self.pid}") and os.path.exists(f"/proc/{self.pid}")

    def read(self, address: int, size: int) -> bytes:
        return self.map[address:address + size]

    def write(self, address: int, data: bytes) -> None:
        self.map[address:address + len(data)] = data

    def close(self) -> None:
        self.map.close()


def open_instances():
    """Yields a memory object for every DuckStation instance that exports its memory."""
    cls = _WindowsMemory if sys.platform == "win32" else _PosixMemory
    for pid in _process_ids():
        try:
            yield cls(pid)
        except RequestFailedError:
            continue


def _check(memory, address: int, size: int) -> None:
    if memory is None or not memory.alive():
        raise RequestFailedError("DuckStation is not connected")
    if address < 0 or address + size > RAM_SIZE:
        raise RequestFailedError(f"address {address:#x} is outside PlayStation RAM")


async def read(memory, requests) -> list:
    """requests: (address, size, domain) tuples."""
    result = []
    for address, size, _ in requests:
        _check(memory, address, size)
        result.append(memory.read(address, size))
    return result


async def write(memory, writes) -> None:
    """writes: (address, bytes, domain) tuples."""
    for address, data, _ in writes:
        data = bytes(data)
        _check(memory, address, len(data))
        memory.write(address, data)


def enable_shared_memory(settings_file: str) -> bool:
    """Turns on ExportSharedMemory in DuckStation's settings.ini. Returns True if the file was changed."""
    with open(settings_file, encoding="utf-8", newline="") as file:
        text = file.read()
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(newline)
    section, header = "", None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("["):
            section = stripped
            if section == "[Hacks]":
                header = index
        elif section == "[Hacks]" and stripped.partition("=")[0].strip() == "ExportSharedMemory":
            if stripped.partition("=")[2].strip().lower() == "true":
                return False
            lines[index] = "ExportSharedMemory = true"
            break
    else:
        if header is None:
            lines += ["[Hacks]", "ExportSharedMemory = true", ""]
        else:
            lines.insert(header + 1, "ExportSharedMemory = true")
    with open(settings_file, "w", encoding="utf-8", newline="") as file:
        file.write(newline.join(lines))
    return True


def find_settings_file(executable: str) -> str:
    """Returns the settings.ini DuckStation will use, or an empty string if it has none yet."""
    folder = os.path.dirname(os.path.abspath(executable))
    candidates = [os.path.join(folder, "settings.ini")]  # portable install
    if not os.path.exists(os.path.join(folder, "portable.txt")):
        if sys.platform == "win32":
            candidates.append(os.path.expanduser("~/Documents/DuckStation/settings.ini"))
            candidates.append(os.path.join(os.environ.get("LOCALAPPDATA", ""), "DuckStation", "settings.ini"))
        else:
            data = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.local/share")
            candidates.append(os.path.join(data, "duckstation", "settings.ini"))
    return next((path for path in candidates if os.path.isfile(path)), "")


def launch(executable: str, cue_file: str) -> None:
    if not is_running():
        settings_file = find_settings_file(executable)
        if not settings_file:
            logger.info("DuckStation has no settings yet. Finish its first-run setup, close it, "
                        "then open your .apmmx4 again.")
        elif enable_shared_memory(settings_file):
            logger.info(f"Turned on ExportSharedMemory in {settings_file}")
    else:
        logger.info("DuckStation is already running. If the client cannot find it, close it and try again.")
    subprocess.Popen([executable, "--", cue_file], cwd=os.path.dirname(os.path.abspath(executable)),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
