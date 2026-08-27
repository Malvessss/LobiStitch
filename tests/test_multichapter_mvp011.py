from __future__ import annotations

import json
import os
from pathlib import Path
from threading import Event

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton, QToolButton

from lobistitch.chapters import (
    ChapterDocument, ChapterOrigin, ChapterState, SequentialChapterQueue,
    chapter_output_path, discover_chapter_directories, load_local_chapter_directories,
)
from lobistitch.detection_proxy import analyze_with_proxy, compare_region_sets, proxy_size
from lobistitch.image_io import load_image_items
from lobistitch.models import SemanticRegion
from lobistitch.online.models import DownloadedChapter, OnlineChapter, OnlineTitle
from lobistitch.online.service import OnlineBackend
from lobistitch.performance import PipelineMetrics, summarize_chapter_metrics
from lobistitch.project import build_payload, load_project, save_payload
from lobistitch.semantic import SemanticAnalysis
from lobistitch.stitcher import CancellationToken, build_chapter_plan, plan_chapter_cuts
import lobistitch.ui.main_window as main_window_module
from lobistitch.ui.main_window import MainWindow


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _images(directory: Path, count: int = 2):
    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    for index in range(count):
        path = directory / f"página {index + 1}.png"
        Image.new("RGB", (40, 120), (index * 20, 30, 40)).save(path)
        paths.append(path)
    items, errors = load_image_items(paths)
    assert not errors
    return items


def _settle_window_events(app: QApplication) -> None:
    """Deliver zero-delay terminal callbacks before a test destroys a window."""
    for _ in range(4):
        app.processEvents()
        QTest.qWait(1)


def test_local_work_folder_discovers_natural_separate_chapters(tmp_path: Path) -> None:
    _images(tmp_path / "Capítulo 10")
    _images(tmp_path / "Capítulo 2", 3)
    (tmp_path / "notas").mkdir()

    directories = discover_chapter_directories(tmp_path)
    chapters, errors = load_local_chapter_directories(directories)

    assert not errors
    assert [path.name for path in directories] == ["Capítulo 2", "Capítulo 10"]
    assert [chapter.page_count for chapter in chapters] == [3, 2]
    assert set(chapters[0].items).isdisjoint(chapters[1].items)


def test_ambiguous_root_prefers_explicit_subchapters_without_mixing_root_pages(tmp_path: Path) -> None:
    _images(tmp_path, 1)
    _images(tmp_path / "Capítulo 1", 2)
    assert discover_chapter_directories(tmp_path) == [(tmp_path / "Capítulo 1").resolve()]


def test_import_control_exposes_all_local_import_modes(tmp_path: Path, monkeypatch) -> None:
    app = _app()
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "settings"))
    image_dialog_calls: list[str] = []
    monkeypatch.setattr(
        main_window_module.QFileDialog, "getOpenFileNames",
        lambda *_args, **_kwargs: (image_dialog_calls.append("images") or [], ""),
    )
    window = MainWindow()

    assert [action.text() for action in window.local_import_menu.actions()] == [
        "Imagens…", "Pasta de capítulo…", "Pasta com vários capítulos…",
    ]
    import_button = next(
        button for button in window.findChildren(QToolButton)
        if button.defaultAction() is window.flow_actions["Importar"]
    )
    assert import_button.menu() is window.local_import_menu
    assert import_button.popupMode() is QToolButton.ToolButtonPopupMode.InstantPopup
    assert window.findChild(QPushButton, "sourceImportButton").menu() is window.local_import_menu
    window.local_import_actions["images"].trigger()
    assert image_dialog_calls == ["images"]

    window.close()
    _settle_window_events(app)


def test_chapter_folder_import_action_loads_exactly_one_chapter(tmp_path: Path, monkeypatch) -> None:
    app = _app()
    chapter_directory = tmp_path / "Capítulo 12"
    expected_items = _images(chapter_directory, 3)
    window = MainWindow()
    imported: list[ChapterDocument] = []

    monkeypatch.setattr(
        main_window_module.QFileDialog, "getExistingDirectory",
        lambda *_args, **_kwargs: str(chapter_directory),
    )
    monkeypatch.setattr(window, "_append_chapters", lambda chapters, **_kwargs: imported.extend(chapters))
    monkeypatch.setattr(
        window, "_run_in_worker",
        lambda function, on_success: on_success(function(lambda *_args: None, CancellationToken())),
    )

    window.local_import_actions["chapter_folder"].trigger()

    assert len(imported) == 1
    assert imported[0].name == "Capítulo 12"
    assert imported[0].items == expected_items

    window.close()
    _settle_window_events(app)


