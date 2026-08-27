from __future__ import annotations

from io import BytesIO
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QSettings, QSize, QThread
from PySide6.QtNetwork import QNetworkReply
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QToolButton

from lobistitch.image_io import load_image_items
from lobistitch.online.library import PinnedLibrary
from lobistitch.online.keiyoushi_catalog import KeiyoushiCatalog
from lobistitch.online.models import DownloadedChapter, OnlineChapter, OnlineError, OnlineErrorCode, OnlineTitle
from lobistitch.stitcher import CancellationToken
from lobistitch.ui import main_window as main_window_module
from lobistitch.ui.main_window import MainWindow
from lobistitch.ui.online_import import ChapterPreviewDialog, OnlineImportDialog, _friendly_error


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _deliver_deferred_import(dialog: OnlineImportDialog) -> None:
    dialog._finished()
    for _ in range(10):
        _app().processEvents()
        QTest.qWait(1)


class _Engine:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.jar = root / "engine.jar"
        self.java = root / "java.exe"


class _Backend:
    install_size = 16 * 1024 * 1024

    def __init__(self, root: Path) -> None:
        self.engine = _Engine(root)
        self.library = PinnedLibrary(root / "state" / "pinned.json")
        self.recorded: tuple[OnlineTitle, OnlineChapter] | None = None
        self.extension_actions: list[tuple[str, str]] = []

    def extensions(self):
        return [
            {"pkgName": "eu.kanade.tachiyomi.extension.all.mangadex", "name": "MangaDex", "isInstalled": True, "source": {"nodes": [{"id": "1", "name": "MangaDex", "lang": "en"}]}},
            {"pkgName": "example.experimental", "name": "Teste", "isInstalled": False, "source": {"nodes": [{"id": "2", "name": "Teste", "lang": "pt-BR"}]}},
        ]

    def list_pinned_records(self): return self.library.records()
    def pin_title(self, title): self.library.pin(title)
    def unpin_title(self, title): self.library.unpin(title)
    def record_import(self, title, chapter): self.recorded = (title, chapter); self.library.record_import(title, chapter)
    def stop(self): return None
    def install_extension(self, package): self.extension_actions.append(("install", package))
    def update_extension(self, package): self.extension_actions.append(("update", package))
    def uninstall_extension(self, package): self.extension_actions.append(("uninstall", package))
    def resolve_server_url(self, url: str) -> str: return f"http://127.0.0.1:4567{url}"
    def browse(self, source_id): return (OnlineTitle(str(source_id), "popular", "Obra popular"),)


class _CoverReply:
    def __init__(self, *, data: bytes = b"", error: QNetworkReply.NetworkError = QNetworkReply.NetworkError.NoError) -> None:
        self.data = data; self.network_error = error; self.properties: dict[str, object] = {}
        self.aborted = False

    def setProperty(self, key: str, value: object) -> None: self.properties[key] = value
    def property(self, key: str) -> object: return self.properties.get(key)
    def error(self): return self.network_error
    def readAll(self): return self.data
    def header(self, _header): return "image/png"
    def attribute(self, _attribute): return 200
    def abort(self) -> None: self.aborted = True
    def deleteLater(self) -> None: pass


class _CoverManager:
    def __init__(self) -> None: self.requests: list[_CoverReply] = []
    def get(self, _request) -> _CoverReply:
        reply = _CoverReply(); self.requests.append(reply); return reply


def _png_bytes() -> bytes:
    stream = BytesIO(); Image.new("RGB", (3, 2), "red").save(stream, format="PNG")
    return stream.getvalue()


def test_online_dialog_keeps_pins_visible_offline_and_pins_same_name_by_source(tmp_path: Path) -> None:
    _app()
    backend = _Backend(tmp_path)
    first = OnlineTitle("a", "1", "Mesmo título", "https://a/1")
    second = OnlineTitle("b", "1", "Mesmo título", "https://b/1")
    backend.pin_title(first); backend.pin_title(second)
    dialog = OnlineImportDialog(None, backend=backend)  # type: ignore[arg-type]
    dialog._open_component()
    assert dialog.tabs.tabText(0) == "Fixadas"
    assert dialog.pins_list.count() == 2
    assert dialog.pages.currentWidget() is dialog.setup_page
    assert dialog.install_button.text() == "Preparar importação online"
    dialog.close()


def test_unexpected_online_error_names_its_exception_instead_of_using_the_generic_message() -> None:
    assert "AttributeError" in _friendly_error(AttributeError("cancelled"))


def test_sources_catalog_marks_homologated_and_experimental_sources_and_exposes_installed_search_source(tmp_path: Path) -> None:
    _app()
    dialog = OnlineImportDialog(None, backend=_Backend(tmp_path))  # type: ignore[arg-type]
    dialog._source = {"id": "1"}
    dialog._apply_catalog(dialog.backend.extensions(), preferred_source=dialog._source)
    assert dialog.tabs.tabText(2) == "Fontes"
    assert dialog.extensions_list.count() == 2
    assert "Homologada" in dialog.extensions_list.item(0).text()
    assert "Experimental" in dialog.extensions_list.item(1).text()
    assert dialog.source_combo.count() == 1
    assert dialog.source_combo.currentData() == "eu.kanade.tachiyomi.extension.all.mangadex"
    assert dialog.source_language_combo.isHidden()
    assert dialog._selected_source() == dialog._sources["1"]
    assert dialog.extensions_list.item(0).toolTip() == "Identificador técnico: eu.kanade.tachiyomi.extension.all.mangadex"
    assert "eu.kanade" not in dialog.extensions_list.item(0).text()
    assert {dialog.language_filter.itemText(index) for index in range(dialog.language_filter.count())} >= {"Todos os idiomas", "Inglês", "Português (Brasil)"}
    dialog.language_filter.setCurrentIndex(dialog.language_filter.findData("pt-br"))
    assert dialog.extensions_list.count() == 1
    assert "Teste" in dialog.extensions_list.item(0).text()
    dialog.close()


