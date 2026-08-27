from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import ctypes, hashlib, json, os, signal, socket, struct, subprocess, threading, time, urllib.request, zipfile
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Callable
from ..identity import environment_value, local_data_directory
from ..stitcher import CancellationToken, OperationCancelled
from .models import OnlineError, OnlineErrorCode


@dataclass(frozen=True)
class Asset:
    filename: str; url: str; sha256: str; size: int
@dataclass(frozen=True)
class OnlineManifest:
    format_version: int; suwayomi_version: str; suwayomi: Asset; jre_vendor: str; jre_version: str; jre: Asset; extension_store: "ExtensionStore"


@dataclass(frozen=True)
class ExtensionStore:
    name: str
    index_url: str
    is_legacy: bool
    signing_key: str

ONLINE_MANIFEST = OnlineManifest(1, "v2.3.2243", Asset("Suwayomi-Server-v2.3.2243.jar", "https://github.com/Suwayomi/Suwayomi-Server/releases/download/v2.3.2243/Suwayomi-Server-v2.3.2243.jar", "821141b32e170d4a02d3cbdfed577ed8f07bd22383ff5f4132ebb5ae40e98dd5", 174_128_768), "Eclipse Temurin", "21.0.12.1+1", Asset("OpenJDK21U-jre_x64_windows_hotspot_21.0.12.1_1.zip", "https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.12.1%2B1/OpenJDK21U-jre_x64_windows_hotspot_21.0.12.1_1.zip", "d35f31e712f0fcf6ac5a093edc90204fbff22f720ba3950bd09d331d5e621636", 48_999_141), ExtensionStore("Keiyoushi", "https://github.com/keiyoushi/extensions/raw/repo/index.pb", False, "9add655a78e96c4ec7a53ef89dccb557cb5d767489fac5e785d671a5a75d4da2"))

class OnlineEngineError(OnlineError): pass
class LifecycleState(StrEnum):
    STOPPED = "STOPPED"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    FAILED = "FAILED"


def _windows_process_identity(pid: int) -> tuple[str, tuple[str, ...]] | None:
    """Return executable and argv without starting a helper process."""
    if os.name != "nt":
        return None
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel32.LocalFree.restype = wintypes.HLOCAL
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        executable_size = wintypes.DWORD(32768)
        executable_buffer = ctypes.create_unicode_buffer(executable_size.value)
        kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        if not kernel32.QueryFullProcessImageNameW(handle, 0, executable_buffer, ctypes.byref(executable_size)):
            return None

        needed = wintypes.ULONG()
        ntdll.NtQueryInformationProcess.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
        ntdll.NtQueryInformationProcess.restype = wintypes.LONG
        ntdll.NtQueryInformationProcess(handle, 60, None, 0, ctypes.byref(needed))  # ProcessCommandLineInformation
        if not needed.value:
            return None
        raw = ctypes.create_string_buffer(needed.value)
        if ntdll.NtQueryInformationProcess(handle, 60, raw, needed, ctypes.byref(needed)) < 0:
            return None

        class UnicodeString(ctypes.Structure):
            _fields_ = [("length", wintypes.USHORT), ("maximum_length", wintypes.USHORT), ("buffer", wintypes.LPWSTR)]

        command_value = UnicodeString.from_buffer(raw)
        command = ctypes.wstring_at(command_value.buffer, command_value.length // 2)
        count = ctypes.c_int()
        shell32.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
        shell32.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
        argv = shell32.CommandLineToArgvW(command, ctypes.byref(count))
        if not argv:
            return None
        try:
            arguments = tuple(argv[index] for index in range(count.value))
        finally:
            kernel32.LocalFree(argv)
        return executable_buffer.value, arguments
    finally:
        kernel32.CloseHandle(handle)


def _windows_tcp_listeners() -> tuple[tuple[int, str, int], ...]:
    """Enumerate IPv4 listeners as (pid, address, port) through IP Helper."""
    if os.name != "nt":
        return ()
    from ctypes import wintypes

    class TcpRowOwnerPid(ctypes.Structure):
        _fields_ = [
            ("state", wintypes.DWORD), ("local_address", wintypes.DWORD), ("local_port", wintypes.DWORD),
            ("remote_address", wintypes.DWORD), ("remote_port", wintypes.DWORD), ("pid", wintypes.DWORD),
        ]

    iphlpapi = ctypes.WinDLL("iphlpapi", use_last_error=True)
    size = wintypes.ULONG()
    iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), False, socket.AF_INET, 3, 0)  # TCP_TABLE_OWNER_PID_LISTENER
    if not size.value:
        return ()
    raw = ctypes.create_string_buffer(size.value)
    if iphlpapi.GetExtendedTcpTable(raw, ctypes.byref(size), False, socket.AF_INET, 3, 0) != 0:
        return ()
    count = ctypes.cast(raw, ctypes.POINTER(wintypes.DWORD)).contents.value
    rows = (TcpRowOwnerPid * count).from_address(ctypes.addressof(raw) + ctypes.sizeof(wintypes.DWORD))
    return tuple(
        (int(row.pid), socket.inet_ntoa(struct.pack("<L", row.local_address)), socket.ntohs(row.local_port & 0xFFFF))
        for row in rows
    )


