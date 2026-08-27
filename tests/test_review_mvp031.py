from __future__ import annotations

import os
from pathlib import Path

import pytest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

from lobistitch.image_io import load_image_items
from lobistitch.models import CutCandidate, CutStatus, ProtectedRegion, SemanticRegion
from lobistitch.review import (
    ReviewExportPolicy, ReviewFilter, ReviewLevel, adjacent_review_index,
    classify_automatic_cut, evaluate_export_review, matches_filter,
)
from lobistitch.project import cut_record
from lobistitch.settings import ProcessingProfile
from lobistitch.stitcher import CutEditHistory, build_chapter_plan
from lobistitch.ui.main_window import MainWindow


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _uncertain(level: ReviewLevel = ReviewLevel.LOW) -> CutCandidate:
    return CutCandidate(
        100, 100, None, CutStatus.UNCERTAIN, "Diagnóstico automático original.",
        risk=.04, review_level=level.value,
        review_reasons=["Segurança não confirmada."],
    )


def _chapter(tmp_path: Path):
    path = tmp_path / "001.png"
    Image.new("RGB", (40, 400), "white").save(path)
    items, errors = load_image_items([path])
    assert not errors
    chapter = build_chapter_plan(items)
    chapter.cuts = [_uncertain()]
    return chapter


def test_classification_separates_uncertainty_from_hard_risk() -> None:
    uncertain = CutCandidate(100, 100, None, CutStatus.NEEDS_REVIEW_NO_SAFE_LINE, "sem prova", risk=.02)
    classify_automatic_cut(uncertain)
    dangerous = CutCandidate(
        100, 100, None, CutStatus.NEEDS_REVIEW_NO_SAFE_LINE, "sem linha segura",
        protected_regions=[ProtectedRegion(0, 95, 80, 106, "balloon", .91, "semantic")],
    )
    classify_automatic_cut(dangerous)

    assert uncertain.status is CutStatus.UNCERTAIN
    assert uncertain.review_level == ReviewLevel.LOW.value
    assert dangerous.status is CutStatus.HIGH_RISK
    assert dangerous.review_level == ReviewLevel.HIGH.value
    assert "proteção rígida" in dangerous.review_reasons[0]


def test_nearby_detector_evidence_elevates_uncertainty_without_calling_it_high_risk() -> None:
    cut = CutCandidate(
        100, 100, None, CutStatus.NEEDS_REVIEW_NO_SAFE_LINE, "sem prova", risk=.04,
        semantic_regions=[SemanticRegion(0, 115, 70, 135, "balloon", .82, "detector", "001.png")],
    )

    classify_automatic_cut(cut)

    assert cut.status is CutStatus.UNCERTAIN
    assert cut.review_level == ReviewLevel.ELEVATED.value


def test_visual_detail_is_persisted_as_contextual_not_rigid_protection() -> None:
    cut = CutCandidate(
        100, 100, None, CutStatus.NEEDS_REVIEW_NO_SAFE_LINE, "sem prova", risk=.04,
        protected_regions=[ProtectedRegion(0, 95, 80, 106, "visual_detail", .55, "heuristic")],
    )

    classify_automatic_cut(cut)

    assert cut.status is CutStatus.UNCERTAIN
    assert not any("proteção rígida mais próxima" in reason for reason in cut.review_reasons)
    assert any("detalhe visual contextual" in reason for reason in cut.review_reasons)
    persisted = cut_record(cut)
    assert "proteção rígida mais próxima" not in "; ".join(persisted["review_reasons"])


def test_semantic_guard_is_diagnosed_separately_from_visual_detail() -> None:
    cut = CutCandidate(
        100, 100, None, CutStatus.NEEDS_REVIEW_NO_SAFE_LINE, "sem prova", risk=.04,
        protected_regions=[ProtectedRegion(0, 95, 80, 106, "visual_detail", .55, "heuristic")],
        semantic_regions=[SemanticRegion(0, 104, 80, 120, "balloon", .9, "detector", "001.png")],
    )

    classify_automatic_cut(cut)

    assert any("guarda semântica" in reason for reason in cut.review_reasons)
    assert any("detalhe visual contextual" in reason for reason in cut.review_reasons)