def test_online_results_use_a_clean_cover_fallback_when_thumbnail_is_missing(tmp_path: Path) -> None:
    _app()
    dialog = OnlineImportDialog(None, backend=_Backend(tmp_path))  # type: ignore[arg-type]
    dialog._sources = {"1": {"name": "MangaDex"}}
    dialog._show_results((OnlineTitle("1", "3", "Obra sem capa"),))
    item = dialog.results_list.item(0)
    assert item.data(256).cover_url == ""
    assert not item.icon().isNull()
    dialog.close()


def test_relative_thumbnail_url_is_resolved_against_suwayomi_and_updates_the_stable_result_item(tmp_path: Path) -> None:
    _app(); dialog = OnlineImportDialog(None, backend=_Backend(tmp_path))  # type: ignore[arg-type]
    manager = _CoverManager(); dialog._cover_manager = manager  # type: ignore[assignment]
    title = OnlineTitle("1", "77", "Capa relativa", cover_url="/api/v1/manga/77/thumbnail?useCache=true", cover_updated="2026-08-26")
    dialog._show_results((title,))
    assert len(manager.requests) == 1
    reply = manager.requests[0]
    assert reply.property("cover_url") == "http://127.0.0.1:4567/api/v1/manga/77/thumbnail?useCache=true"
    reply.data = _png_bytes()
    dialog._cover_finished(reply)  # type: ignore[arg-type]
    assert dialog._cover_cache_path(title).is_file()
    assert not dialog.results_list.item(0).icon().isNull()
    dialog.close()


def test_valid_cover_just_above_the_legacy_two_mib_limit_is_decoded_and_cached(tmp_path: Path) -> None:
    _app(); dialog = OnlineImportDialog(None, backend=_Backend(tmp_path))  # type: ignore[arg-type]
    manager = _CoverManager(); dialog._cover_manager = manager  # type: ignore[assignment]
    # A source may legitimately serve a PNG slightly larger than 2 MiB.  The
    # former pre-decode cap made it look like a broken thumbnail despite HTTP
    # 200 and image/png, as seen in the real Online log.
    image = Image.effect_noise((1300, 1000), 100).convert("RGB")
    stream = BytesIO(); image.save(stream, format="PNG"); data = stream.getvalue()
    assert 2 * 1024 * 1024 < len(data) < 8 * 1024 * 1024
    title = OnlineTitle("source", "large", "Capa grande", cover_url="/api/v1/manga/large/thumbnail")
    dialog._show_results((title,)); reply = manager.requests[-1]; reply.data = data
    dialog._cover_finished(reply)  # type: ignore[arg-type]
    assert dialog._cover_cache_path(title).is_file()
    dialog.close()


def test_failed_cover_response_is_not_cached_and_can_be_requested_again(tmp_path: Path) -> None:
    _app(); dialog = OnlineImportDialog(None, backend=_Backend(tmp_path))  # type: ignore[arg-type]
    manager = _CoverManager(); dialog._cover_manager = manager  # type: ignore[assignment]
    title = OnlineTitle("1", "78", "Capa temporária", cover_url="/api/v1/manga/78/thumbnail")
    dialog._show_results((title,))
    failed = manager.requests[-1]; failed.network_error = QNetworkReply.NetworkError.ConnectionRefusedError
    dialog._cover_finished(failed)  # type: ignore[arg-type]
    assert not dialog._cover_cache_path(title).exists()
    dialog._show_results((title,))
    assert len(manager.requests) == 2
    dialog.close()


def test_stale_cover_reply_after_source_switch_never_touches_destroyed_or_new_items(tmp_path: Path) -> None:
    _app(); dialog = OnlineImportDialog(None, backend=_Backend(tmp_path))  # type: ignore[arg-type]
    manager = _CoverManager(); dialog._cover_manager = manager  # type: ignore[assignment]
    source_a = OnlineTitle("source-a", "a", "Obra A", cover_url="/api/v1/manga/a/thumbnail")
    source_b = OnlineTitle("source-b", "b", "Obra B", cover_url="/api/v1/manga/b/thumbnail")

    dialog._show_results((source_a,)); stale = manager.requests[-1]; stale.data = _png_bytes()
    dialog._show_results((source_b,)); current = manager.requests[-1]; current.data = _png_bytes()

    assert stale.aborted
    dialog._cover_finished(stale)  # type: ignore[arg-type]
    assert dialog.results_list.count() == 1
    assert dialog.results_list.item(0).data(256) == source_b
    assert not dialog._cover_cache_path(source_a).exists()
    dialog._cover_finished(current)  # type: ignore[arg-type]
    assert dialog._cover_cache_path(source_b).is_file()
    dialog.close()


def test_rapid_source_cover_generations_discard_a_and_b_and_bind_only_c(tmp_path: Path) -> None:
    _app(); dialog = OnlineImportDialog(None, backend=_Backend(tmp_path))  # type: ignore[arg-type]
    manager = _CoverManager(); dialog._cover_manager = manager  # type: ignore[assignment]
    titles = tuple(OnlineTitle(f"source-{key}", key, f"Obra {key}", cover_url=f"/api/v1/manga/{key}/thumbnail") for key in "abc")
    replies = []
    for title in titles:
        dialog._show_results((title,)); manager.requests[-1].data = _png_bytes(); replies.append(manager.requests[-1])

    assert replies[0].aborted and replies[1].aborted and not replies[2].aborted
    for reply in replies:
        dialog._cover_finished(reply)  # type: ignore[arg-type]
    assert dialog.results_list.count() == 1
    assert dialog.results_list.item(0).data(256) == titles[2]
    assert not dialog._cover_cache_path(titles[0]).exists()
    assert not dialog._cover_cache_path(titles[1]).exists()
    assert dialog._cover_cache_path(titles[2]).is_file()
    dialog.close()


