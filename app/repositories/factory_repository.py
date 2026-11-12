"""SQL isole des services. Ecritures serialisees pour l'usine locale unique."""
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from app.models.entities import (MachineRow, MoldRow, ProductRow, OrderRow, OperationRow,
                                ScheduleRow, VersionRow, EventRow)
from app.schemas.domain import Factory

RESOURCE_MODELS = {"machines": MachineRow, "molds": MoldRow, "products": ProductRow,
                   "orders": OrderRow, "operations": OperationRow}


class FactoryRepository:
    def __init__(self, session: Session):
        self.session = session

    def lock(self) -> None:
        # Transaction-level PostgreSQL lock, released automatically even on rollback.
        self.session.execute(text("SELECT pg_advisory_xact_lock(72419001)"))

    def root(self) -> ScheduleRow:
        row = self.session.get(ScheduleRow,"factory")
        if row is None:
            raise LookupError("Usine non initialisee : executer scripts/seed_database.py")
        return row

    def load(self) -> Factory:
        root = self.root()
        data = dict(root.metadata_payload, revision=root.revision)
        for key, model in RESOURCE_MODELS.items():
            data[key] = [row.payload for row in self.session.scalars(select(model).order_by(model.id))]
        return Factory.model_validate(data)

    def save(self, factory: Factory) -> None:
        data = factory.model_dump(mode="json")
        metadata = {k:v for k,v in data.items() if k not in RESOURCE_MODELS and k != "revision"}
        root = self.session.get(ScheduleRow,"factory")
        if root is None:
            root = ScheduleRow(id="factory",revision=factory.revision,metadata_payload=metadata)
            self.session.add(root)
        root.revision, root.metadata_payload = factory.revision, metadata
        # Flush each dependency layer to enforce real PostgreSQL foreign keys.
        for key, model in RESOURCE_MODELS.items():
            for payload in data[key]:
                attrs = {"id":payload["id"],"payload":payload}
                for fk in ("mold_id","product_id","order_id"):
                    if hasattr(model,fk):
                        attrs[fk] = payload[fk]
                self.session.merge(model(**attrs))
            self.session.flush()

    def current(self) -> VersionRow | None:
        key = self.root().applied_id
        return self.session.get(VersionRow,key) if key else None

    def version(self, key: str) -> VersionRow:
        row = self.session.get(VersionRow,key)
        if row is None:
            raise LookupError("Version introuvable")
        return row

    def event(self, key: str) -> EventRow:
        row = self.session.get(EventRow,key)
        if row is None:
            raise LookupError("Evenement introuvable")
        return row