def test_work_folder_import_action_uses_subchapters_and_reports_loose_root_images(tmp_path: Path, monkeypatch) -> None:
    app = _app()
    root = tmp_path / "Obra"
    _images(root, 1)
    _images(root / "Capítulo 10", 1)
    _images(root / "Capítulo 2", 2)
    window = MainWindow()
    imported: list[ChapterDocument] = []
    notices: list[tuple[str, str]] = []

    monkeypatch.setattr(
        main_window_module.QFileDialog, "getExistingDirectory",
        lambda *_args, **_kwargs: str(root),
    )
    monkeypatch.setattr(
        main_window_module.QMessageBox, "information",
        lambda _parent, title, message: notices.append((title, message)),
    )
    monkeypatch.setattr(window, "_append_chapters", lambda chapters, **_kwargs: imported.extend(chapters))
    monkeypatch.setattr(
        window, "_run_in_worker",
        lambda function, on_success: on_success(function(lambda *_args: None, CancellationToken())),
    )

    window.local_import_actions["work_folder"].trigger()

    assert [chapter.name for chapter in imported] == ["Capítulo 2", "Capítulo 10"]
    assert [chapter.page_count for chapter in imported] == [2, 1]
    assert all(chapter.work_title == "Obra" for chapter in imported)
    assert all(item.path.parent != root for chapter in imported for item in chapter.items)
    assert notices and notices[0][0] == "Imagens soltas não importadas"

    window.close()
    _settle_window_events(app)


def test_chapter_action_layout_reflows_without_truncating_labels(tmp_path: Path) -> None:
    app = _app()
    window = MainWindow()
    window.chapter_button_panel.resize(620, 200)
    window._update_chapter_button_layout()
    assert window.chapter_button_panel.property("chapterActionColumns") == 2
    window.chapter_button_panel.resize(120, 500)
    window._update_chapter_button_layout()
    assert window.chapter_button_panel.property("chapterActionColumns") == 1
    assert [button.text() for button in window._chapter_action_buttons] == [
        "Analisar", "Exportar", "Remover", "Fila",
    ]
    assert {
        button.objectName(): [action.text() for action in button.menu().actions()]
        for button in window._chapter_action_buttons
    } == {
        "analyzeChapterMenuButton": ["Analisar seleção", "Analisar pendentes"],
        "exportChapterMenuButton": ["Exportar seleção", "Exportar prontos"],
        "removeChapterMenuButton": ["Remover da fila", "Remover capítulo…"],
        "queueChapterMenuButton": ["Parar após atual", "Cancelar fila"],
    }
    assert window.findChild(QPushButton, "localChapterFoldersButton") is None
    assert window.findChild(QPushButton, "localWorkFolderButton") is None
    window.close()
    _settle_window_events(app)


def test_chapter_queue_menu_enables_only_actions_that_match_its_state(tmp_path: Path) -> None:
    app = _app()
    chapter = ChapterDocument("A", "A", ChapterOrigin.LOCAL, _images(tmp_path / "A", 1))
    window = MainWindow()
    window._append_chapters([chapter], activate_last=False)

    queue_button = window.findChild(QToolButton, "queueChapterMenuButton")
    assert queue_button is not None
    assert not queue_button.isEnabled()

    window._analysis_queue.start([chapter.chapter_id])
    assert window._analysis_queue.take_next() == chapter.chapter_id
    window._update_chapter_action_menus()
    assert queue_button.isEnabled()
    assert window._chapter_menu_actions["queue.stop"].isEnabled()
    assert window._chapter_menu_actions["queue.cancel"].isEnabled()

    window._stop_analysis_queue_after_current()
    assert not window._chapter_menu_actions["queue.stop"].isEnabled()
    assert window._chapter_menu_actions["queue.cancel"].isEnabled()

    window._analysis_queue.finish_current()
    window._update_chapter_action_menus()
    assert not queue_button.isEnabled()
    window._project_dirty = False
    window.close()
    _settle_window_events(app)


