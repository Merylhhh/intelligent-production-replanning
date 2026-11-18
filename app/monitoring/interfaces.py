"""Extensions de detection : regles et EWMA disponibles ; CUSUM et ML restent futurs."""
from typing import Protocol
from app.schemas.domain import Factory, Plan


class Detector(Protocol):
    """Contrat des detecteurs d'etat ; l'EWMA incremental reside dans monitoring.ewma."""
    def __call__(self, factory: Factory, plan: Plan | None) -> list[dict]: ...
