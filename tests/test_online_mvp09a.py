import hashlib
import os
from pathlib import Path
import threading
import pytest
from PIL import Image

from lobistitch.online.adapter import SuwayomiAdapter
from lobistitch.online.engine import Asset, ONLINE_MANIFEST, OnlineEngineManager, _download
from lobistitch.online.library import PinnedLibrary
from lobistitch.online.models import OnlineChapter, OnlineError, OnlineErrorCode, OnlineTitle
from lobistitch.stitcher import CancellationToken, OperationCancelled


def test_first_use_download_honors_the_shared_cancellation_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = b"engine-bytes"
    asset = Asset("engine.bin", "https://example.invalid/engine.bin", hashlib.sha256(data).hexdigest(), len(data))

    class Response:
        remaining = data
        def __enter__(self): return self
        def __exit__(self, *_args): return False
        def read(self, _size: int) -> bytes:
            chunk, self.remaining = self.remaining, b""
            return chunk

    monkeypatch.setattr("lobistitch.online.engine.urllib.request.urlopen", lambda *_args, **_kwargs: Response())
    cancellation = CancellationToken()
    cancellation.cancel()

    with pytest.raises(OperationCancelled, match="cancelada"):
        _download(asset, tmp_path / asset.filename, cancellation)

    assert not (tmp_path / asset.filename).exists()
    assert not (tmp_path / f"{asset.filename}.part").exists()

def test_online_manifest_is_fully_pinned() -> None:
    assert ONLINE_MANIFEST.suwayomi_version == 'v2.3.2243'
    for asset in (ONLINE_MANIFEST.suwayomi, ONLINE_MANIFEST.jre): assert len(asset.sha256)==64 and asset.size>0 and '/download/' in asset.url
    assert ONLINE_MANIFEST.extension_store.name == "Keiyoushi"
    assert ONLINE_MANIFEST.extension_store.index_url == "https://github.com/keiyoushi/extensions/raw/repo/index.pb"
    assert not ONLINE_MANIFEST.extension_store.is_legacy
    assert len(ONLINE_MANIFEST.extension_store.signing_key) == 64
def test_pins_survive_reopen_and_same_titles_from_sources_do_not_collide(tmp_path:Path)->None:
    first=OnlineTitle('a','1','Mesmo','https://a/title'); second=OnlineTitle('b','1','Mesmo','https://b/title'); db=PinnedLibrary(tmp_path/'state'/'pins.json'); db.pin(first);db.pin(second)
    assert PinnedLibrary(db.path).list()==(first,second)
    db.unpin(first);assert PinnedLibrary(db.path).list()==(second,)
def test_online_root_is_overrideable(monkeypatch,tmp_path:Path)->None:
    monkeypatch.setenv('LOBISTITCH_ONLINE_HOME',str(tmp_path/'ç espaço')); manager=OnlineEngineManager(); assert manager.root==tmp_path/'ç espaço'; assert 'Suwayomi-Server-v2.3.2243.jar' in str(manager.jar)


def test_pid_alive_uses_a_windows_process_handle_instead_of_signalling() -> None:
    assert OnlineEngineManager._pid_alive(os.getpid())