def test_remove_from_queue_keeps_chapter_in_project_and_protects_current(tmp_path: Path, monkeypatch) -> None:
    app = _app(); monkeypatch.setattr(QMessageBox, "information", lambda *_args: None)
    chapters = [
        ChapterDocument(name, name, ChapterOrigin.LOCAL, _images(tmp_path / name, 1))
        for name in ("A", "B", "C")
    ]
    window = MainWindow(); window._append_chapters(chapters, activate_last=False)
    window._analysis_queue.start(["A", "B", "C"])
    assert window._analysis_queue.take_next() == "A"
    for chapter in chapters:
        chapter.state = ChapterState.QUEUED
    window.chapter_list.setCurrentRow(1)
    window._remove_selected_from_analysis_queue()
    assert [chapter.chapter_id for chapter in window._chapters] == ["A", "B", "C"]
    assert window._analysis_queue.current == "A"
    assert window._analysis_queue.pending == ["C"]
    assert chapters[1].state is ChapterState.IMPORTED
    window.chapter_list.setCurrentRow(0)
    window._remove_selected_from_analysis_queue()
    assert window._analysis_queue.current == "A"
    window._project_dirty = False; window.close(); _settle_window_events(app)


def test_remove_chapter_confirms_changes_and_never_removes_current_worker_target(tmp_path: Path, monkeypatch) -> None:
    app = _app()
    confirmations: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "question",
        lambda _parent, _title, message, *_args: confirmations.append(message) or QMessageBox.StandardButton.Yes,
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *_args: None)
    first = ChapterDocument("A", "A", ChapterOrigin.LOCAL, _images(tmp_path / "A", 1))
    current = ChapterDocument("B", "B", ChapterOrigin.LOCAL, _images(tmp_path / "B", 1))
    first.plan = build_chapter_plan(first.items); first.state = ChapterState.READY
    current.state = ChapterState.ANALYZING
    window = MainWindow(); window._append_chapters([first, current], activate_last=False); window._activate_chapter("A")
    window._analysis_queue.current = "B"
    window.chapter_list.setCurrentRow(1)
    window._remove_selected_chapters()
    assert [chapter.chapter_id for chapter in window._chapters] == ["A", "B"]
    window.chapter_list.setCurrentRow(0)
    window._remove_selected_chapters()
    assert [chapter.chapter_id for chapter in window._chapters] == ["B"]
    assert confirmations and "Análises e ajustes" in confirmations[0]
    window._project_dirty = False; window._has_unexported_results = False; window.close(); _settle_window_events(app)


def test_output_paths_are_per_chapter_sanitized_and_collision_safe(tmp_path: Path) -> None:
    first = ChapterDocument("one", "Cap: 1?", ChapterOrigin.LOCAL, work_title="Obra*X")
    second = ChapterDocument("two", "Cap: 1?", ChapterOrigin.ONLINE, work_title="Obra*X")
    used: set[Path] = set()
    path_a = chapter_output_path(tmp_path, first, used)
    path_b = chapter_output_path(tmp_path, second, used)
    assert path_a.parent.name == "Obra_X"
    assert path_a.name == "Cap_ 1_"
    assert path_b != path_a and path_b.parent == path_a.parent


def test_sequential_queue_never_exposes_two_current_chapters_and_preserves_completed() -> None:
    queue = SequentialChapterQueue()
    queue.start(["a", "b", "c", "a"])
    assert queue.take_next() == "a"
    assert queue.take_next() is None
    queue.finish_current()
    assert queue.take_next() == "b"
    queue.stop_after_current = True
    queue.finish_current()
    assert queue.take_next() is None
    assert queue.completed == ["a", "b"] and queue.pending == ["c"]


def test_queue_cancel_all_preserves_completed_and_returns_only_not_started() -> None:
    queue = SequentialChapterQueue(); queue.start(["a", "b", "c"])
    assert queue.take_next() == "a"; queue.finish_current()
    assert queue.take_next() == "b"
    assert queue.cancel_all() == ["c"]
    queue.cancel_current()
    assert queue.completed == ["a"] and queue.take_next() is None


def test_old_single_chapter_project_is_migrated_in_memory_without_losing_decisions(tmp_path: Path) -> None:
    items = _images(tmp_path / "fontes")
    path = tmp_path / "legado.lobistitch"
    payload = build_payload(
        project_path=path, sources=items, planning={}, cuts=[], production={},
        watermark={}, placements=[],
    )
    payload.pop("chapters")
    payload.pop("chapter_model_version")
    payload.pop("active_chapter_id")
    payload.pop("analysis_queue")
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    loaded = load_project(path)
    assert len(loaded.chapters) == 1
    assert loaded.active_chapter_id == "legacy-1"
    assert loaded.chapters[0].items == loaded.items
    assert loaded.payload["chapter_model_version"] == 1