def online_home() -> Path: return Path(environment_value("ONLINE_HOME") or (local_data_directory() / "online"))
def _valid(path: Path, asset: Asset) -> bool:
    if not path.is_file() or path.stat().st_size != asset.size: return False
    digest=hashlib.sha256();
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b""): digest.update(chunk)
    return digest.hexdigest() == asset.sha256
def _download(asset: Asset, target: Path, cancel: CancellationToken | None = None, progress: Callable[[int, int, str], None] | None = None) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    if _valid(target, asset): return target
    part=target.with_suffix(target.suffix+".part"); part.unlink(missing_ok=True)
    try:
        downloaded = 0
        with urllib.request.urlopen(urllib.request.Request(asset.url,headers={"User-Agent":"LobiStitch/0.9A"}),timeout=30) as remote, part.open("wb") as out:
            while chunk:=remote.read(1024*1024):
                if cancel:
                    cancel.raise_if_cancelled()
                out.write(chunk)
                downloaded += len(chunk)
                if progress: progress(downloaded, asset.size, asset.filename)
        if not _valid(part,asset): raise OnlineEngineError(OnlineErrorCode.ENGINE_INCOMPATIBLE,"Arquivo do motor não passou na validação.")
        os.replace(part,target); return target
    except Exception: part.unlink(missing_ok=True); raise