def test_engine_stop_clears_the_managed_process_and_port_for_three_reopen_cycles(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    class Process:
        def __init__(self, *_args, **_kwargs): self.stopped = False
        def poll(self): return 0 if self.stopped else None
        def send_signal(self, _signal): self.stopped = True
        def terminate(self): self.stopped = True
        def wait(self, _timeout): self.stopped = True; return 0
        def kill(self): self.stopped = True

    class Response:
        def read(self): return b'{"data":{"__typename":"Query"}}'
        def __enter__(self): return self
        def __exit__(self, *_args): return False

    manager = OnlineEngineManager(root=tmp_path / "isolated")
    monkeypatch.setattr(OnlineEngineManager, "is_installed", property(lambda _self: True))
    monkeypatch.setattr("lobistitch.online.engine.subprocess.Popen", Process)
    monkeypatch.setattr("lobistitch.online.engine.urllib.request.urlopen", lambda *_args, **_kwargs: Response())
    for _cycle in range(3):
        manager.start(timeout=1)
        assert manager.process is not None and manager.port is not None
        manager.stop()
        assert manager.process is None and manager.port is None


def test_second_manager_reuses_a_healthy_owned_runtime_without_spawning(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    root = tmp_path / "isolated"; manager = OnlineEngineManager(root=root)
    manager.runtime_state_path.parent.mkdir(parents=True)
    manager.runtime_state_path.write_text('{"pid": 41, "port": 4242, "data_dir": "' + str(root / "data").replace('\\', '\\\\') + '", "jar": "' + str(manager.jar).replace('\\', '\\\\') + '"}', encoding="utf8")
    monkeypatch.setattr(OnlineEngineManager, "_pid_alive", staticmethod(lambda pid: pid == 41))
    monkeypatch.setattr(OnlineEngineManager, "_process_matches_owned_runtime", lambda _self, pid: pid == 41)
    monkeypatch.setattr(OnlineEngineManager, "_ready_at", staticmethod(lambda port: port == 4242))
    monkeypatch.setattr("lobistitch.online.engine.subprocess.Popen", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("não deve iniciar outra instância")))
    manager.start()
    assert manager.port == 4242 and manager.state.value == "RUNNING" and manager.process is None


def test_stale_runtime_pid_is_removed_before_a_new_start(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    manager = OnlineEngineManager(root=tmp_path / "isolated")
    manager.runtime_state_path.parent.mkdir(parents=True); manager.runtime_state_path.write_text('{"pid": 99, "port": 4242, "data_dir": "wrong"}', encoding="utf8")
    assert not manager._reuse_running_instance()
    assert not manager.runtime_state_path.exists()


def test_missing_runtime_recovers_strictly_matched_private_engine_without_spawning(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    root = tmp_path / "isolated"; manager = OnlineEngineManager(root=root)
    monkeypatch.setattr("lobistitch.online.engine._windows_tcp_listeners", lambda: ((21052, "127.0.0.1", 57871),))
    monkeypatch.setattr(OnlineEngineManager, "_process_matches_owned_runtime", lambda _self, pid: pid == 21052)
    monkeypatch.setattr(OnlineEngineManager, "_ready_at", staticmethod(lambda port: port == 57871))
    monkeypatch.setattr("lobistitch.online.engine.subprocess.Popen", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("não deve iniciar outra instância")))

    manager.start(timeout=1)

    runtime = manager._runtime_state()
    assert manager.process is None and manager.port == 57871 and manager.state.value == "RUNNING"
    assert runtime is not None and runtime["pid"] == 21052 and runtime["port"] == 57871 and runtime["state"] == "RUNNING"


def test_concurrent_start_requests_for_same_data_dir_create_only_one_process(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    root = tmp_path / "isolated"
    managers = (OnlineEngineManager(root=root), OnlineEngineManager(root=root))
    popen_called = threading.Event(); second_attempted = threading.Event(); allow_ready = threading.Event()
    popen_calls: list[object] = []

    class Process:
        pid = 5001
        def __init__(self, *_args, **_kwargs): popen_calls.append(self); popen_called.set(); self.stopped = False
        def poll(self): return 0 if self.stopped else None
        def send_signal(self, _signal): self.stopped = True
        def terminate(self): self.stopped = True
        def wait(self, _timeout): self.stopped = True; return 0
        def kill(self): self.stopped = True

    class Response:
        def read(self): allow_ready.wait(2); return b'{"data":{"__typename":"Query"}}'
        def __enter__(self): return self
        def __exit__(self, *_args): return False

    monkeypatch.setattr(OnlineEngineManager, "is_installed", property(lambda _self: True))
    monkeypatch.setattr(OnlineEngineManager, "_pid_alive", staticmethod(lambda pid: pid == 5001))
    monkeypatch.setattr(OnlineEngineManager, "_process_matches_owned_runtime", lambda _self, pid: pid == 5001)
    monkeypatch.setattr(OnlineEngineManager, "_ready_at", staticmethod(lambda port: allow_ready.is_set() and isinstance(port, int)))
    monkeypatch.setattr("lobistitch.online.engine.subprocess.Popen", Process)
    monkeypatch.setattr("lobistitch.online.engine.urllib.request.urlopen", lambda *_args, **_kwargs: Response())
    errors: list[Exception] = []

    def start_first() -> None:
        try: managers[0].start(timeout=3)
        except Exception as error: errors.append(error)
    first = threading.Thread(target=start_first)
    def start_second() -> None:
        second_attempted.set()
        try: managers[1].start(timeout=3)
        except Exception as error: errors.append(error)
    second = threading.Thread(target=start_second)
    first.start(); assert popen_called.wait(2)
    second.start(); assert second_attempted.wait(1); allow_ready.set()
    first.join(3); second.join(3)

    assert not first.is_alive() and not second.is_alive() and not errors
    assert len(popen_calls) == 1
    assert managers[0].port == managers[1].port
    runtime = managers[0]._runtime_state()
    assert runtime is not None and runtime["pid"] == 5001 and runtime["state"] == "RUNNING"
    owner = next(manager for manager in managers if manager.process is not None)
    owner.stop()


def test_adapter_is_opt_in_and_source_node_is_required(tmp_path: Path) -> None:
    manager = OnlineEngineManager(root=tmp_path / "isolated")
    adapter = SuwayomiAdapter(manager)
    assert manager.process is None
    source = adapter.source_for_extension({"pkgName": "test", "source": {"nodes": [{"id": "123", "name": "Test", "lang": "en"}, {"id": "456", "name": "Teste", "lang": "pt-BR"}]}})
    assert source["id"] == "456"
    with pytest.raises(OnlineError) as caught:
        adapter.source_for_extension({"pkgName": "without-source", "source": {"nodes": []}})
    assert caught.value.code is OnlineErrorCode.SOURCE_UNAVAILABLE


@pytest.mark.parametrize(("method", "patch", "installed"), [
    ("install_extension", {"install": True}, True),
    ("update_extension", {"update": True}, True),
    ("uninstall_extension", {"uninstall": True}, False),
])
def test_extension_store_actions_use_official_update_extension(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, method: str, patch: dict[str, bool], installed: bool,
) -> None:
    manager = OnlineEngineManager(root=tmp_path); manager.port = 4242
    adapter = SuwayomiAdapter(manager)
    extension = {"pkgName": "store.pkg", "versionName": "1", "isInstalled": installed, "source": {"nodes": []}}
    calls: list[tuple[str, dict[str, object] | None]] = []
    def fake_execute(query: str, variables=None):
        calls.append((query, variables))
        if "FetchExtensionsInput" in query:
            return {"fetchExtensions": {"extensions": [{**extension, "isInstalled": False}]}}
        if "UpdateExtensionInput" in query:
            return {"updateExtension": {"extension": extension}}
        return {"extensions": {"nodes": [extension]}}
    monkeypatch.setattr(adapter, "_execute", fake_execute)
    assert getattr(adapter, method)("store.pkg")["isInstalled"] is installed
    mutation = next(variables for query, variables in calls if "UpdateExtensionInput" in query)
    assert mutation == {"input": {"id": "store.pkg", "patch": patch}}


def test_extension_store_rejects_missing_package_and_unconfirmed_install(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    manager = OnlineEngineManager(root=tmp_path); manager.port = 4242
    adapter = SuwayomiAdapter(manager)
    monkeypatch.setattr(adapter, "_execute", lambda query, variables=None: {"fetchExtensions": {"extensions": []}} if "FetchExtensionsInput" in query else {"extensions": {"nodes": []}})
    with pytest.raises(OnlineError) as missing:
        adapter.install_extension("missing.pkg")
    assert missing.value.code is OnlineErrorCode.EXTENSION_NOT_INSTALLED
    extension = {"pkgName": "store.pkg", "isInstalled": False, "source": {"nodes": []}}
    def unconfirmed(query: str, variables=None):
        if "FetchExtensionsInput" in query: return {"fetchExtensions": {"extensions": [extension]}}
        if "UpdateExtensionInput" in query: return {"updateExtension": {"extension": extension}}
        return {"extensions": {"nodes": [extension]}}
    monkeypatch.setattr(adapter, "_execute", unconfirmed)
    with pytest.raises(OnlineError) as uninstalled:
        adapter.install_extension("store.pkg")
    assert uninstalled.value.code is OnlineErrorCode.EXTENSION_NOT_INSTALLED


def test_graphql_error_is_translated_for_the_adapter(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    class Response:
        def read(self) -> bytes: return b'{"errors":[{"message":"store unavailable"}]}'
        def __enter__(self): return self
        def __exit__(self, *_args): return False
    manager = OnlineEngineManager(root=tmp_path); manager.port = 4242
    monkeypatch.setattr("urllib.request.urlopen", lambda *_args, **_kwargs: Response())
    with pytest.raises(OnlineError) as caught:
        SuwayomiAdapter(manager)._execute("query { __typename }")
    assert caught.value.code is OnlineErrorCode.STORE_UNAVAILABLE


def test_search_sends_source_long_string_and_download_cancel_dequeues(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    manager = OnlineEngineManager(root=tmp_path); manager.port = 4242
    adapter = SuwayomiAdapter(manager)
    calls: list[tuple[str, dict | None]] = []
    def fake_execute(query: str, variables=None):
        calls.append((query, variables))
        if "FetchSourceMangaInput" in query: return {"fetchSourceManga": {"mangas": []}}
        return {"dequeueChapterDownload": {"downloadStatus": {"__typename": "DownloadStatus"}}}
    monkeypatch.setattr(adapter, "_execute", fake_execute)
    assert adapter.search("2655149515337070132", "teste") == ()
    search_variables = calls[-1][1]
    assert search_variables == {"input": {"source": "2655149515337070132", "type": "SEARCH", "page": 1, "query": "teste"}}
    assert "thumbnailUrl thumbnailUrlLastFetched" in calls[-1][0]
    chapter = OnlineChapter("7", "36", "Capítulo")
    monkeypatch.setattr(adapter, "_chapter_by_id", lambda _id: chapter)
    monkeypatch.setattr(adapter, "_download_status", lambda _id: {"state": "QUEUED", "progress": 0})
    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    token = CancellationToken()
    with pytest.raises(OnlineError) as cancelled:
        adapter.download_chapter(chapter, cancellation=token, progress=lambda *_args: token.cancel())
    assert cancelled.value.code is OnlineErrorCode.DOWNLOAD_CANCELLED
    assert any("DequeueChapterDownloadInput" in query for query, _ in calls)
    assert adapter.last_download_metrics["enqueue_seconds"] >= 0
    assert adapter.last_download_metrics["total_seconds"] >= adapter.last_download_metrics["enqueue_seconds"]


def test_download_metrics_separate_native_wait_and_staging(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    manager = OnlineEngineManager(root=tmp_path); manager.port = 4242
    adapter = SuwayomiAdapter(manager)
    chapter = OnlineChapter("7", "36", "Capítulo")
    monkeypatch.setattr(adapter, "_execute", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(adapter, "_chapter_by_id", lambda _id: OnlineChapter("7", "36", "Capítulo", is_downloaded=True))
    sentinel = object()
    monkeypatch.setattr(adapter, "stage_chapter", lambda *_args, **_kwargs: sentinel)
    assert adapter.download_chapter(chapter) is sentinel
    assert {"enqueue_seconds", "native_wait_seconds", "staging_seconds", "total_seconds"} <= set(adapter.last_download_metrics)


def test_search_preserves_suwayomi_thumbnail_fields_in_the_online_title(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    manager = OnlineEngineManager(root=tmp_path); manager.port = 4242
    adapter = SuwayomiAdapter(manager)
    monkeypatch.setattr(adapter, "_execute", lambda *_args, **_kwargs: {"fetchSourceManga": {"mangas": [{
        "id": 77, "sourceId": "1", "title": "Capa real", "url": "/series/77",
        "thumbnailUrl": "/api/v1/manga/77/thumbnail?useCache=true", "thumbnailUrlLastFetched": 1724713200,
    }]}})
    (title,) = adapter.search("1", "Capa real")
    assert title.cover_url == "/api/v1/manga/77/thumbnail?useCache=true"
    assert title.cover_updated == "1724713200"


def test_browse_uses_the_supported_popular_fetch_source_manga_type(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    manager = OnlineEngineManager(root=tmp_path); manager.port = 4242
    adapter = SuwayomiAdapter(manager)
    calls: list[dict] = []
    def execute(_query, variables=None):
        calls.append(variables["input"]); return {"fetchSourceManga": {"mangas": []}}
    monkeypatch.setattr(adapter, "_execute", execute)
    assert adapter.browse("123") == ()
    assert calls == [{"source": "123", "type": "POPULAR", "page": 1}]


def test_staging_preserves_page_order_and_current_importer_compatibility(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager = OnlineEngineManager(root=tmp_path / "isolated"); manager.port = 4242
    adapter = SuwayomiAdapter(manager)
    chapter = OnlineChapter("7", "42", "Capítulo 7")
    monkeypatch.setattr(adapter, "_execute", lambda *_args, **_kwargs: {"fetchChapterPages": {"pages": ["/second.png", "/first.png"]}})
    def fake_download(url: str, target: Path, _cancel) -> Path:
        Image.new("RGB", (8, 8), "red" if "second" in url else "blue").save(target)
        return target
    monkeypatch.setattr(adapter, "_download_to", fake_download)
    staged = adapter.stage_chapter(chapter)
    assert [page.name for page in staged.ordered_pages] == ["0001.png", "0002.png"]
    assert all(page.is_file() for page in staged.ordered_pages)


def test_cancelled_staging_removes_the_transient_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager = OnlineEngineManager(root=tmp_path / "isolated")
    adapter = SuwayomiAdapter(manager)
    chapter = OnlineChapter("7", "42", "Capítulo 7")
    monkeypatch.setattr(adapter, "_execute", lambda *_args, **_kwargs: {"fetchChapterPages": {"pages": ["/first.png"]}})
    token = CancellationToken()
    token.cancel()

    with pytest.raises(OnlineError) as cancelled:
        adapter.stage_chapter(chapter, cancellation=token)

    assert cancelled.value.code is OnlineErrorCode.DOWNLOAD_CANCELLED
    staging = tmp_path / "isolated" / "staging"
    assert not [path for path in staging.rglob("*") if path.is_dir() and path.name.endswith(".part")]