def test_multichapter_project_roundtrip_restores_active_and_marks_running_as_interrupted(tmp_path: Path) -> None:
    first_items = _images(tmp_path / "Cap 1")
    second_items = _images(tmp_path / "Cap 2")
    path = tmp_path / "lote.lobistitch"
    payload = build_payload(
        project_path=path, sources=second_items, planning={}, cuts=[], production={}, watermark={}, placements=[],
        active_chapter_id="two", analysis_queue=["one"], chapters=[
            {"id": "one", "name": "Cap 1", "origin": "local", "state": "analyzing", "items": first_items, "cuts": [], "placements": []},
            {"id": "two", "name": "Cap 2", "origin": "online", "source_id": "42", "manga_id": "7", "remote_chapter_id": "8", "state": "ready", "items": second_items, "cuts": [], "placements": []},
        ],
    )
    save_payload(path, payload)
    loaded = load_project(path)
    assert loaded.active_chapter_id == "two"
    assert [chapter.record["state"] for chapter in loaded.chapters] == ["interrupted", "ready"]
    assert loaded.payload["analysis_queue"] == ["one"]


class _ProxyAnalyzer:
    supports_focus_positions = True

    def analyze(self, item, image, cancellation=None, focus_positions=()):
        assert (item.width, item.height) == image.size
        return SemanticAnalysis([
            SemanticRegion(10, 15, 30, 45, "text", .9, "fake", str(item.path))
        ], "available")


def test_proxy_scales_and_restores_detector_coordinates(tmp_path: Path) -> None:
    item = _images(tmp_path, 1)[0]
    image = Image.open(item.path).copy()
    assert proxy_size(40, 120, .75) == (30, 90)
    result = analyze_with_proxy(_ProxyAnalyzer(), item, image, .5)  # type: ignore[arg-type]
    region = result.regions[0]
    assert (region.x1, region.y1, region.x2, region.y2) == (20, 30, 60, 90)
    assert region.metadata["experimental_proxy_scale"] == .5
    quality = compare_region_sets(
        [SemanticRegion(20, 30, 60, 90, "text", .9, "fake", "source")], result.regions
    )
    assert quality["text_recall"] == 1.0 and quality["region_recall"] == 1.0


def test_performance_summary_reports_throughput_cpu_and_peak_without_thresholds() -> None:
    metrics = [
        {"stage_seconds": {"total": 4.0}, "process_cpu_seconds": 2.0, "approximate_peak_rss_mib": 100.0},
        {"stage_seconds": {"total": 6.0}, "process_cpu_seconds": 3.0, "approximate_peak_rss_mib": 120.0},
    ]
    summary = summarize_chapter_metrics(metrics, [10, 15])
    assert summary == {
        "chapters": 2, "pages": 25, "total_seconds": 10.0,
        "seconds_per_chapter": 5.0, "seconds_per_page": .4,
        "process_cpu_seconds": 5.0, "process_cpu_percent": 50.0, "peak_rss_mib": 120.0,
    }
    assert "process_cpu_percent" in PipelineMetrics("test", 1).as_dict()


class _Engine:
    def __init__(self, root: Path):
        self.root = root


def test_search_uses_one_trusted_known_alias_request_and_records_phase(tmp_path: Path) -> None:
    backend = OnlineBackend(_Engine(tmp_path))  # type: ignore[arg-type]
    backend.library.pin(OnlineTitle("42", "7", "Boku no Hero Academia", aliases=("My Hero Academia",)))
    calls = []
    backend._adapter.search = lambda source, query: calls.append((source, query)) or ()  # type: ignore[method-assign]
    backend.search("42", "my hero académia")
    assert calls == [("42", "Boku no Hero Academia")]
    assert backend.performance_samples[-1]["phase"] == "search"