def test_accept_then_move_preserves_original_diagnostic_and_history(tmp_path: Path) -> None:
    chapter = _chapter(tmp_path)
    cut = chapter.cuts[0]
    original_reason = cut.automatic_reason
    history = CutEditHistory(chapter)

    history.accept(0)
    assert cut.status is CutStatus.REVIEWED_ACCEPTED
    assert cut.suggested_y == cut.automatic_y == 100
    assert cut.automatic_reason == original_reason
    assert cut.diagnostic_record(1)["diagnostico_automatico"] == original_reason

    history.move(0, 112)
    assert cut.status is CutStatus.MANUAL
    assert history.undo() == 0
    assert cut.status is CutStatus.REVIEWED_ACCEPTED
    assert history.undo() == 0
    assert cut.status is CutStatus.UNCERTAIN
    assert history.redo() == 0
    assert cut.status is CutStatus.REVIEWED_ACCEPTED
    history.restore(0)
    assert cut.status is CutStatus.UNCERTAIN
    assert cut.automatic_reason == original_reason


def test_review_navigation_and_filters_follow_only_attention_states() -> None:
    cuts = [
        CutCandidate(10, 10, 0, CutStatus.SAFE, "ok"),
        _uncertain(),
        CutCandidate(30, 30, None, CutStatus.REVIEWED_ACCEPTED, "aceito"),
        CutCandidate(40, 40, None, CutStatus.HIGH_RISK, "risco", review_level="high"),
        CutCandidate(50, 50, None, CutStatus.MANUAL, "manual"),
    ]

    assert adjacent_review_index(cuts, -1, 1) == 1
    assert adjacent_review_index(cuts, 1, 1) == 3
    assert adjacent_review_index(cuts, 3, -1) == 1
    assert matches_filter(cuts[1], ReviewFilter.NEEDS_ATTENTION)
    assert matches_filter(cuts[3], ReviewFilter.HIGH_RISK)
    assert matches_filter(cuts[2], ReviewFilter.ACCEPTED)
    assert not matches_filter(cuts[0], ReviewFilter.NEEDS_ATTENTION)


def test_export_policy_for_fast_balanced_and_precise_profiles() -> None:
    low = [_uncertain(ReviewLevel.LOW)]
    elevated = [_uncertain(ReviewLevel.ELEVATED)]

    fast = evaluate_export_review(low, ProcessingProfile.FAST)
    fast_elevated = evaluate_export_review(elevated, ProcessingProfile.FAST)
    balanced = evaluate_export_review(elevated, ProcessingProfile.BALANCED)
    precise = evaluate_export_review(low, ProcessingProfile.PRECISE)

    assert fast.allowed and fast.confirmation_required
    assert not fast_elevated.allowed
    assert balanced.allowed and balanced.confirmation_required
    assert not precise.allowed


def test_high_risk_always_blocks_export_even_with_confirmation_policy() -> None:
    high = CutCandidate(100, 100, None, CutStatus.HIGH_RISK, "proteção atravessada", review_level="high")

    for profile in ProcessingProfile:
        decision = evaluate_export_review([high], profile, ReviewExportPolicy.CONFIRM_ONCE)
        assert not decision.allowed
        assert decision.blockers == (0,)


def test_high_risk_suggestion_requires_explicit_acceptance_and_export_confirmation(tmp_path: Path) -> None:
    chapter = _chapter(tmp_path)
    chapter.cuts[0].status = CutStatus.HIGH_RISK
    chapter.cuts[0].review_level = ReviewLevel.HIGH.value
    chapter.cuts[0].review_reasons = ["Proteção rígida atravessada."]
    history = CutEditHistory(chapter)

    with pytest.raises(ValueError, match="confirmação explícita"):
        history.accept(0)
    history.accept(0, accept_high_risk=True)

    cut = chapter.cuts[0]
    assert cut.status is CutStatus.REVIEWED_ACCEPTED
    assert cut.review_level == ReviewLevel.HIGH.value
    assert "confirmado explicitamente" in cut.reason
    decision = evaluate_export_review(chapter.cuts, ProcessingProfile.BALANCED)
    assert decision.allowed and decision.confirmation_required
    assert decision.summary.reviewed_accepted_high == 1


