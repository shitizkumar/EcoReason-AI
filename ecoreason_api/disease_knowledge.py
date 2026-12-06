from dataclasses import dataclass
from typing import Protocol

from ecoreason_api.agronomy import Evidence
from ecoreason_api.disease_contracts import Crop, DiseaseCode


@dataclass(frozen=True)
class DiseaseReference:
    crop: Crop
    name: str
    evidence: Evidence


class DiseaseKnowledge(Protocol):
    def lookup(self, code: DiseaseCode, crop: Crop) -> DiseaseReference | None: ...


def _reference(crop: Crop, name: str, url: str) -> DiseaseReference:
    return DiseaseReference(crop, name, Evidence(title=f"TNAU guidance on {name}", url=url))


RICE_GUIDE = "https://www.agritech.tnau.ac.in/kvk/FFS_Guide_Rice.pdf#page=44"
CATALOG: dict[DiseaseCode, DiseaseReference] = {
    "wheat_leaf_rust": _reference(
        "wheat", "Wheat leaf rust", "https://www.agritech.tnau.ac.in/crop_protection/crop_prot_crop%20diseases_cereals_wheat.html",
    ),
    "rice_blast": _reference("rice", "Rice blast", RICE_GUIDE),
    "rice_bacterial_leaf_blight": _reference("rice", "Rice bacterial leaf blight", RICE_GUIDE),
    "potato_early_blight": _reference(
        "potato", "Potato early blight", "https://agritech.tnau.ac.in/crop_protection/crop_prot_crop%20diseases_veg_potato_2.html",
    ),
    "potato_late_blight": _reference(
        "potato", "Potato late blight", "https://agritech.tnau.ac.in/crop_protection/crop_prot_crop%20diseases_veg_potato_1.html",
    ),
    "tomato_early_blight": _reference(
        "tomato", "Tomato early blight", "https://agritech.tnau.ac.in/crop_protection/tomato_phdiseases_4.html",
    ),
    "tomato_late_blight": _reference(
        "tomato", "Tomato late blight", "https://agritech.tnau.ac.in/crop_protection/tomato_diseases_8.html",
    ),
    "sugarcane_red_rot": _reference(
        "sugarcane", "Sugarcane red rot", "https://agritech.tnau.ac.in/govt_schemes_services/aas/sugarcane_ex.html",
    ),
}
IPM = Evidence(
    title="FAO integrated pest management guidance",
    url="https://www.fao.org/pest-and-pesticide-management/ipm/integrated-pest-management/en/",
)


class CatalogKnowledge:
    def lookup(self, code: DiseaseCode, crop: Crop) -> DiseaseReference | None:
        entry = CATALOG.get(code)
        return entry if entry and entry.crop == crop else None