def test_online_download_records_native_and_staging_phase_metrics(tmp_path: Path) -> None:
    backend = OnlineBackend(_Engine(tmp_path))  # type: ignore[arg-type]
    chapter = OnlineChapter("9", "7", "Capítulo")
    sentinel = object()
    def download(*_args, **_kwargs):
        backend._adapter.last_download_metrics = {
            "enqueue_seconds": .01, "native_wait_seconds": 2.0, "staging_seconds": .5, "total_seconds": 2.51,
        }
        return sentinel

    backend._adapter.download_chapter = download  # type: ignore[method-assign]
    assert backend.download_chapter(chapter) is sentinel
    assert [sample["phase"] for sample in backend.performance_samples] == [
        "download", "download_enqueue_seconds", "download_native_wait_seconds",
        "download_staging_seconds", "download_total_seconds",
    ]


def test_mainwindow_switches_chapters_without_mixing_pages(tmp_path: Path, monkeypatch) -> None:
    _app(); QSettings("LobiStitch", "LobiStitch").clear()
    monkeypatch.setenv("LOBISTITCH_SEMANTIC_DISABLED", "1")
    first = ChapterDocument("first", "Cap 1", ChapterOrigin.LOCAL, _images(tmp_path / "one", 1))
    second = ChapterDocument("second", "Cap 2", ChapterOrigin.LOCAL, _images(tmp_path / "two", 2))
    window = MainWindow()
    window._append_chapters([first, second], activate_last=False)
    assert window._activate_chapter("first")
    assert [item.path.parent.name for item in window._items()] == ["one"]
    assert window._activate_chapter("second")
    assert [item.path.parent.name for item in window._items()] == ["two", "two"]
    window._project_dirty = False
    window.close()


def test_online_batch_result_creates_common_chapter_with_source_metadata(tmp_path: Path, monkeypatch) -> None:
    _app(); QSettings("LobiStitch", "LobiStitch").clear()
    pages = _images(tmp_path / "staging", 2)
    title = OnlineTitle("source-9", "manga-4", "Obra X")
    remote = OnlineChapter("chapter-7", "manga-4", "O retorno", "7", "Equipe", source_order="12")
    downloaded = DownloadedChapter(
        remote, tuple(item.path for item in pages), pages[0].path.parent,
        title=title, separate_chapter=True, package_name="ext.example",
    )
    window = MainWindow()
    window._finish_online_page_import((downloaded, "chapter", pages, []))
    assert len(window._chapters) == 1
    document = window._chapters[0]
    assert document.origin is ChapterOrigin.ONLINE
    assert (document.source_id, document.package_name, document.manga_id, document.remote_chapter_id) == (
        "source-9", "ext.example", "manga-4", "chapter-7",
    )
    assert (document.number, document.source_order, document.scanlator, document.page_count) == ("7", "12", "Equipe", 2)
    window._project_dirty = False; window.close()


def test_global_analysis_change_invalidates_every_analyzed_chapter(tmp_path: Path, monkeypatch) -> None:
    app = _app(); QSettings("LobiStitch", "LobiStitch").clear()
    monkeypatch.setenv("LOBISTITCH_SEMANTIC_DISABLED", "1")
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args: None)
    monkeypatch.setattr(QMessageBox, "information", lambda *_args: None)
    first = ChapterDocument("first", "Cap 1", ChapterOrigin.LOCAL, _images(tmp_path / "one", 1))
    second = ChapterDocument("second", "Cap 2", ChapterOrigin.LOCAL, _images(tmp_path / "two", 1))
    first.plan = build_chapter_plan(first.items); first.state = ChapterState.READY
    second.plan = build_chapter_plan(second.items); second.state = ChapterState.READY
    window = MainWindow(); window._append_chapters([first, second], activate_last=False); window._activate_chapter("first")
    for _ in range(500):
        app.processEvents()
        if window._thread is None and not window._retired_background_objects:
            break
        QTest.qWait(2)
    assert window._thread is None and not window._retired_background_objects
    window._set_project_dirty("A altura mudou.", "maximum_height")
    assert [chapter.state for chapter in (first, second)] == [ChapterState.IMPORTED, ChapterState.IMPORTED]
    assert all(chapter.stale_reasons == ["A altura mudou."] for chapter in (first, second))
    window._project_dirty = False; window._has_unexported_results = False; window.close()


