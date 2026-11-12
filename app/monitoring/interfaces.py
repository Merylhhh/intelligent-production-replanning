"""Point d'extension uniquement : aucun SPC, CUSUM, EWMA ou ML implemente."""
from typing import Protocol
from app.schemas.domain import Factory, Plan


class Detector(Protocol):
    """Contrat d'un futur detecteur ; l'implementation MVP est monitoring.rules.detect."""
    def __call__(self, factory: Factory, plan: Plan | None) -> list[dict]: ...
