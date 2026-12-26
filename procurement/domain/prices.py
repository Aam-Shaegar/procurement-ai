from dataclasses import dataclass
from decimal import Decimal
from statistics import median


@dataclass(frozen=True)
class Price:
    source: str
    amount: Decimal


def compare(value: Decimal, history: list[Price]) -> dict:
    if len(history) < 3:
        return {"status": "insufficient", "count": len(history)}
    center = median(p.amount for p in history)
    mad = median(abs(p.amount - center) for p in history)
    threshold = max(mad * Decimal("4.4478"), center * Decimal("0.15"))
    unusual = abs(value - center) > threshold
    return {
        "status": "review" if unusual else "typical",
        "median": str(center),
        "threshold": str(threshold),
        "count": len(history),
        "sources": [p.source for p in history] if unusual else [],
    }
