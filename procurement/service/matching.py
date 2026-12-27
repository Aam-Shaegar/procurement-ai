from collections import defaultdict
from dataclasses import replace

from procurement.domain.catalog import CatalogSpec
from procurement.domain.rules import judge
from procurement.domain.types import Line, Offer, Pair, Verdict


class SizeIndex:
    def __init__(self, lines: tuple[Line, ...], identities: list[dict]):
        self.by_size: dict[tuple, list[Line]] = defaultdict(list)
        self.by_diameter: dict[int | None, list[Line]] = defaultdict(list)
        self.by_code = {line.code: line for line in lines}
        self.by_properties: dict[tuple, list[Line]] = defaultdict(list)
        self.linked: dict[str, list[Line]] = defaultdict(list)
        for line in lines:
            if isinstance(line.spec, CatalogSpec):
                self.by_properties[line.spec.category, line.unit, line.spec.properties].append(line)
                continue
            self.by_diameter[line.spec.diameter].append(line)
            self.by_size[line.spec.diameter, line.spec.length].append(line)
        for entry in identities:
            linked = self.by_code.get(entry["code"])
            if linked and linked.spec == entry["spec"]:
                self.linked[entry["sku"]].append(linked)

    def candidates(self, offer: Offer) -> tuple[Pair, ...]:
        if isinstance(offer.spec, CatalogSpec):
            spec = offer.spec
            if spec.reference:
                target = self.by_code.get(spec.reference)
                if target is None:
                    return ()
            else:
                options = self.by_properties.get((spec.category, spec.unit, spec.properties), [])
                if len(options) != 1:
                    return ()
                target = options[0]
                offer = replace(offer, spec=replace(spec, reference=target.code))
            return (judge(target, offer, None),)
        known = self.linked[offer.sku]
        group = self.by_size.get((offer.spec.diameter, offer.spec.length), [])
        if not group and (offer.spec.length is None or offer.spec.diameter is None):
            group = (
                self.by_diameter[offer.spec.diameter][:20]
                if offer.spec.diameter
                else list(self.by_code.values())[:20]
            )
        found = dict.fromkeys(known + group)
        if offer.sku in self.by_code:
            found[self.by_code[offer.sku]] = None
        return tuple(judge(line, offer, Verdict.EXACT if line in known else None) for line in found)