def test_mainwindow_analysis_queue_runs_sequentially_to_idle(tmp_path: Path, monkeypatch) -> None:
    app = _app(); QSettings("LobiStitch", "LobiStitch").clear()
    monkeypatch.setenv("LOBISTITCH_SEMANTIC_DISABLED", "1")
    worker_errors: list[str] = []
    monkeypatch.setattr(QMessageBox, "critical", lambda _parent, _title, message: worker_errors.append(message))
    chapters = [
        ChapterDocument(f"chapter-{index}", f"Cap {index}", ChapterOrigin.LOCAL, _images(tmp_path / str(index), 1))
        for index in (1, 2)
    ]
    window = MainWindow()
    window._append_chapters(chapters, activate_last=False)
    window._start_analysis_queue([chapter.chapter_id for chapter in chapters])
    for _ in range(500):
        app.processEvents()
        if window._thread is None and not window._retired_background_objects and not window._analysis_queue.pending and window._analysis_queue.current is None:
            break
        QTest.qWait(2)
    assert window._thread is None and not window._retired_background_objects
    assert not worker_errors
    assert [chapter.state for chapter in chapters] == [ChapterState.READY, ChapterState.READY]
    assert window.cancel_button.isEnabled() is False
    _settle_window_events(app)
    window._project_dirty = False
    window._has_unexported_results = False
    window.close()


def test_analysis_queue_failure_advances_without_losing_remaining_chapter(tmp_path: Path, monkeypatch) -> None:
    app = _app(); QSettings("LobiStitch", "LobiStitch").clear()
    monkeypatch.setenv("LOBISTITCH_SEMANTIC_DISABLED", "1")
    errors: list[str] = []
    monkeypatch.setattr(QMessageBox, "critical", lambda _parent, _title, message: errors.append(message))
    chapters = [
        ChapterDocument(f"chapter-{index}", f"Cap {index}", ChapterOrigin.LOCAL, _images(tmp_path / str(index), 1))
        for index in (1, 2)
    ]
    window = MainWindow(); window._append_chapters(chapters, activate_last=False)

    real_build = main_window_module.build_chapter_plan

    def failing_build(items, *args, **kwargs):
        if items[0].path.parent.name == "1":
            raise RuntimeError("falha sintética do capítulo")
        return real_build(items, *args, **kwargs)

    monkeypatch.setattr(main_window_module, "build_chapter_plan", failing_build)
    window._start_analysis_queue([chapter.chapter_id for chapter in chapters])
    for _ in range(1000):
        app.processEvents()
        if window._thread is None and not window._retired_background_objects and not window._analysis_queue.pending and window._analysis_queue.current is None:
            break
        QTest.qWait(2)
    assert window._thread is None and not window._retired_background_objects
    assert errors == ["falha sintética do capítulo"]
    assert chapters[0].state is ChapterState.FAILED
    assert chapters[1].state is ChapterState.READY
    _settle_window_events(app)
    window._project_dirty = False; window._has_unexported_results = False; window.close()


def test_queue_analysis_keeps_finished_chapter_active_and_editable_while_next_runs(tmp_path: Path, monkeypatch) -> None:
    app = _app(); QSettings("LobiStitch", "LobiStitch").clear()
    monkeypatch.setenv("LOBISTITCH_SEMANTIC_DISABLED", "1")
    first = ChapterDocument("A", "A", ChapterOrigin.LOCAL, _images(tmp_path / "A", 2))
    second = ChapterDocument("B", "B", ChapterOrigin.LOCAL, _images(tmp_path / "B", 1))
    third = ChapterDocument("C", "C", ChapterOrigin.LOCAL, _images(tmp_path / "C", 1))
    first.plan = build_chapter_plan(first.items)
    plan_chapter_cuts(first.plan, maximum_height=100, window_percent=10, strict_limit=False)
    first.state = ChapterState.NEEDS_REVIEW
    window = MainWindow(); window._append_chapters([first, second, third], activate_last=False); window._activate_chapter("A")
    for _ in range(1000):
        app.processEvents()
        if window._thread is None and not window._retired_background_objects:
            break
        QTest.qWait(2)
    assert window._thread is None
    started: list[str] = []
    def start_fake_analysis(target_chapter_id=None):
        started.append(str(target_chapter_id))
        window._thread = object()  # type: ignore[assignment]

    monkeypatch.setattr(window, "_analyze", start_fake_analysis)
    window._start_analysis_queue(["B", "C"])
    assert started == ["B"] and second.state is ChapterState.ANALYZING
    window._update_edit_buttons()
    assert window._active_chapter_id == "A"
    assert window.flow_actions["Revisar"].isEnabled()
    assert window._activate_chapter("A")
    assert window.apply_manual_button.isEnabled()

    window._analysis_context = {"chapter_id": "B", "preserved_cuts": [], "preserved_watermarks": {}, "preserve_human_decisions": False}
    window._finish_analysis(build_chapter_plan(second.items))
    window._thread = None
    window._analysis_queue_advance_pending = False
    window._start_next_analysis_queue_item()
    assert started == ["B", "C"] and third.state is ChapterState.ANALYZING
    assert second.state is ChapterState.READY
    assert window._active_chapter_id == "A"
    assert window._chapter is first.plan
    assert window.flow_actions["Revisar"].isEnabled()

    window._analysis_context = {"chapter_id": "C", "preserved_cuts": [], "preserved_watermarks": {}, "preserve_human_decisions": False}
    window._finish_analysis(build_chapter_plan(third.items))
    assert third.state is ChapterState.READY
    assert window._active_chapter_id == "A"
    assert window._activate_chapter("B")
    assert window._chapter is second.plan
    _settle_window_events(app)
    window._project_dirty = False; window._has_unexported_results = False; window.close()


