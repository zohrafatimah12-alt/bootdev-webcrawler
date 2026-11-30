"""Verified analysis results."""

from dataclasses import dataclass, field


@dataclass
class Evidence:
    source_id: int
    url: str
    source_type: str
    excerpt: str            # copied from the saved page, not from the model


@dataclass
class Claim:
    section: str            # "overview:<field>", "business:<field>",
    statement: str          # "product:<name>:<field>" or "swot:<quadrant>"
    label: str
    evidence: list[Evidence] = field(default_factory=list)
    review_note: str = ""
    basis: list[int] = field(default_factory=list)   # claim ids (SWOT only)


@dataclass
class Product:
    name: str
    claims: list[Claim]

    def of(self, field_name: str) -> list[Claim]:
        return [c for c in self.claims if c.section.rsplit(":", 1)[1] == field_name]


PLACEHOLDERS = {"not_found", "not_verified"}


@dataclass
class Report:
    overview: list[Claim] = field(default_factory=list)
    business: list[Claim] = field(default_factory=list)
    products: list[Product] = field(default_factory=list)
    swot: list[Claim] = field(default_factory=list)
    insights: list[Claim] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)  # section, statement, reason, proposed

    def claims(self) -> list[Claim]:
        return (self.overview + self.business
                + [c for p in self.products for c in p.claims] + self.swot + self.insights)

    @property
    def accepted(self) -> int:
        return sum(1 for c in self.claims() if c.label not in PLACEHOLDERS)

    def reject(self, section: str, statement: str, reason: str, proposed=None) -> None:
        self.rejected.append({"section": section, "statement": statement[:600],
                              "reason": reason, "proposed": proposed or []})
