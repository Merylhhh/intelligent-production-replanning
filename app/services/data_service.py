"""Donnees synthetiques reproductibles et import CSV atomique."""
import csv
import io
import random
from app.schemas.domain import Factory, Machine, Mold, Product, Order, Operation, Window


def synthetic_factory(seed: int = 42) -> Factory:
    rng = random.Random(seed)
    machines = [Machine(id=f"M{i}", name=f"Presse {i}", speed=speed,
                        calendar=[Window(start=0, end=720), Window(start=780, end=2880)])
                for i, speed in enumerate((1.0, 1.2, 0.9, 1.1), 1)]
    compatibility = [["M1", "M2"], ["M2", "M3"], ["M3", "M4"],
                     ["M1", "M4"], ["M1", "M2", "M4"], ["M2", "M3", "M4"]]
    molds = [Mold(id=f"MO{i}", name=f"Moule {i}", machines=ids, products=[f"P{i}"])
             for i, ids in enumerate(compatibility, 1)]
    products = [Product(id=f"P{i}", name=f"Piece plastique {i}", mold_id=f"MO{i}",
                        machines=ids, minutes_per_unit=0.8 + i / 10, setup=10 + i)
                for i, ids in enumerate(compatibility, 1)]
    orders = [Order(id=f"C{i:02}", product_id=f"P{(i-1)%6+1}", quantity=rng.randint(50, 110),
                    received=0 if i <= 8 else 120, deadline=130 + i * 25,
                    priority=rng.randint(1, 5)) for i in range(1, 13)]
    return Factory(machines=machines, molds=molds, products=products, orders=orders,
                   operations=[Operation(id=f"OP-{o.id}", order_id=o.id) for o in orders])


def import_orders_csv(factory: Factory, content: str) -> Factory:
    reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")))
    fields = {"id", "product_id", "quantity", "received", "deadline", "priority"}
    if set(reader.fieldnames or []) != fields:
        raise ValueError("Colonnes CSV attendues : " + ",".join(sorted(fields)))
    orders: list[Order] = []
    for line, row in enumerate(reader, 2):
        try:
            orders.append(Order.model_validate(row))
        except ValueError as exc:
            raise ValueError(f"Ligne CSV {line} invalide") from exc
    if not orders:
        raise ValueError("CSV sans commande")
    data = factory.model_dump()
    data["orders"] += [o.model_dump() for o in orders]
    data["operations"] += [Operation(id=f"OP-{o.id}", order_id=o.id).model_dump() for o in orders]
    data["revision"] += 1
    return Factory.model_validate(data)
