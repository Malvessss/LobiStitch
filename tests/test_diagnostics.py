import csv
from pathlib import Path

from PIL import Image

from smart_stitch.export import export_cut_diagnostics
from smart_stitch.models import CutCandidate, CutStatus, InheritedRisk, SemanticRegion
from smart_stitch.stitcher import Composition


def test_cut_diagnostic_record_includes_calibration_fields() -> None:
    cut = CutCandidate(
        ideal_y=800,
        suggested_y=776,
        score=0.0525,
        status=CutStatus.SAFE_SHIFTED,
        reason="Linha de baixo risco deslocada do limite ideal para evitar conteúdo visual.",
        risk=0.01,
    )

    assert cut.diagnostic_record(2) == {
        "corte": 2,
        "estado": "SAFE_SHIFTED",
        "posicao_desejada_y": 800,
        "posicao_escolhida_y": 776,
        "deslocamento_y": -24,
        "posicao_automatica_y": 776,
        "estado_automatico": "SAFE_SHIFTED",
        "score_automatico": 0.0525,
        "risco_automatico": 0.01,
        "diagnostico_automatico": "Linha de baixo risco deslocada do limite ideal para evitar conteúdo visual.",
        "override_altura_manual": False,
        "nivel_revisao": "none",
        "motivos_revisao": "",
        "score": 0.0525,
        "risco": 0.01,
        "riscos_herdados": "",
        "regioes_texto": 0,
        "regioes_balao": 0,
        "mascaras_balao_fortes": 0,
        "baloes_fallback": 0,
        "baloes_na_borda": 0,
        "confianca_mascara_balao_max": None,
        "margem_balao_max_px": None,
        "motivos_fallback_balao": "",
        "confianca_semantica_max": None,
        "detectores_semanticos": "",
        "regioes_semanticas": "",
        "status_semantico": "not_requested",
        "motivo": "Linha de baixo risco deslocada do limite ideal para evitar conteúdo visual.",
    }


def test_export_cut_diagnostics_writes_csv_with_manual_decision(tmp_path: Path) -> None:
    composition = Composition(
        image=Image.new("RGB", (20, 100), "white"),
        cuts=[
            CutCandidate(
                ideal_y=50,
                suggested_y=47,
                score=None,
                status=CutStatus.MANUAL,
                reason="Posição definida manualmente pelo usuário.",
                risk=0.2,
            )
        ],
        source_paths=[],
    )
    output_path = export_cut_diagnostics(composition, tmp_path / "calibracao.csv")

    with output_path.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    assert rows == [{
        "corte": "1",
        "estado": "MANUAL",
        "posicao_desejada_y": "50",
        "posicao_escolhida_y": "47",
        "deslocamento_y": "-3",
        "posicao_automatica_y": "47",
        "estado_automatico": "MANUAL",
        "score_automatico": "",
        "risco_automatico": "0.2",
        "diagnostico_automatico": "Posição definida manualmente pelo usuário.",
        "override_altura_manual": "False",
        "nivel_revisao": "none",
        "motivos_revisao": "",
        "score": "",
        "risco": "0.2",
        "riscos_herdados": "",
        "regioes_texto": "0",
        "regioes_balao": "0",
        "mascaras_balao_fortes": "0",
        "baloes_fallback": "0",
        "baloes_na_borda": "0",
        "confianca_mascara_balao_max": "",
        "margem_balao_max_px": "",
        "motivos_fallback_balao": "",
        "confianca_semantica_max": "",
        "detectores_semanticos": "",
        "regioes_semanticas": "",
        "status_semantico": "not_requested",
        "motivo": "Posição definida manualmente pelo usuário.",
    }]


def test_cut_diagnostic_includes_inherited_edge_or_join_risk() -> None:
    cut = CutCandidate(
        ideal_y=50,
        suggested_y=42,
        score=0.1,
        status=CutStatus.SAFE_SHIFTED,
        reason="Linha deslocada para não expor uma borda ou emenda perigosa herdada da origem.",
        inherited_risks=[
            InheritedRisk(43, 58, "source_junction", 0.8, "Emenda suspeita: conteúdo toca as bordas de origem."),
        ],
    )

    assert cut.diagnostic_record(1)["riscos_herdados"] == "Emenda suspeita: conteúdo toca as bordas de origem."


def test_cut_diagnostic_serializes_semantic_detector_confidence_and_geometry() -> None:
    cut = CutCandidate(
        ideal_y=50,
        suggested_y=44,
        score=0.1,
        status=CutStatus.SAFE_SHIFTED,
        reason="Linha deslocada para evitar região semântica de texto.",
        semantic_status="available",
        semantic_regions=[SemanticRegion(10, 45, 70, 56, "text", 0.9, "fake-text", "page.png")],
    )

    record = cut.diagnostic_record(1)
    assert record["confianca_semantica_max"] == 0.9
    assert record["detectores_semanticos"] == "fake-text"
    assert record["regioes_semanticas"] == "text@0.900[10,45,70,56]"


def test_cut_diagnostic_includes_balloon_mask_confidence_margin_and_fallback_reason() -> None:
    cut = CutCandidate(
        ideal_y=50,
        suggested_y=42,
        score=0.1,
        status=CutStatus.SAFE_SHIFTED,
        reason="Proteção de balão.",
        semantic_status="available",
        semantic_regions=[
            SemanticRegion(
                5, 35, 70, 60, "balloon", 0.82, "mask", "page.png",
                {"strategy": "instance_segmentation", "safety_margin": 8, "protection_strength": "hard"},
            ),
            SemanticRegion(
                10, 20, 50, 34, "balloon", 0.50, "fallback", "page.png",
                {"strategy": "text_envelope_contour", "fallback_reason": "segmentador indisponível"},
            ),
        ],
    )

    record = cut.diagnostic_record(1)
    assert record["confianca_mascara_balao_max"] == 0.82
    assert record["margem_balao_max_px"] == 8
    assert record["motivos_fallback_balao"] == "segmentador indisponível"