def test_pins_and_search_share_the_same_cover_request_and_cache(tmp_path: Path) -> None:
    _app(); backend = _Backend(tmp_path); dialog = OnlineImportDialog(None, backend=backend)  # type: ignore[arg-type]
    manager = _CoverManager(); dialog._cover_manager = manager  # type: ignore[assignment]
    title = OnlineTitle("1", "79", "Capa compartilhada", cover_url="/api/v1/manga/79/thumbnail")
    backend.pin_title(title)
    dialog._show_results((title,)); dialog._reload_pins()
    assert len(manager.requests) == 1
    reply = manager.requests[0]; reply.data = _png_bytes(); dialog._cover_finished(reply)  # type: ignore[arg-type]
    assert dialog._cover_cache_path(title).is_file()
    assert not dialog.results_list.item(0).icon().isNull()
    assert not dialog.pins_list.item(0).icon().isNull()
    dialog.close()


def test_source_selector_groups_extension_then_language_and_resolves_concrete_source_id(tmp_path: Path) -> None:
    _app(); backend = _Backend(tmp_path); dialog = OnlineImportDialog(None, backend=backend)  # type: ignore[arg-type]
    sources = [{"id": str(index), "name": "MangaDex", "lang": f"lang-{index}"} for index in range(20)]
    extensions = [{"pkgName": "pkg.dex", "name": "MangaDex", "isInstalled": True, "source": {"nodes": sources}}]
    dialog._apply_catalog(extensions)
    assert dialog.source_combo.count() == 1
    assert dialog.source_combo.currentText() == "MangaDex"
    assert dialog.source_language_combo.count() == 20
    dialog.source_language_combo.setCurrentIndex(dialog.source_language_combo.findData("lang-13"))
    assert dialog._selected_source() == dialog._sources["13"]
    dialog.close()


def test_source_selector_handles_single_multi_and_same_language_ambiguity_without_collapsing_sources(tmp_path: Path) -> None:
    _app(); backend = _Backend(tmp_path); dialog = OnlineImportDialog(None, backend=backend)  # type: ignore[arg-type]
    extensions = [
        {"pkgName": "pkg.single", "name": "Única", "isInstalled": True, "source": {"nodes": [{"id": "single", "name": "Única", "lang": "pt-BR"}]}},
        {"pkgName": "pkg.multi", "name": "Multi", "isInstalled": True, "source": {"nodes": [{"id": "all", "name": "Multi", "lang": "all"}, {"id": "en", "name": "English", "lang": "en"}]}},
        {"pkgName": "pkg.ambiguous", "name": "Ambígua", "isInstalled": True, "source": {"nodes": [{"id": "pt-a", "name": "Variante A", "lang": "pt-BR"}, {"id": "pt-b", "name": "Variante B", "lang": "pt-BR"}]}},
    ]
    dialog._apply_catalog(extensions)
    dialog.source_combo.setCurrentIndex(dialog.source_combo.findData("pkg.single"))
    assert dialog.source_language_combo.isHidden() and dialog._selected_source_id() == "single"
    dialog.source_combo.setCurrentIndex(dialog.source_combo.findData("pkg.multi"))
    assert {dialog.source_language_combo.itemText(index) for index in range(dialog.source_language_combo.count())} == {"Inglês", "Multi"}
    dialog.source_language_combo.setCurrentIndex(dialog.source_language_combo.findData("all"))
    assert dialog._selected_source_id() == "all"
    dialog.source_combo.setCurrentIndex(dialog.source_combo.findData("pkg.ambiguous"))
    assert not dialog.source_variant_combo.isHidden() and dialog.source_variant_combo.count() == 2
    dialog.source_variant_combo.setCurrentIndex(dialog.source_variant_combo.findData("pt-b"))
    assert dialog._selected_source_id() == "pt-b"
    dialog.close()


def test_catalog_uses_all_keiyoushi_entries_and_suwayomi_only_as_operational_overlay(tmp_path: Path) -> None:
    _app(); backend = _Backend(tmp_path); dialog = OnlineImportDialog(None, backend=backend)  # type: ignore[arg-type]
    visual = KeiyoushiCatalog.from_payload({"extensionList": {"extensions": [
        {"name": "Instalada", "packageName": "pkg.installed", "versionName": "1.0", "resources": {}, "sources": [{"id": "100", "name": "Instalada", "language": "en"}]},
        {"name": "Disponível PT", "packageName": "pkg.available", "versionName": "2.0", "resources": {}, "sources": [{"id": "101", "name": "Disponível PT", "language": "pt-BR"}]},
        {"name": "Boreal", "packageName": "pkg.english", "versionName": "3.0", "resources": {}, "sources": [{"id": "102", "name": "Boreal", "language": "en"}]},
    ]}})
    operational = [{"pkgName": "pkg.installed", "name": "Instalada", "versionName": "0.9", "isInstalled": True, "hasUpdate": True, "source": {"nodes": [{"id": "100", "name": "Instalada", "lang": "en"}]}}]
    dialog._source = {"id": "100"}; dialog._apply_catalog(operational, preferred_source=dialog._source, visual=visual)
    assert dialog.extensions_list.count() == 3
    texts = [dialog.extensions_list.item(index).text() for index in range(dialog.extensions_list.count())]
    assert any("Instalada" in text and "Atualização disponível" in text for text in texts)
    assert any("Disponível PT" in text and "Disponível" in text for text in texts)
    dialog.language_filter.setCurrentIndex(dialog.language_filter.findData("pt-br"))
    assert dialog.extensions_list.count() == 1 and "Disponível PT" in dialog.extensions_list.item(0).text()
    dialog.language_filter.setCurrentIndex(0)
    dialog.extension_query.setText("Boreal")
    assert dialog.extensions_list.count() == 1 and "Boreal" in dialog.extensions_list.item(0).text()
    dialog.close()