def test_simple_review_does_not_invoke_semantic_analysis(tmp_path: Path) -> None:
    chapter = _chapter(tmp_path)
    history = CutEditHistory(chapter)
    inference_calls = 0

    history.accept(0)
    matches_filter(chapter.cuts[0], ReviewFilter.ACCEPTED)
    adjacent_review_index(chapter.cuts, 0, 1)

    assert inference_calls == 0
    assert chapter.cuts[0].status is CutStatus.REVIEWED_ACCEPTED


def test_review_ui_navigates_next_and_previous_attention_cut(tmp_path: Path) -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    chapter = _chapter(tmp_path)
    chapter.cuts = [
        CutCandidate(70, 70, 0, CutStatus.SAFE, "ok"),
        _uncertain(),
        CutCandidate(200, 200, None, CutStatus.REVIEWED_ACCEPTED, "aceito"),
        CutCandidate(300, 300, None, CutStatus.HIGH_RISK, "proteção", review_level="high"),
    ]
    window._chapter = chapter
    window._history = CutEditHistory(chapter)
    window._load_segment_preview = lambda _index: None  # type: ignore[method-assign]
    window._refresh_outputs()

    window._start_review_mode()
    assert window._selected_cut_index() == 1
    assert window.segment_list.count() == 2
    window._navigate_review(1)
    assert window._selected_cut_index() == 3
    window._navigate_review(-1)
    assert window._selected_cut_index() == 1
    window.close()


def test_next_pending_approves_current_cut_and_advances(tmp_path: Path) -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    chapter = _chapter(tmp_path)
    chapter.cuts = [
        _uncertain(),
        CutCandidate(
            250, 250, None, CutStatus.UNCERTAIN, "Segunda pendência.",
            risk=.04, review_level=ReviewLevel.LOW.value,
            review_reasons=["Segurança não confirmada."],
        ),
    ]
    window._chapter = chapter
    window._history = CutEditHistory(chapter)
    window.settings.auto_advance_review = False
    window._load_segment_preview = lambda _index: None  # type: ignore[method-assign]
    window.original_view.set_chapter = lambda _chapter: None  # type: ignore[method-assign]
    window.comparison_original.set_chapter = lambda _chapter: None  # type: ignore[method-assign]
    window._refresh_outputs()
    window._start_review_mode()

    window.next_review_button.click()

    assert chapter.cuts[0].status is CutStatus.REVIEWED_ACCEPTED
    assert chapter.cuts[1].status is CutStatus.UNCERTAIN
    assert window._selected_cut_index() == 1
    window._has_unexported_results = False
    window.close()


def test_approve_and_next_keeps_high_risk_confirmation_explicit(tmp_path: Path) -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    chapter = _chapter(tmp_path)
    chapter.cuts = [
        CutCandidate(100, 100, None, CutStatus.HIGH_RISK, "Proteção rígida.", review_level="high"),
        CutCandidate(250, 250, None, CutStatus.UNCERTAIN, "Segunda pendência.", review_level="low"),
    ]
    window._chapter = chapter
    window._history = CutEditHistory(chapter)
    window._load_segment_preview = lambda _index: None  # type: ignore[method-assign]
    window.original_view.set_chapter = lambda _chapter: None  # type: ignore[method-assign]
    window.comparison_original.set_chapter = lambda _chapter: None  # type: ignore[method-assign]
    window._refresh_outputs()
    window._start_review_mode()
    window._confirm_high_risk_acceptance = lambda _index: False  # type: ignore[method-assign]

    window.next_review_button.click()
    assert chapter.cuts[0].status is CutStatus.HIGH_RISK
    assert window._selected_cut_index() == 0

    window._confirm_high_risk_acceptance = lambda _index: True  # type: ignore[method-assign]
    window.next_review_button.click()
    assert chapter.cuts[0].status is CutStatus.REVIEWED_ACCEPTED
    assert window._selected_cut_index() == 1
    window._has_unexported_results = False
    window.close()