class OnlineEngineManager:
    def __init__(self, root: Path | None = None, manifest: OnlineManifest = ONLINE_MANIFEST) -> None:
        self.root=root or online_home(); self.manifest=manifest; self.process: subprocess.Popen[str] | None=None; self.port: int|None=None; self._log_stream=None; self._lifecycle_lock=threading.RLock(); self.state=LifecycleState.STOPPED; self._owns_process=False
    @property
    def jar(self)->Path:return self.root/"engine"/self.manifest.suwayomi.filename
    @property
    def java(self)->Path:
        return next(iter((self.root/"jre").glob("**/java.exe")), self.root/"jre"/"bin"/"java.exe")
    @property
    def is_installed(self) -> bool:
        return _valid(self.jar, self.manifest.suwayomi) and self.java.is_file()
    @property
    def install_size(self) -> int: return self.manifest.suwayomi.size + self.manifest.jre.size
    @property
    def lifecycle_log(self) -> Path: return self.root / "logs" / "lifecycle.jsonl"
    @property
    def runtime_state_path(self) -> Path: return self.root / "runtime.json"
    @property
    def data_dir(self) -> Path: return self.root / "data"
    def _record(self, event: str, **fields: object) -> None:
        self.lifecycle_log.parent.mkdir(parents=True, exist_ok=True)
        payload = {"timestamp": datetime.now(timezone.utc).isoformat(), "event": event, "state": self.state, **fields}
        with self.lifecycle_log.open("a", encoding="utf8") as stream: stream.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
    def record_ui_event(self, event: str, **fields: object) -> None:
        """Append a support-only UI correlation event without changing lifecycle."""
        self._record(f"ui_{event}", **fields)
    def _log_tail(self, lines: int = 20) -> list[str]:
        path = self.root / "logs" / "server.out"
        if not path.is_file(): return []
        return path.read_text(encoding="utf8", errors="replace").splitlines()[-lines:]
    def _runtime_state(self) -> dict[str, object] | None:
        try:
            value=json.loads(self.runtime_state_path.read_text(encoding="utf8"))
            return value if isinstance(value, dict) else None
        except (OSError, ValueError): return None
    def _write_runtime_state(self, pid: int, port: int, data: Path, state: LifecycleState = LifecycleState.STARTING) -> None:
        self.runtime_state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary=self.runtime_state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"pid":pid,"port":port,"data_dir":str(data),"jar":str(self.jar),"java":str(self.java),"state":state}, sort_keys=True),encoding="utf8")
        os.replace(temporary,self.runtime_state_path)
        self._record("runtime_written", pid=pid, port=port, data_dir=str(data), runtime_state=state)
    def _clear_runtime_state(self, expected_pid: int | None = None) -> None:
        runtime = self._runtime_state()
        if expected_pid is not None and runtime and runtime.get("pid") != expected_pid:
            self._record("runtime_preserved_for_other_pid", expected_pid=expected_pid, actual_pid=runtime.get("pid"))
            return
        self.runtime_state_path.unlink(missing_ok=True)
        self._record("runtime_removed", pid=expected_pid)
    @staticmethod
    def _pid_alive(pid: object) -> bool:
        if not isinstance(pid, int) or pid <= 0: return False
        if os.name == "nt":
            from ctypes import wintypes
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            kernel32.GetExitCodeProcess.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle: return False
            try:
                exit_code = wintypes.DWORD()
                return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))) and exit_code.value == 259  # STILL_ACTIVE
            finally: kernel32.CloseHandle(handle)
        try: os.kill(pid, 0); return True
        except OSError: return False
    @staticmethod
    def _ready_at(port: object) -> bool:
        if not isinstance(port, int) or not 0 < port < 65536: return False
        try:
            request=urllib.request.Request(f'http://127.0.0.1:{port}/api/graphql',data=b'{"query":"query { __typename }"}',headers={'Content-Type':'application/json'})
            return json.loads(urllib.request.urlopen(request,timeout=2).read()).get("data",{}).get("__typename") == "Query"
        except Exception: return False
    @staticmethod
    def _same_path(first: object, second: Path) -> bool:
        if not isinstance(first, str): return False
        return os.path.normcase(os.path.abspath(first)) == os.path.normcase(os.path.abspath(second))
    def _process_matches_owned_runtime(self, pid: object) -> bool:
        if not isinstance(pid, int): return False
        identity = _windows_process_identity(pid)
        if identity is None: return os.name != "nt"
        executable, arguments = identity
        if not self._same_path(executable, self.java): return False
        expected_root = f"-Dsuwayomi.tachidesk.config.server.rootDir={self.data_dir}"
        if not any(argument.casefold() == expected_root.casefold() for argument in arguments): return False
        try: jar_index = arguments.index("-jar")
        except ValueError: return False
        return jar_index + 1 < len(arguments) and self._same_path(arguments[jar_index + 1], self.jar)
    def _adopt_runtime(self, pid: int, port: int, event: str) -> bool:
        self.port=port; self.state=LifecycleState.RUNNING; self._owns_process=False
        self._write_runtime_state(pid, port, self.data_dir, LifecycleState.RUNNING)
        self._record(event, pid=pid, port=port, data_dir=str(self.data_dir)); return True
    def _reuse_running_instance(self, deadline: float | None = None, cancel: CancellationToken | None = None) -> bool:
        runtime=self._runtime_state()
        if not runtime: return False
        if runtime.get("data_dir") != str(self.data_dir) or runtime.get("jar") != str(self.jar): self._record("runtime_metadata_mismatch", pid=runtime.get("pid")); self._clear_runtime_state(); return False
        if not self._pid_alive(runtime.get("pid")): self._record("stale_runtime_pid", pid=runtime.get("pid")); self._clear_runtime_state(); return False
        if not self._process_matches_owned_runtime(runtime.get("pid")):
            self._record("runtime_process_mismatch", pid=runtime.get("pid"), port=runtime.get("port")); self._clear_runtime_state(); return False
        while not self._ready_at(runtime.get("port")):
            if deadline is None:
                self._record("runtime_not_ready", pid=runtime.get("pid"), port=runtime.get("port")); return False
            if cancel: cancel.raise_if_cancelled()
            if not self._pid_alive(runtime.get("pid")):
                self._record("runtime_process_exited", pid=runtime.get("pid"), port=runtime.get("port")); self._clear_runtime_state(); return False
            if time.monotonic() >= deadline:
                raise OnlineEngineError(OnlineErrorCode.ENGINE_TIMEOUT,"Outra inicialização do componente local não terminou a tempo.")
            threading.Event().wait(min(.2, max(0.0, deadline - time.monotonic())))
        return self._adopt_runtime(int(runtime["pid"]), int(runtime["port"]), "reused_running")
    def _recover_untracked_running_instance(self) -> bool:
        candidates = []
        for pid, address, port in _windows_tcp_listeners():
            if address != "127.0.0.1" or not self._process_matches_owned_runtime(pid): continue
            if self._ready_at(port): candidates.append((pid, port))
        if not candidates:
            self._record("runtime_missing_no_owned_process")
            return False
        pid, port = sorted(candidates)[0]
        return self._adopt_runtime(pid, port, "recovered_owned_runtime")
    @contextmanager
    def _startup_guard(self, timeout: float):
        if os.name != "nt":
            with self._lifecycle_lock: yield
            return
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
        kernel32.ReleaseMutex.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        digest=hashlib.sha256(os.path.normcase(os.path.abspath(self.data_dir)).encode("utf8")).hexdigest()
        handle=kernel32.CreateMutexW(None, False, f"Local\\LobiStitch-Online-{digest}")
        if not handle: raise OnlineEngineError(OnlineErrorCode.ENGINE_START_FAILED,"Não foi possível serializar a inicialização do componente local.")
        self._record("startup_lock_waiting", lock_id=digest)
        try:
            result=kernel32.WaitForSingleObject(handle, max(1, round(timeout * 1000)))
            if result not in (0, 0x80):
                if result == 0x102: raise OnlineEngineError(OnlineErrorCode.ENGINE_TIMEOUT,"Outra inicialização do componente local não terminou a tempo.")
                raise OnlineEngineError(OnlineErrorCode.ENGINE_START_FAILED,"Falha ao serializar a inicialização do componente local.")
            self._record("startup_lock_acquired", lock_id=digest, abandoned=result == 0x80)
            try: yield
            finally:
                kernel32.ReleaseMutex(handle)
                self._record("startup_lock_released", lock_id=digest)
        finally: kernel32.CloseHandle(handle)
    def ensure_installed(self,cancel:CancellationToken|None=None, progress:Callable[[int, int, str], None]|None=None)->None:
        _download(self.manifest.suwayomi,self.jar,cancel,progress); archive=self.root/"engine"/self.manifest.jre.filename; _download(self.manifest.jre,archive,cancel,progress)
        if not self.java.is_file():
            if progress: progress(self.install_size, self.install_size, "Preparando o componente local")
            with zipfile.ZipFile(archive) as z: z.extractall(self.root/"jre")
        if not self.java.is_file(): raise OnlineEngineError(OnlineErrorCode.ENGINE_NOT_INSTALLED,"JRE privado não foi instalado.")
    def _port(self)->int:
        with socket.socket() as s: s.bind(("127.0.0.1",0)); return int(s.getsockname()[1])
    def start(self, timeout:float=90, cancel:CancellationToken|None=None, progress:Callable[[int, str], None]|None=None)->None:
        with self._lifecycle_lock:
            deadline=time.monotonic()+timeout
            with self._startup_guard(timeout):
                if self.state is LifecycleState.RUNNING and self._ready_at(self.port): return
                if self._reuse_running_instance(deadline, cancel) or self._recover_untracked_running_instance():
                    if progress: progress(100, "Importação online pronta")
                    return
                if not self.is_installed: self.ensure_installed(cancel)
                self._stop_locked(); self.state=LifecycleState.STARTING; self.port=self._port(); data=self.data_dir; data.mkdir(parents=True,exist_ok=True); (self.root / "downloads").mkdir(parents=True,exist_ok=True)
                store = self.manifest.extension_store
                config='\n'.join((f'server.ip = "127.0.0.1"',f'server.port = {self.port}','server.webUIEnabled = false','server.initialOpenInBrowserEnabled = false','server.systemTrayEnabled = false','server.kcefEnabled = false','server.downloadAsCbz = false',f'server.downloadsPath = "{(self.root/"downloads").as_posix()}"',f'server.extensionStores = ["{store.index_url}"]'))
                (data/'server.conf').write_text(config,encoding='utf8'); log=self.root/'logs';log.mkdir(parents=True,exist_ok=True)
                self._log_stream = (log / 'server.out').open('a', encoding='utf8')
                creationflags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
                command=[str(self.java),f'-Dsuwayomi.tachidesk.config.server.rootDir={data}','-jar',str(self.jar)]
                self.process=subprocess.Popen(command,stdout=self._log_stream,stderr=subprocess.STDOUT,creationflags=creationflags)
                self._owns_process=True
                if isinstance(getattr(self.process, "pid", None), int): self._write_runtime_state(self.process.pid, self.port, data)
                self._record("spawned", pid=getattr(self.process, "pid", None), port=self.port, executable=str(self.java), command=command, data_dir=str(data))
                try:
                    while time.monotonic()<deadline:
                        if cancel: cancel.raise_if_cancelled()
                        exit_code=self.process.poll()
                        if exit_code is not None:
                            detail=json.dumps({"pid": getattr(self.process, "pid", None), "port": self.port, "exit_code": exit_code, "log_tail": self._log_tail()}, ensure_ascii=False)
                            self.state=LifecycleState.FAILED; self._record("exited_during_start", pid=getattr(self.process, "pid", None), port=self.port, exit_code=exit_code, log_tail=self._log_tail())
                            raise OnlineEngineError(OnlineErrorCode.ENGINE_START_FAILED,"Suwayomi encerrou durante a inicialização.",detail=detail)
                        try:
                            request=urllib.request.Request(f'http://127.0.0.1:{self.port}/api/graphql',data=b'{"query":"query { __typename }"}',headers={'Content-Type':'application/json'})
                            if json.loads(urllib.request.urlopen(request,timeout=2).read())["data"]["__typename"]=='Query':
                                self.state=LifecycleState.RUNNING
                                if isinstance(getattr(self.process, "pid", None), int): self._write_runtime_state(self.process.pid, self.port, data, LifecycleState.RUNNING)
                                self._record("ready", pid=getattr(self.process, "pid", None), port=self.port, data_dir=str(data))
                                if progress: progress(100, "Importação online pronta")
                                return
                        except Exception: threading.Event().wait(.5)
                except Exception as error:
                    if self.state is not LifecycleState.FAILED: self.state=LifecycleState.FAILED; self._record("start_failed", error_type=type(error).__name__, message=str(error), pid=self.process.pid if self.process else None, port=self.port, log_tail=self._log_tail())
                    self._stop_locked()
                    raise
                self._stop_locked(); raise OnlineEngineError(OnlineErrorCode.ENGINE_TIMEOUT,"Suwayomi não respondeu a GraphQL a tempo.")
    def stop(self)->None:
        with self._lifecycle_lock:
            with self._startup_guard(90): self._stop_locked()
    def _stop_locked(self)->None:
        process = self.process
        if process: self.state=LifecycleState.STOPPING; self._record("stop_requested", pid=getattr(process, "pid", None), port=self.port)
        if process and self._owns_process and process.poll() is None:
            try:
                if os.name == 'nt': process.send_signal(signal.CTRL_BREAK_EVENT)
                else: process.terminate()
            except (OSError, ValueError): process.terminate()
        if process and self._owns_process:
            try: process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill(); process.wait(10)
        if process and self._owns_process: self._clear_runtime_state(getattr(process, "pid", None))
        self.process=None; self.port=None; self._owns_process=False
        if self._log_stream:
            self._log_stream.close(); self._log_stream=None
        self.state=LifecycleState.STOPPED
        if process: self._record("stopped", pid=getattr(process, "pid", None), exit_code=process.poll())