def test_catalog_keeps_uninstalled_iconless_and_languageless_entries_and_reports_counts(tmp_path: Path) -> None:
    _app(); dialog = OnlineImportDialog(None, backend=_Backend(tmp_path))  # type: ignore[arg-type]
    visual = KeiyoushiCatalog.from_payload({"extensionList": {"extensions": [
        {"name": "Instalada", "packageName": "pkg.installed", "sources": [{"id": "1", "name": "Instalada", "language": "en"}]},
        {"name": "Sem ícone", "packageName": "pkg.no-icon", "sources": [{"id": "2", "name": "Sem ícone", "language": "pt-BR"}]},
        {"name": "Sem idioma", "packageName": "pkg.no-language", "sources": []},
    ]}})
    operational = [{"pkgName": "pkg.installed", "isInstalled": True, "source": {"nodes": [{"id": "1", "name": "Instalada", "lang": "en"}]}}]
    dialog._apply_catalog(operational, visual=visual)

    assert dialog._catalog_counts == {"catalog": 3, "parsed": 3, "model": 3, "visible": 3, "operational_only": 0}
    assert {dialog.extensions_list.item(index).data(256)["pkgName"] for index in range(dialog.extensions_list.count())} == {"pkg.installed", "pkg.no-icon", "pkg.no-language"}
    assert dialog.catalog_summary.text() == "Catálogo: 3 · modelo: 3 · visíveis: 3"
    dialog.language_filter.setCurrentIndex(dialog.language_filter.findData("pt-br"))
    assert dialog.extensions_list.count() == 1
    assert dialog._catalog_counts["model"] == 3 and dialog._catalog_counts["visible"] == 1
    dialog.close()


def test_language_labels_are_friendly_prioritized_and_keep_the_code_in_the_tooltip(tmp_path: Path) -> None:
    _app(); dialog = OnlineImportDialog(None, backend=_Backend(tmp_path))  # type: ignore[arg-type]
    visual = KeiyoushiCatalog.from_payload({"extensionList": {"extensions": [{
        "name": "Idiomas", "packageName": "pkg.languages", "sources": [
            {"id": language, "name": language, "language": language}
            for language in ("af", "all", "de", "pt-BR", "pt", "en", "ko", "ja", "es", "zh", "fr", "id", "ar")
        ],
    }]}})
    dialog._apply_catalog([], visual=visual)
    labels = [dialog.language_filter.itemText(index) for index in range(1, dialog.language_filter.count())]
    assert labels[:11] == ["Português (Brasil)", "Português", "Inglês", "Coreano", "Japonês", "Espanhol", "Chinês", "Francês", "Alemão", "Indonésio", "Multi"]
    assert "Africâner" in labels and "Árabe" in labels
    pt_index = dialog.language_filter.findData("pt-br")
    assert dialog.language_filter.itemData(pt_index, 3) == "Código técnico: pt-br"
    dialog.close()


def test_source_selection_browses_popular_and_ignores_a_stale_previous_result(tmp_path: Path) -> None:
    _app(); backend = _Backend(tmp_path); dialog = OnlineImportDialog(None, backend=backend)  # type: ignore[arg-type]
    extensions = [
        {"pkgName": "pkg.one", "name": "Um", "isInstalled": True, "source": {"nodes": [{"id": "one", "name": "Um", "lang": "en"}]}},
        {"pkgName": "pkg.two", "name": "Dois", "isInstalled": True, "source": {"nodes": [{"id": "two", "name": "Dois", "lang": "en"}]}},
    ]
    dialog._apply_catalog(extensions); dialog._source = {"id": "one"}
    calls: list[tuple[object, object]] = []
    dialog._run = lambda _message, operation, success: calls.append((operation, success))  # type: ignore[method-assign]
    dialog.source_combo.setCurrentIndex(dialog.source_combo.findData("pkg.two")); QTest.qWait(1)
    dialog.source_combo.setCurrentIndex(dialog.source_combo.findData("pkg.one")); QTest.qWait(1)
    assert len(calls) == 2
    first_operation, first_success = calls[0]; second_operation, second_success = calls[1]
    first_success(first_operation(lambda *_args: None, CancellationToken()))  # type: ignore[operator]
    assert dialog.results_list.count() == 1
    assert dialog.results_list.item(0).text() == "Carregando obras da fonte…"
    second_success(second_operation(lambda *_args: None, CancellationToken()))  # type: ignore[operator]
    assert dialog.results_list.item(0).data(256).source_id == "one"
    dialog.close()


def test_worker_success_lambda_is_dispatched_on_the_dialog_thread(tmp_path: Path) -> None:
    app = _app(); dialog = OnlineImportDialog(None, backend=_Backend(tmp_path))  # type: ignore[arg-type]
    dialog._open_timer.stop()
    callback_threads: list[QThread] = []

    dialog._run("Operação de teste", lambda _report, _cancel: "ok", lambda _result: callback_threads.append(QThread.currentThread()))
    thread = dialog._thread
    assert thread is not None and thread.wait(5000)
    for _ in range(100):
        app.processEvents()
        if dialog._thread is None and callback_threads:
            break
        QTest.qWait(1)

    assert callback_threads == [dialog.thread()]
    app.processEvents()
    dialog._source = None; dialog._engine_stopped = True; dialog.close()


