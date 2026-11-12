"""Surveillance deterministe configurable ; aucun capteur physique connecte."""
from dataclasses import dataclass
from datetime import datetime, timezone
from app.schemas.domain import Factory, Plan


@dataclass(frozen=True)
class Thresholds:
    long_stop: int = 60
    deadline_margin: int = 30


def detect(factory: Factory, plan: Plan | None, thresholds: Thresholds = Thresholds()) -> list[dict]:
    alerts = []
    def alert(kind, resource, severity, description, action):
        alerts.append(dict(type=kind, resource_id=resource, time=factory.now,
                           date=datetime.now(timezone.utc).isoformat(), severity=severity,
                           description=description, recommended_action=action))
    for machine in factory.machines:
        if machine.state == "DOWN":
            alert("MACHINE_DOWN",machine.id,"HIGH","Panne simulee active","Replanifier puis valider")
    for mold in factory.molds:
        if mold.state == "UNAVAILABLE":
            alert("MOLD_UNAVAILABLE",mold.id,"HIGH","Moule indisponible","Verifier la date de reprise")
    for b in factory.blocks:
        if b.start <= factory.now < b.end and b.end-b.start >= thresholds.long_stop:
            alert("LONG_STOP",b.resource_id,"HIGH","Arret depassant le seuil","Evaluer un scenario alternatif")
    tasks = {t.order_id: t for t in plan.tasks} if plan else {}
    for order in factory.orders:
        task = tasks.get(order.id)
        if task and task.end > order.deadline:
            alert("DELAY",order.id,"HIGH","Retard previsionnel de livraison","Revoir les priorites")
        elif task and task.end > factory.now and order.deadline-task.end <= thresholds.deadline_margin:
            alert("DEADLINE_RISK",order.id,"MEDIUM","Marge avant deadline faible","Surveiller cette commande")
        elif not task and order.deadline <= factory.now:
            alert("DELAY",order.id,"HIGH","Commande non planifiee echue","Lancer une optimisation")
    try:
        Factory.model_validate(factory.model_dump())
    except ValueError:
        alert("DATA_ANOMALY","factory","HIGH","Donnees industrielles incoherentes","Corriger les donnees avant calcul")
    return alerts
