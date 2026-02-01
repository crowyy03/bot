from __future__ import annotations

from dataclasses import dataclass
from typing import List

from models import ServiceModel, get_session


@dataclass
class ServiceDTO:
    id: int
    name: str
    duration_min: int
    price: int | None


def list_services() -> List[ServiceDTO]:
    with get_session() as session:
        items = session.query(ServiceModel).order_by(ServiceModel.id.asc()).all()
        return [
            ServiceDTO(
                id=item.id,
                name=item.name,
                duration_min=item.duration_min,
                price=item.price,
            )
            for item in items
        ]


def create_service(name: str, duration_min: int, price: int | None) -> ServiceDTO:
    with get_session() as session:
        s = ServiceModel(name=name, duration_min=duration_min, price=price)
        session.add(s)
        session.commit()
        session.refresh(s)
        return ServiceDTO(
            id=s.id, name=s.name, duration_min=s.duration_min, price=s.price
        )


def delete_service(service_id: int) -> bool:
    """Удаляет услугу по id. Возвращает True, если удалена."""
    with get_session() as session:
        s = session.get(ServiceModel, service_id)
        if not s:
            return False
        session.delete(s)
        session.commit()
        return True