def test_browse_stress_a_b_c_a_discards_out_of_order_results_and_old_covers(tmp_path: Path) -> None:
    app = _app(); backend = _Backend(tmp_path); dialog = OnlineImportDialog(None, backend=backend)  # type: ignore[arg-type]
    dialog._open_timer.stop()
    manager = _CoverManager(); dialog._cover_manager = manager  # type: ignore[assignment]
    extensions = [
        {"pkgName": f"pkg.{source}", "name": source, "isInstalled": True, "source": {"nodes": [{"id": source, "name": source, "lang": "en"}]}}
        for source in "ABC"
    ]
    backend.browse = lambda source_id: tuple(  # type: ignore[method-assign]
        OnlineTitle(source_id, str(index), f"{source_id}-{index}", cover_url=f"/api/v1/manga/{index}/thumbnail")
        for index in range(12)
    )
    dialog._source = {"id": "A"}; dialog._apply_catalog(extensions, preferred_source=dialog._source); dialog._set_actions_enabled(True)
    calls: list[tuple[object, object]] = []
    dialog._run = lambda _message, operation, success: calls.append((operation, success))  # type: ignore[method-assign]

    def select_and_capture(source: str) -> tuple[object, object]:
        dialog.source_combo.blockSignals(True)
        dialog.source_combo.setCurrentIndex(dialog.source_combo.findData(f"pkg.{source}"))
        dialog.source_combo.blockSignals(False)
        dialog._render_source_languages(source)
        dialog._queue_source_browse(); dialog._start_pending_browse()
        return calls[-1]

    # Publish A once so it owns live thumbnail replies, then invalidate those
    # replies before retaining B/C result callbacks for out-of-order delivery.
    operation, success = select_and_capture("A")
    success(operation(lambda *_args: None, CancellationToken()))  # type: ignore[operator]
    first_generation_replies = tuple(manager.requests)
    delayed: list[tuple[object, object]] = []
    for _ in range(20):
        delayed.append(select_and_capture("B"))
        delayed.append(select_and_capture("C"))
        operation, success = select_and_capture("A")
        success(operation(lambda *_args: None, CancellationToken()))  # type: ignore[operator]
        dialog.results_list.verticalScrollBar().setValue(dialog.results_list.verticalScrollBar().maximum())
        app.processEvents()

    for operation, success in reversed(delayed):
        success(operation(lambda *_args: None, CancellationToken()))  # type: ignore[operator]

    for reply in reversed(manager.requests):
        reply.data = _png_bytes()
        dialog._cover_finished(reply)  # type: ignore[arg-type]

    assert all(reply.aborted for reply in first_generation_replies)
    assert dialog._selected_source_id() == "A"
    assert all(dialog.results_list.item(index).data(256).source_id == "A" for index in range(dialog.results_list.count()))
    assert all(not dialog._cover_cache_path(OnlineTitle("B", str(index), f"B-{index}", cover_url=f"/api/v1/manga/{index}/thumbnail")).exists() for index in range(12))
    assert all(not dialog._cover_cache_path(OnlineTitle("C", str(index), f"C-{index}", cover_url=f"/api/v1/manga/{index}/thumbnail")).exists() for index in range(12))
    dialog._source = None; dialog._engine_stopped = True; dialog.close()


def test_stale_text_search_result_cannot_replace_the_current_source_list(tmp_path: Path) -> None:
    _app(); dialog = OnlineImportDialog(None, backend=_Backend(tmp_path))  # type: ignore[arg-type]
    dialog._open_timer.stop()
    extensions = [
        {"pkgName": f"pkg.{source}", "name": source, "isInstalled": True, "source": {"nodes": [{"id": source, "name": source, "lang": "en"}]}}
        for source in "AB"
    ]
    dialog._source = {"id": "A"}; dialog._apply_catalog(extensions, preferred_source=dialog._source)
    old_generation = dialog._browse_generation
    dialog.source_combo.blockSignals(True); dialog.source_combo.setCurrentIndex(dialog.source_combo.findData("pkg.B")); dialog.source_combo.blockSignals(False)
    dialog._render_source_languages("B")
    dialog._browse_generation += 1
    dialog._reset_title_list("results"); dialog.results_list.addItem("Lista atual de B")

    dialog._show_search_results("A", old_generation, (OnlineTitle("A", "1", "Resultado antigo"),))

    assert dialog.results_list.count() == 1
    assert dialog.results_list.item(0).text() == "Lista atual de B"
    dialog._source = None; dialog._engine_stopped = True; dialog.close()


def test_source_without_browse_keeps_search_available(tmp_path: Path) -> None:
    _app(); backend = _Backend(tmp_path); dialog = OnlineImportDialog(None, backend=backend)  # type: ignore[arg-type]
    dialog._source = {"id": "source"}; dialog._sources = {"source": {"id": "source", "pkgName": "pkg"}}
    dialog._sources_by_package = {"pkg": [dialog._sources["source"]]} ; dialog._render_source_selectors("source")
    dialog._set_actions_enabled(True)
    backend.browse = lambda _source: (_ for _ in ()).throw(OnlineError(OnlineErrorCode.SEARCH_FAILED, "sem popular"))  # type: ignore[method-assign]
    assert dialog._browse_operation("source", CancellationToken()) is None
    dialog._show_browse_results("source", dialog._browse_generation, None)
    assert dialog.results_list.item(0).text() == "Digite um título para buscar."
    assert dialog.search_button.isEnabled()
    dialog.close()


