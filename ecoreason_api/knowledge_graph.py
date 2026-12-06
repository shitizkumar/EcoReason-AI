from collections import defaultdict
from dataclasses import dataclass


@dataclass(frozen=True)
class Relationship:
    subject: str
    relation: str
    target: str
    document_id: str


RELATIONSHIPS = (
    Relationship("maize", "has_sowing_window_in", "coimbatore", "maize-coimbatore"),
    Relationship("maize", "listed_sowing_period", "june–july", "maize-coimbatore"),
    Relationship("maize", "calendar_distinguishes", "irrigation", "maize-coimbatore"),
    Relationship("groundnut", "has_sowing_window_in", "coimbatore", "groundnut-coimbatore"),
    Relationship("rice", "documented_disease", "rice blast", "rice-disease"),
    Relationship("rice", "documented_disease", "bacterial leaf blight", "rice-disease"),
    Relationship("tamil nadu", "publishes", "soil fertility testing", "tn-soil-rating"),
    Relationship("soil fertility testing", "classifies", "phosphorus", "tn-soil-rating"),
    Relationship("soil fertility testing", "classifies", "nitrogen", "tn-soil-rating"),
    Relationship("soil fertility testing", "classifies", "potassium", "tn-soil-rating"),
    Relationship("soil fertility testing", "assesses", "soil", "tn-soil-rating"),
    Relationship("irrigation", "accounts_for", "effective rainfall", "effective-rainfall"),
    Relationship("district planning", "assesses", "drought", "district-contingency"),
    Relationship("district planning", "describes", "soil", "district-contingency"),
    Relationship("district planning", "describes", "irrigation", "district-contingency"),
    Relationship("icar", "published_2025_advisories_for", "kharif", "kharif-advisories"),
    Relationship("integrated pest management", "includes", "field monitoring", "integrated-pest-management"),
    Relationship("agroforestry", "can_support", "soil organic carbon", "agroforestry"),
)
ALIASES = {
    "maize": ("मक्का", "corn"), "groundnut": ("मूंगफली",), "coimbatore": ("कोयंबटूर",),
    "rice": ("धान",), "rice blast": ("धान का ब्लास्ट",), "bacterial leaf blight": ("जीवाणु पत्ती झुलसा",),
    "tamil nadu": ("तमिलनाडु", "तमिल नाडु"), "soil fertility testing": ("मिट्टी परीक्षण", "soil test"),
    "phosphorus": ("फास्फोरस", "फॉस्फोरस"), "nitrogen": ("नाइट्रोजन",), "potassium": ("पोटैशियम",),
    "irrigation": ("सिंचाई",), "effective rainfall": ("प्रभावी वर्षा",), "soil": ("मिट्टी",),
    "district planning": ("जिला कृषि आकस्मिक योजना", "district contingency"), "drought": ("सूखा",),
    "icar": ("आईसीएआर",), "kharif": ("खरीफ",),
    "integrated pest management": ("समेकित कीट प्रबंधन", "ipm"),
    "agroforestry": ("कृषि वानिकी",), "soil organic carbon": ("जैविक कार्बन",),
}


class KnowledgeGraph:
    def __init__(self, relationships: tuple[Relationship, ...] = RELATIONSHIPS):
        self._adjacent = defaultdict(list)
        for edge in relationships:
            self._adjacent[edge.subject].append(edge)
            self._adjacent[edge.target].append(edge)

    def traverse(self, tokens: set[str], tokenize, limit: int = 12) -> list[Relationship]:
        matches = dict.fromkeys(
            edge
            for entity, edges in self._adjacent.items()
            if any(set(tokenize(alias)) <= tokens for alias in (entity, *ALIASES.get(entity, ())))
            for edge in edges
        )
        return list(matches)[:limit]
