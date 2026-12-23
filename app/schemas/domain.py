"""Contrats industriels : minutes entieres et intervalles [debut, fin[."""
from enum import StrEnum
from math import ceil
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class Window(Contract):
    start: int = Field(ge=0)
    end: int = Field(gt=0)

    @model_validator(mode="after")
    def ordered(self):
        if self.end <= self.start:
            raise ValueError("Intervalle de duree non positive")
        return self


class Machine(Contract):
    id: str
    name: str
    state: Literal["AVAILABLE", "DOWN"] = "AVAILABLE"
    capacity: int = Field(default=1000, gt=0)
    speed: float = Field(default=1, gt=0, allow_inf_nan=False)
    calendar: list[Window]


class Mold(Contract):
    id: str
    name: str
    state: Literal["AVAILABLE", "UNAVAILABLE"] = "AVAILABLE"
    machines: list[str]
    products: list[str]
    quantity: int = Field(default=1, ge=1)


class Product(Contract):
    id: str
    name: str
    mold_id: str
    machines: list[str]
    minutes_per_unit: float = Field(gt=0, allow_inf_nan=False)
    setup: int = Field(ge=0)


class Order(Contract):
    id: str
    product_id: str
    quantity: int = Field(gt=0)
    received: int = Field(ge=0)
    deadline: int = Field(gt=0)
    priority: int = Field(ge=1, le=10)
    status: Literal["PENDING", "IN_PROGRESS", "COMPLETED"] = "PENDING"


class Operation(Contract):
    id: str
    order_id: str
    predecessors: list[str] = Field(default_factory=list)


class EventType(StrEnum):
    MACHINE_DOWN = "MACHINE_DOWN"
    MACHINE_DELAY = "MACHINE_DELAY"
    URGENT_ORDER = "URGENT_ORDER"
    MOLD_UNAVAILABLE = "MOLD_UNAVAILABLE"


class EventInput(Contract):
    type: EventType
    resource_id: str | None = None
    time: int = Field(ge=0)
    duration: int = Field(default=0, ge=0)
    order: Order | None = None

    @model_validator(mode="after")
    def payload(self):
        if self.type == EventType.URGENT_ORDER:
            if self.order is None or self.order.received < self.time:
                raise ValueError("Commande urgente requise, reception >= instant evenement")
        elif not self.resource_id or self.duration <= 0:
            raise ValueError("Ressource et duree positive obligatoires")
        return self


class Block(Window):
    resource_type: Literal["machine", "mold"]
    resource_id: str


class Factory(Contract):
    synthetic: bool = True
    origin: str = "2026-01-05T08:00:00+01:00"
    horizon: int = Field(default=2880, gt=0, le=1000000)
    now: int = Field(default=0, ge=0)
    revision: int = Field(default=0, ge=0)
    machines: list[Machine]
    molds: list[Mold]
    products: list[Product]
    orders: list[Order]
    operations: list[Operation]
    blocks: list[Block] = Field(default_factory=list)

    @model_validator(mode="after")
    def coherent(self):
        for group in (self.machines, self.molds, self.products, self.orders, self.operations):
            if len({x.id for x in group}) != len(group):
                raise ValueError("Identifiants dupliques")
        machines = {x.id: x for x in self.machines}
        molds = {x.id: x for x in self.molds}
        products = {x.id: x for x in self.products}
        orders = {x.id: x for x in self.orders}
        operations = {x.id: x for x in self.operations}
        if self.now > self.horizon:
            raise ValueError("Horloge hors horizon")
        for m in self.machines:
            windows = sorted(m.calendar, key=lambda w: w.start)
            if not windows or any(w.end > self.horizon for w in windows):
                raise ValueError("Calendrier vide ou hors horizon")
            if any(a.end > b.start for a, b in zip(windows, windows[1:])):
                raise ValueError("Calendrier avec chevauchement")
        for mold in self.molds:
            if not set(mold.machines) <= machines.keys() or not set(mold.products) <= products.keys():
                raise ValueError("References de moule inconnues")
        for p in self.products:
            if p.mold_id not in molds or not p.machines or not set(p.machines) <= machines.keys():
                raise ValueError("References produit invalides")
            mold = molds[p.mold_id]
            if p.id not in mold.products or not set(p.machines) & set(mold.machines):
                raise ValueError("Aucune compatibilite produit/moule/machine")
        for o in self.orders:
            if o.product_id not in products or o.deadline < o.received or o.received > self.horizon:
                raise ValueError("Commande incoherente")
            p = products[o.product_id]
            if not any(o.quantity <= machines[mid].capacity for mid in p.machines
                       if mid in molds[p.mold_id].machines):
                raise ValueError("Quantite superieure aux capacites compatibles")
        if {op.order_id for op in self.operations} != orders.keys():
            raise ValueError("Chaque commande doit avoir une operation")
        if len(self.operations) != len(self.orders):
            raise ValueError("MVP : une operation par commande")
        visited: set[str] = set()
        active: set[str] = set()
        def visit(key: str):
            if key in active:
                raise ValueError("Cycle de precedences")
            if key in visited:
                return
            active.add(key)
            for pred in operations[key].predecessors:
                if pred not in operations:
                    raise ValueError("Predecesseur inconnu")
                visit(pred)
            active.remove(key)
            visited.add(key)
        for key in operations:
            visit(key)
        for b in self.blocks:
            resources = machines if b.resource_type == "machine" else molds
            if b.resource_id not in resources or b.end > self.horizon:
                raise ValueError("Indisponibilite incoherente")
        return self


class Task(Contract):
    operation_id: str
    order_id: str
    machine_id: str
    mold_id: str
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    duration: int = Field(gt=0)
    setup: int = Field(ge=0)
    pauses: list[Window] = Field(default_factory=list)


class Weights(Contract):
    tardiness: int = Field(default=100, ge=0, le=1000000)
    makespan: int = Field(default=1, ge=0, le=1000000)
    movement: int = Field(default=2, ge=0, le=1000000)
    reassignment: int = Field(default=50, ge=0, le=1000000)


class ProductionOutcome(Contract):
    source: Literal['SIMULATION', 'PRODUCTION']
    completion_minutes: dict[str, Annotated[int, Field(strict=True, ge=0, le=1000000)]] = Field(min_length=1)


class SolveRequest(Contract):
    excluded_machines: tuple[str, ...] = ()
    mode: Literal["MANUAL", "OBSERVATION", "ASSISTED"] = "OBSERVATION"
    method: Literal["CP-SAT", "EDD", "ATC"] = "CP-SAT"
    seconds: float = Field(default=10, gt=0, le=300)
    weights: Weights = Field(default_factory=Weights)


class Plan(Contract):
    status: Literal["OPTIMAL", "FEASIBLE", "INFEASIBLE", "UNKNOWN", "MODEL_INVALID"]
    method: str
    tasks: list[Task] = Field(default_factory=list)
    computation_seconds: float = 0
    objective: float | None = None
    bound: float | None = None
    explanation: list[str] = Field(default_factory=list)


def production_duration(factory: Factory, op: Operation, machine_id: str) -> int:
    order = next(x for x in factory.orders if x.id == op.order_id)
    product = next(x for x in factory.products if x.id == order.product_id)
    machine = next(x for x in factory.machines if x.id == machine_id)
    return product.setup + ceil(order.quantity * product.minutes_per_unit / machine.speed)