def test_keiyoushi_visual_metadata_enriches_name_source_icon_and_language_filters(tmp_path: Path) -> None:
    _app(); backend = _Backend(tmp_path)
    backend.library.pin(OnlineTitle("42", "3", "Pin antigo"))
    visual = KeiyoushiCatalog.from_payload({"extensionList": {"extensions": [{
        "name": "Fonte bonita", "packageName": "example.experimental", "versionName": "9.1",
        "resources": {"iconUrl": "https://icons.example/fonte.png"},
        "sources": [{"id": "42", "name": "Fonte PT", "language": "pt-BR", "homeUrl": "https://example"}, {"id": "99", "name": "Fonte global", "language": "all"}],
    }]}})
    dialog = OnlineImportDialog(None, backend=backend)  # type: ignore[arg-type]
    dialog._source = {"id": "1"}; dialog._apply_catalog(backend.extensions(), preferred_source=dialog._source, visual=visual)
    row = next(dialog.extensions_list.item(index) for index in range(dialog.extensions_list.count()) if "Fonte bonita" in dialog.extensions_list.item(index).text())
    assert "Multi-idioma" in row.text() and "versão 9.1" in row.text()
    assert dialog._visual_by_source_id["42"]["name"] == "Fonte PT"
    assert "Fonte PT" in dialog.pins_list.item(0).text()
    dialog.language_filter.setCurrentIndex(dialog.language_filter.findData("all"))
    assert dialog.extensions_list.count() == 1 and "Fonte bonita" in dialog.extensions_list.item(0).text()
    dialog.language_filter.setCurrentIndex(dialog.language_filter.findData("pt-br"))
    assert dialog.extensions_list.count() == 1
    dialog.close()


def test_extension_management_uses_the_official_backend_operations(tmp_path: Path) -> None:
    _app()
    backend = _Backend(tmp_path)
    dialog = OnlineImportDialog(None, backend=backend)  # type: ignore[arg-type]
    dialog._extension_operation("example.experimental", "install", CancellationToken())
    dialog._extension_operation("example.experimental", "update", CancellationToken())
    dialog._extension_operation("example.experimental", "uninstall", CancellationToken())
    assert backend.extension_actions == [("install", "example.experimental"), ("update", "example.experimental"), ("uninstall", "example.experimental")]
    dialog.close()


def test_chapter_metadata_and_preview_preserve_source_order_without_importing(tmp_path: Path) -> None:
    _app()
    backend = _Backend(tmp_path)
    chapter = OnlineChapter("8", "3", "Capítulo especial", number="12.5", scanlator="Scan", page_count=1, source_order="77")
    page = tmp_path / "0001.png"; Image.new("RGB", (8, 8), "white").save(page)
    dialog = OnlineImportDialog(None, backend=backend)  # type: ignore[arg-type]
    dialog._show_chapters((OnlineTitle("1", "3", "Obra"), (chapter,)))
    dialog.chapter_list.setCurrentRow(0); dialog._update_chapter_metadata()
    assert "Ordem da fonte: 77" in dialog.chapter_metadata.text()
    preview = ChapterPreviewDialog(DownloadedChapter(chapter, (page,), page.parent), dialog)
    assert "Página 1/1" in preview.caption.text()
    preview.close(); dialog.close()


def test_chapter_preview_fits_vertical_horizontal_and_square_pages_without_cropping(tmp_path: Path) -> None:
    _app(); backend = _Backend(tmp_path)
    pages = []
    for index, size in enumerate(((40, 400), (400, 40), (160, 160)), start=1):
        page = tmp_path / f"{index:04d}.png"; Image.new("RGB", size, "white").save(page); pages.append(page)
    chapter = OnlineChapter("8", "3", "Capítulo")
    dialog = OnlineImportDialog(None, backend=backend)  # type: ignore[arg-type]
    preview = ChapterPreviewDialog(DownloadedChapter(chapter, tuple(pages), tmp_path), dialog)
    preview.resize(500, 380); preview.show(); _app().processEvents(); preview._fit_page()
    for index, page in enumerate(pages):
        preview.index = index; preview._show_page(); _app().processEvents(); preview._fit_page()
        pixmap = preview.image.pixmap(); viewport = preview.page_scroll.viewport().size()
        assert pixmap.width() <= viewport.width() and pixmap.height() <= viewport.height()
        expected = Image.open(page).size
        assert abs((pixmap.width() / pixmap.height()) / (expected[0] / expected[1]) - 1) < .02
    preview.close(); dialog.close()


def test_online_cards_and_main_actions_reserve_a_legible_minimum_width(tmp_path: Path) -> None:
    _app(); dialog = OnlineImportDialog(None, backend=_Backend(tmp_path))  # type: ignore[arg-type]
    assert dialog.results_list.iconSize() == QSize(72, 104)
    dialog._show_results((OnlineTitle("1", "3", "Card"),))
    assert dialog.results_list.item(0).sizeHint().height() == 112
    window = MainWindow()
    assert window.minimumWidth() == 1080 and window.minimumHeight() == 640
    source_buttons = [window.findChild(QPushButton, name) for name in ("sourceImportButton", "sourceOnlineImportButton", "sourceRemoveButton", "sourceClearButton")]
    assert all(button is not None and button.minimumWidth() >= button.sizeHint().width() for button in source_buttons)
    online_tool = next(button for button in window.findChildren(QToolButton) if button.defaultAction() is window.online_import_action)
    assert online_tool.minimumWidth() >= online_tool.sizeHint().width()
    window.close(); dialog.close()


