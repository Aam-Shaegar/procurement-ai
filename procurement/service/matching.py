from collections import defaultdict

from procurement.domain.rules import judge
from procurement.domain.types import Line, Offer, Pair, Verdict


class SizeIndex:
    def __init__(self, lines: tuple[Line, ...], identities: list[dict]):
        self.by_size: dict[tuple, list[Line]] = defaultdict(list)
        self.by_code = {line.code: line for line in lines}
        self.linked: dict[str, list[Line]] = defaultdict(list)
        for line in lines:
            self.by_size[line.spec.diameter, line.spec.length].append(line)
        for entry in identities:
            linked = self.by_code.get(entry["code"])
            if linked and linked.spec == entry["spec"]:
                self.linked[entry["sku"]].append(linked)

    def candidates(self, offer: Offer) -> tuple[Pair, ...]:
        known = self.linked[offer.sku]
        group = self.by_size.get((offer.spec.diameter, offer.spec.length), [])
        found = dict.fromkeys(known + group)
        if offer.sku in self.by_code:
            found[self.by_code[offer.sku]] = None
        return tuple(judge(line, offer, Verdict.EXACT if line in known else None) for line in found)