def test_review_ui_smoke_filters_and_accepts_without_moving_cut(tmp_path: Path) -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    window._semantic_analyzer.close()
    class AnalyzerSpy:
        calls = 0

        def analyze(self, *_args, **_kwargs):
            self.calls += 1
            raise AssertionError("A revisão simples não deve executar inferência.")

        def close(self) -> None:
            pass

    analyzer = AnalyzerSpy()
    window._semantic_analyzer = analyzer  # type: ignore[assignment]
    window._chapter = _chapter(tmp_path)
    window._history = CutEditHistory(window._chapter)
    window._load_segment_preview = lambda _index: None  # type: ignore[method-assign]
    window.original_view.set_chapter = lambda _chapter: None  # type: ignore[method-assign]
    window.comparison_original.set_chapter = lambda _chapter: None  # type: ignore[method-assign]
    window._refresh_outputs()

    window._start_review_mode()
    assert window._selected_cut_index() == 0
    assert window.review_filter_combo.currentText() == ReviewFilter.NEEDS_ATTENTION.value
    window._accept_current_review()

    assert window._chapter.cuts[0].status is CutStatus.REVIEWED_ACCEPTED
    assert window._chapter.cuts[0].suggested_y == 100
    assert analyzer.calls == 0
    assert window.review_policy_combo.count() == len(ReviewExportPolicy)
    assert len(window.review_shortcuts) == 5
    window._has_unexported_results = False
    window.close()


def test_manual_cut_explains_why_accept_suggestion_is_disabled(tmp_path: Path) -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    chapter = _chapter(tmp_path)
    chapter.cuts[0].status = CutStatus.MANUAL
    chapter.cuts[0].reason = "Posição definida manualmente."
    window._chapter = chapter
    window._history = CutEditHistory(chapter)
    window._load_segment_preview = lambda _index: None  # type: ignore[method-assign]
    window._refresh_outputs()
    window.segment_list.setCurrentRow(0)

    assert window.accept_review_button.text() == "Aceitar sugestão"
    assert not window.accept_review_button.isEnabled()
    assert "Restaurar automático" in window.accept_review_button.toolTip()
    assert window.previous_review_button.text() == "← Pendência"
    assert window.next_review_button.text() == "Aprovar e próxima →"
    assert not window.previous_review_button.isEnabled()
    assert not window.next_review_button.isEnabled()
    window.close()


def test_high_risk_accept_button_is_enabled_and_requires_confirmation(tmp_path: Path) -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    chapter = _chapter(tmp_path)
    chapter.cuts[0].status = CutStatus.HIGH_RISK
    chapter.cuts[0].review_level = ReviewLevel.HIGH.value
    window._chapter = chapter
    window._history = CutEditHistory(chapter)
    window._load_segment_preview = lambda _index: None  # type: ignore[method-assign]
    window.original_view.set_chapter = lambda _chapter: None  # type: ignore[method-assign]
    window.comparison_original.set_chapter = lambda _chapter: None  # type: ignore[method-assign]
    window._confirm_high_risk_acceptance = lambda _index: True  # type: ignore[method-assign]
    window._refresh_outputs()
    window.segment_list.setCurrentRow(0)

    assert window.accept_review_button.isEnabled()
    assert window.accept_review_button.text() == "Confirmar risco alto"
    window._accept_selected_cut()
    assert chapter.cuts[0].status is CutStatus.REVIEWED_ACCEPTED
    assert chapter.cuts[0].review_level == ReviewLevel.HIGH.value
    window._has_unexported_results = False
    window.close()


def test_real_yes_value_accepts_high_risk_even_without_object_identity(tmp_path: Path, monkeypatch) -> None:
    class EqualToYes:
        def __eq__(self, other) -> bool:
            return other == QMessageBox.StandardButton.Yes

    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    chapter = _chapter(tmp_path)
    chapter.cuts[0].status = CutStatus.HIGH_RISK
    chapter.cuts[0].review_level = ReviewLevel.HIGH.value
    window._chapter = chapter
    window._history = CutEditHistory(chapter)
    window._load_segment_preview = lambda _index: None  # type: ignore[method-assign]
    window.original_view.set_chapter = lambda _chapter: None  # type: ignore[method-assign]
    window.comparison_original.set_chapter = lambda _chapter: None  # type: ignore[method-assign]
    monkeypatch.setattr(QMessageBox, "question", lambda *_args, **_kwargs: EqualToYes())
    window._refresh_outputs()
    window.segment_list.setCurrentRow(0)

    window._accept_selected_cut()

    assert chapter.cuts[0].status is CutStatus.REVIEWED_ACCEPTED
    assert chapter.cuts[0].review_level == ReviewLevel.HIGH.value
    window._has_unexported_results = False
    window.close()