def test_online_dialog_enters_fixadas_e_buscar_when_engine_is_already_available(tmp_path: Path, monkeypatch) -> None:
    _app()
    backend = _Backend(tmp_path)
    backend.engine.jar.touch()
    backend.engine.java.touch()
    dialog = OnlineImportDialog(None, backend=backend)  # type: ignore[arg-type]
    monkeypatch.setattr(dialog, "_run", lambda _label, _operation, on_success: on_success({"id": "source"}))

    dialog._open_component()

    assert dialog.pages.currentWidget() is dialog.main_page
    assert [dialog.tabs.tabText(index) for index in range(dialog.tabs.count())] == ["Fixadas", "Buscar", "Fontes"]
    dialog.close()


def test_online_dialog_records_import_only_after_parent_accepts_pages(tmp_path: Path) -> None:
    _app()
    backend = _Backend(tmp_path)
    title = OnlineTitle("source", "3", "Obra")
    chapter = OnlineChapter("8", "3", "Capítulo 8")
    page = tmp_path / "0001.png"; Image.new("RGB", (8, 8), "white").save(page)
    received: list[DownloadedChapter] = []
    def accept(downloaded: DownloadedChapter, completed) -> bool:
        received.append(downloaded)
        completed(True)
        return True
    dialog = OnlineImportDialog(None, backend=backend, import_pages=accept)
    dialog._import_download(title, DownloadedChapter(chapter, (page,), page.parent))
    assert not received
    _deliver_deferred_import(dialog)
    assert received and backend.recorded == (title, chapter)
    dialog.close()


def test_online_dialog_does_not_record_or_remain_pending_when_parent_rejects_pages(tmp_path: Path) -> None:
    _app(); backend = _Backend(tmp_path)
    title = OnlineTitle("source", "3", "Obra"); chapter = OnlineChapter("8", "3", "Capítulo 8")
    page = tmp_path / "0001.png"; Image.new("RGB", (8, 8), "white").save(page)
    dialog = OnlineImportDialog(None, backend=backend, import_pages=lambda _downloaded, completed: completed(False) or True)
    dialog._source = {"id": "source"}
    dialog._import_download(title, DownloadedChapter(chapter, (page,), page.parent))
    _deliver_deferred_import(dialog)
    assert not dialog._import_pending
    assert backend.recorded is None
    dialog._source = None; dialog._engine_stopped = True
    dialog.close()


def test_online_dialog_delivers_immediate_import_rejection_only_once(tmp_path: Path) -> None:
    _app(); backend = _Backend(tmp_path)
    title = OnlineTitle("source", "3", "Obra"); chapter = OnlineChapter("8", "3", "Capítulo 8")
    page = tmp_path / "0001.png"; Image.new("RGB", (8, 8), "white").save(page)

    def reject(_downloaded, completed) -> bool:
        completed(False)
        return False

    dialog = OnlineImportDialog(None, backend=backend, import_pages=reject)
    callbacks: list[bool] = []
    original = dialog._online_import_finished

    def record_callback(item_title, downloaded, imported):
        callbacks.append(imported)
        original(item_title, downloaded, imported)

    dialog._online_import_finished = record_callback  # type: ignore[method-assign]
    dialog._import_download(title, DownloadedChapter(chapter, (page,), page.parent))
    _deliver_deferred_import(dialog)

    assert callbacks == [False]
    assert not dialog._import_pending
    dialog.close()


def test_download_worker_finish_does_not_reenable_chapters_during_local_import(tmp_path: Path) -> None:
    _app(); dialog = OnlineImportDialog(None, backend=_Backend(tmp_path))  # type: ignore[arg-type]
    dialog._source = {"id": "source"}
    dialog._import_pending = True
    enabled: list[bool] = []
    dialog._set_actions_enabled = enabled.append  # type: ignore[method-assign]

    dialog._finished()

    assert enabled == [False]
    assert dialog._import_pending
    dialog._import_pending = False
    dialog._source = None
    dialog._engine_stopped = True
    dialog.close()


def test_existing_images_online_modes_are_deferred_until_download_worker_ends(tmp_path: Path, monkeypatch) -> None:
    app = _app(); QSettings("LobiStitch", "LobiStitch").clear()

    for choice, expected_names, imported in (
        ("Adicionar ao projeto", ["anterior.png", "novo.png"], True),
        ("Substituir imagens", ["novo.png"], True),
        ("Cancelar", ["anterior.png"], False),
    ):
        old = tmp_path / f"{choice}-anterior.png"; new = tmp_path / f"{choice}-novo.png"
        Image.new("RGB", (8, 8), "red").save(old); Image.new("RGB", (8, 8), "blue").save(new)
        old_items, errors = load_image_items([old]); assert not errors
        window = MainWindow(); window._add_items(old_items); window._update_edit_buttons()
        scheduled: list[tuple[object, object]] = []
        window._run_in_worker = lambda operation, success: scheduled.append((operation, success))  # type: ignore[method-assign]
        backend = _Backend(tmp_path / choice)
        dialog = OnlineImportDialog(window, backend=backend)
        dialog._open_timer.stop()
        dialog.import_pages = lambda downloaded, completion: window._import_online_pages(
            downloaded, completion, prompt_parent=dialog,
        )
        prompt_parents: list[object] = []

        class _ChoiceDialog:
            class Icon:
                Question = object()

            class ButtonRole:
                DestructiveRole = object()
                AcceptRole = object()
                RejectRole = object()

            def __init__(self, parent) -> None:
                prompt_parents.append(parent); self._buttons: dict[str, object] = {}

            def setWindowTitle(self, _title: str) -> None: pass
            def setIcon(self, _icon: object) -> None: pass
            def setText(self, _text: str) -> None: pass
            def setInformativeText(self, _text: str) -> None: pass

            def addButton(self, text: str, _role: object) -> object:
                button = object(); self._buttons[text] = button; return button

            def exec(self) -> int: return 0
            def clickedButton(self) -> object: return self._buttons[choice]

        monkeypatch.setattr(main_window_module, "QMessageBox", _ChoiceDialog)
        chapter = OnlineChapter("8", "3", "Capítulo 8")
        downloaded = DownloadedChapter(chapter, (new,), new.parent)
        dialog._import_download(OnlineTitle("source", "3", "Obra"), downloaded)

        # The download success callback only records a pending local import;
        # it must not open a nested modal prompt while its worker is active.
        assert prompt_parents == []
        assert dialog._import_pending
        dialog._finished()
        for _ in range(10):
            app.processEvents(); QTest.qWait(1)

        if scheduled:
            operation, success = scheduled[0]
            result = operation(lambda *_args: None, CancellationToken())  # type: ignore[operator]
            success(result)  # type: ignore[operator]
            window._clear_worker()

        assert prompt_parents == [dialog]
        assert [window.image_list.item(index).data(256).path.name.split("-", 1)[-1] for index in range(window.image_list.count())] == expected_names
        assert backend.recorded is not None if imported else backend.recorded is None
        assert window._thread is None and not window.cancel_button.isEnabled()
        assert window.analyze_button.isEnabled()
        dialog._source = None; dialog._engine_stopped = True
        dialog.close(); window.close()