def test_cancel_analysis_queue_cleans_current_and_pending_to_idle(tmp_path: Path, monkeypatch) -> None:
    app = _app(); QSettings("LobiStitch", "LobiStitch").clear()
    monkeypatch.setenv("LOBISTITCH_SEMANTIC_DISABLED", "1")
    started = Event()
    chapters = [
        ChapterDocument(f"chapter-{index}", f"Cap {index}", ChapterOrigin.LOCAL, _images(tmp_path / str(index), 1))
        for index in (1, 2)
    ]
    window = MainWindow(); window._append_chapters(chapters, activate_last=False)
    window._target_width = lambda: None  # type: ignore[method-assign]

    def wait_for_cancel(*args, **kwargs):
        cancellation = kwargs.get("cancellation") or args[4]
        started.set()
        cancellation._event.wait(5)
        cancellation.raise_if_cancelled()

    monkeypatch.setattr(main_window_module, "build_chapter_plan", wait_for_cancel)
    window._start_analysis_queue([chapter.chapter_id for chapter in chapters])
    assert started.wait(5)
    window._cancel_analysis_queue()
    for _ in range(1000):
        app.processEvents()
        if window._thread is None and not window._retired_background_objects and window._analysis_queue.current is None:
            break
        QTest.qWait(2)
    assert window._thread is None and window._worker is None and not window._retired_background_objects
    assert [chapter.state for chapter in chapters] == [ChapterState.CANCELLED, ChapterState.CANCELLED]
    assert not window._analysis_queue.pending
    assert window.cancel_button.isEnabled() is False
    _settle_window_events(app)
    window._project_dirty = False; window._has_unexported_results = False; window.close()


def test_batch_export_reuses_exporter_and_separates_chapter_directories(tmp_path: Path, monkeypatch) -> None:
    app = _app(); QSettings("LobiStitch", "LobiStitch").clear()
    monkeypatch.setenv("LOBISTITCH_SEMANTIC_DISABLED", "1")
    errors: list[str] = []
    monkeypatch.setattr(QMessageBox, "critical", lambda _parent, _title, message: errors.append(message))
    chapters = [
        ChapterDocument(
            f"chapter-{index}", f"Capítulo {index}", ChapterOrigin.LOCAL,
            _images(tmp_path / f"source-{index}", 1), work_title="Obra X",
            state=ChapterState.READY, output_subdirectory=f"Capítulo {index}",
        )
        for index in (1, 2)
    ]
    for chapter in chapters:
        chapter.plan = build_chapter_plan(chapter.items)
    window = MainWindow(); window._append_chapters(chapters, activate_last=False)
    output_root = tmp_path / "exported"
    window.output_directory.setText(str(output_root))
    window._start_chapter_export_queue([chapter.chapter_id for chapter in chapters])
    for _ in range(500):
        app.processEvents()
        if window._thread is None and not window._retired_background_objects and not window._export_chapter_queue and window._export_chapter_total == 0:
            break
        QTest.qWait(2)
    exported = sorted(output_root.rglob("*.png"))
    assert window._thread is None and not window._retired_background_objects
    assert not errors
    assert len(exported) == 2
    assert {path.parent.name for path in exported} == {"Capítulo 1", "Capítulo 2"}
    assert all(path.parent.parent.name == "Obra X" for path in exported)
    _settle_window_events(app)
    window._project_dirty = False; window._has_unexported_results = False; window.close()