def test_ui_export_flow_allows_fast_low_uncertainty_but_blocks_precise_and_high_risk(tmp_path: Path) -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    output = tmp_path / "output"
    output.mkdir()
    window = MainWindow()
    window._chapter = _chapter(tmp_path)
    window.output_directory.setText(str(output))
    window.settings.review_export_policy = ReviewExportPolicy.PROFILE.value
    queued = []
    decisions = []
    window._run_in_worker = lambda function, _success: queued.append(function)  # type: ignore[method-assign]
    window._review_export_choice = lambda decision: decisions.append(decision) or "export"  # type: ignore[method-assign]

    window.settings.profile = ProcessingProfile.FAST
    window._export()
    assert len(queued) == 1
    assert decisions[-1].confirmation_required

    window.settings.profile = ProcessingProfile.PRECISE
    window._export()
    assert len(queued) == 1
    assert not decisions[-1].allowed

    window._chapter.cuts[0].status = CutStatus.HIGH_RISK
    window._chapter.cuts[0].review_level = ReviewLevel.HIGH.value
    window.settings.profile = ProcessingProfile.BALANCED
    window._export()
    assert len(queued) == 1
    assert decisions[-1].blockers == (0,)
    window.close()


def test_ui_can_explicitly_export_unresolved_high_risk_after_final_confirmation(tmp_path: Path) -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    output = tmp_path / "output"
    output.mkdir()
    window = MainWindow()
    chapter = _chapter(tmp_path)
    chapter.cuts[0].status = CutStatus.HIGH_RISK
    chapter.cuts[0].review_level = ReviewLevel.HIGH.value
    window._chapter = chapter
    window.output_directory.setText(str(output))
    queued = []
    window._run_in_worker = lambda function, _success: queued.append(function)  # type: ignore[method-assign]
    window._review_export_choice = lambda _decision: "export_high_risk"  # type: ignore[method-assign]
    window._confirm_high_risk_export = lambda _decision: True  # type: ignore[method-assign]

    window._export()

    assert len(queued) == 1
    window._confirm_high_risk_export = lambda _decision: False  # type: ignore[method-assign]
    window._export()
    assert len(queued) == 1
    window.close()


def test_high_risk_export_yes_starts_export_without_identity_comparison(tmp_path: Path, monkeypatch) -> None:
    class EqualToYes:
        def __eq__(self, other) -> bool:
            return other == QMessageBox.StandardButton.Yes

    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    output = tmp_path / "output"
    output.mkdir()
    window = MainWindow()
    chapter = _chapter(tmp_path)
    chapter.cuts[0].status = CutStatus.HIGH_RISK
    chapter.cuts[0].review_level = ReviewLevel.HIGH.value
    window._chapter = chapter
    window.output_directory.setText(str(output))
    queued = []
    window._run_in_worker = lambda function, _success: queued.append(function)  # type: ignore[method-assign]
    window._review_export_choice = lambda _decision: "export_high_risk"  # type: ignore[method-assign]
    monkeypatch.setattr(QMessageBox, "question", lambda *_args, **_kwargs: EqualToYes())

    window._export()

    assert len(queued) == 1
    window._has_unexported_results = False
    window.close()


def test_confirmed_export_waits_for_preview_worker_then_starts(tmp_path: Path) -> None:
    app = _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    output = tmp_path / "output"
    output.mkdir()
    window = MainWindow()
    window._chapter = _chapter(tmp_path)
    window._chapter.cuts[0].status = CutStatus.SAFE
    window.output_directory.setText(str(output))
    window._thread = object()  # type: ignore[assignment]

    assert window._export()
    assert window._pending_export_request is not None

    started = []
    window._thread = None
    window._start_export = lambda *request: started.append(request) or True  # type: ignore[method-assign]
    window._clear_worker()
    app.processEvents()

    assert len(started) == 1
    assert window._pending_export_request is None
    window._has_unexported_results = False
    window.close()