def test_pin_metadata_survives_reopen_and_does_not_change_title_identity(tmp_path: Path) -> None:
    library = PinnedLibrary(tmp_path / "pins.json")
    title = OnlineTitle("source", "3", "Obra", "https://example/obra")
    chapter = OnlineChapter("8", "3", "Capítulo 8")
    library.pin(title)
    library.record_refresh(title, (chapter,))
    library.record_import(title, chapter)
    record = PinnedLibrary(library.path).records()[0]
    assert record.title == title
    assert record.latest_known_chapter == "Capítulo 8"
    assert record.last_imported_chapter_id == "8"


def test_multi_chapter_queue_imports_independently_and_keeps_partial_failure_visible(tmp_path: Path, monkeypatch) -> None:
    app = _app(); backend = _Backend(tmp_path)
    title = OnlineTitle("source", "3", "Obra")
    chapters = (
        OnlineChapter("1", "3", "Capítulo 1", source_order="1"),
        OnlineChapter("2", "3", "Capítulo 2", source_order="2"),
        OnlineChapter("3", "3", "Capítulo 3", source_order="3"),
    )
    pages: dict[str, Path] = {}
    for chapter in chapters:
        page = tmp_path / f"{chapter.chapter_id}.png"; Image.new("RGB", (8, 8), "white").save(page); pages[chapter.chapter_id] = page
    imported: list[str] = []

    def accept(downloaded: DownloadedChapter, completed) -> bool:
        imported.append(downloaded.chapter.chapter_id); completed(True); return True

    dialog = OnlineImportDialog(None, backend=backend, import_pages=accept)  # type: ignore[arg-type]
    dialog._open_timer.stop(); dialog._source = {"id": "source"}
    dialog._show_chapters((title, chapters))
    dialog._select_all_chapters()

    def fake_run(_message, _operation, success) -> None:
        entry = dialog._active_batch_entry
        assert entry is not None
        if entry.chapter.chapter_id == "2":
            dialog._failed(OnlineError(OnlineErrorCode.DOWNLOAD_FAILED, "Falha simulada")); dialog._finished(); return
        page = pages[entry.chapter.chapter_id]
        success(DownloadedChapter(entry.chapter, (page,), page.parent)); dialog._finished()

    monkeypatch.setattr(dialog, "_run", fake_run)
    dialog._download_selected_chapter()
    for _ in range(30):
        app.processEvents(); QTest.qWait(1)

    assert imported == ["1", "3"]
    assert backend.recorded is not None and backend.recorded[1].chapter_id == "3"
    assert "Importado" in "\n".join(dialog.batch_queue.item(index).text() for index in range(dialog.batch_queue.count()))
    assert "Falhou" in "\n".join(dialog.batch_queue.item(index).text() for index in range(dialog.batch_queue.count()))
    assert dialog._thread is None and not dialog._import_pending
    assert dialog.import_button.isEnabled()
    dialog._source = None; dialog._engine_stopped = True; dialog.close()


def test_batch_cancel_marks_current_and_pending_items_without_residual_busy_state(tmp_path: Path, monkeypatch) -> None:
    _app(); backend = _Backend(tmp_path)
    title = OnlineTitle("source", "3", "Obra")
    chapters = (OnlineChapter("1", "3", "Capítulo 1"), OnlineChapter("2", "3", "Capítulo 2"))
    dialog = OnlineImportDialog(None, backend=backend)  # type: ignore[arg-type]
    dialog._open_timer.stop(); dialog._source = {"id": "source"}; dialog._show_chapters((title, chapters)); dialog._select_all_chapters()

    def fake_run(_message, _operation, _success) -> None:
        assert dialog._active_batch_entry is not None

    monkeypatch.setattr(dialog, "_run", fake_run)
    dialog._download_selected_chapter(); dialog._cancel_batch(); dialog._cancelled(); dialog._finished()
    for _ in range(10): _app().processEvents(); QTest.qWait(1)

    assert all("Cancelado" in dialog.batch_queue.item(index).text() for index in range(dialog.batch_queue.count()))
    assert dialog._thread is None and not dialog._import_pending and dialog.import_button.isEnabled()
    dialog._source = None; dialog._engine_stopped = True; dialog.close()
