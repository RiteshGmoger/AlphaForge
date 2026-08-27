"""Core generation components."""

from __future__ import annotations

from typing import Any

__all__ = [
    "TemplateGenerator",
    "SimulatorTester",
    "SimulationSettings",
    "SimulationResult",
    "EnhancedTemplateGeneratorV3",
    "ResearchPipeline",
    "ScreeningOutcome",
    "FinalizationOutcome",
    "ResearchOrchestrator",
    "AnalysisResult",
    "StageSnapshot",
]


def __getattr__(name: str) -> Any:
    """Load legacy core exports only when callers request them."""
    if name == "TemplateGenerator":
        from .template_generator import TemplateGenerator
        return TemplateGenerator
    if name in {"SimulatorTester", "SimulationSettings", "SimulationResult"}:
        from .simulator_tester import SimulationResult, SimulationSettings, SimulatorTester
        return {
            "SimulatorTester": SimulatorTester,
            "SimulationSettings": SimulationSettings,
            "SimulationResult": SimulationResult,
        }[name]
    if name == "EnhancedTemplateGeneratorV3":
        from .enhanced_template_generator_v3 import EnhancedTemplateGeneratorV3
        return EnhancedTemplateGeneratorV3
    if name in {"ResearchPipeline", "ScreeningOutcome", "FinalizationOutcome"}:
        from .research_pipeline import FinalizationOutcome, ResearchPipeline, ScreeningOutcome
        return {
            "ResearchPipeline": ResearchPipeline,
            "ScreeningOutcome": ScreeningOutcome,
            "FinalizationOutcome": FinalizationOutcome,
        }[name]
    if name in {"ResearchOrchestrator", "AnalysisResult", "StageSnapshot"}:
        from .orchestration import AnalysisResult, ResearchOrchestrator, StageSnapshot
        return {
            "ResearchOrchestrator": ResearchOrchestrator,
            "AnalysisResult": AnalysisResult,
            "StageSnapshot": StageSnapshot,
        }[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
