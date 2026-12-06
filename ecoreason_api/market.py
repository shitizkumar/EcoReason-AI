from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, localcontext
from statistics import median
from typing import Annotated, Literal

from pydantic import Field, computed_field, model_validator

from ecoreason_api.agronomy import Evidence
from ecoreason_api.climate import india_today
from ecoreason_api.farms import FarmContract, Label

AGMARKNET = Evidence(
    title="AGMARKNET daily mandi prices via Data.gov.in",
    url="https://data.gov.in/catalog/current-daily-price-various-commodities-various-markets-mandi",
)
MassUnit = Literal["kg", "quintal"]
Number = Annotated[Decimal, Field(strict=False, ge=0, le=1_000_000_000, decimal_places=6)]
Positive = Annotated[Decimal, Field(strict=False, gt=0, le=1_000_000, decimal_places=6)]
ACRE_IN_HA = Decimal("0.40468564224")


def _money(number: Decimal) -> Decimal:
    return number.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _kg_per_unit(unit: MassUnit) -> int:
    return 100 if unit == "quintal" else 1


class MarketFilter(FarmContract):
    state: Label
    district: Label | None = None
    mandi: Label | None = None
    commodity: Label
    offset: int = Field(default=0, ge=0, le=1_000_000)
    limit: int = Field(default=25, ge=1, le=100)


class MarketPrice(FarmContract):
    state: Label
    district: Label
    mandi: Label
    commodity: Label
    variety: Label | None = None
    grade: Label | None = None
    arrival_date: date = Field(strict=False)
    minimum: Number
    maximum: Number
    modal: Number
    price_unit: MassUnit = "quintal"
    currency: Literal["INR"] = "INR"

    @model_validator(mode="after")
    def validate_price_order(self) -> "MarketPrice":
        if not self.minimum <= self.modal <= self.maximum:
            raise ValueError("Prices must be in minimum, modal, maximum order.")
        return self

    @computed_field
    @property
    def minimum_inr_per_kg(self) -> Decimal:
        return self.minimum / _kg_per_unit(self.price_unit)

    @computed_field
    @property
    def maximum_inr_per_kg(self) -> Decimal:
        return self.maximum / _kg_per_unit(self.price_unit)

    @computed_field
    @property
    def modal_inr_per_kg(self) -> Decimal:
        return self.modal / _kg_per_unit(self.price_unit)


class MarketRequest(MarketFilter):
    source_mode: Literal["prefer_live", "user_provided"] = "prefer_live"
    supplied_prices: list[MarketPrice] = Field(default_factory=list, max_length=1000)
    supplied_source: Label | None = None
    start: date | None = Field(default=None, strict=False)
    end: date | None = Field(default=None, strict=False)

    @model_validator(mode="after")
    def validate_market_request(self) -> "MarketRequest":
        if self.supplied_prices and not self.supplied_source:
            raise ValueError("Supplied prices need a source label.")
        if self.start and self.end and self.start > self.end:
            raise ValueError("Start date must precede or equal end date.")
        return self


class MarketPage(FarmContract):
    prices: list[MarketPrice]
    next_offset: int | None
    retrieved_at: datetime
    rejected_records: int = 0


class TrendPoint(FarmContract):
    day: date
    median_modal_inr_per_kg: Decimal
    row_count: int


class MarketTrend(FarmContract):
    district: str
    mandi: str
    variety: str | None
    grade: str | None
    points: list[TrendPoint]
    modal_change_inr_per_kg: Decimal | None


class MarketResult(FarmContract):
    status: Literal["available", "no_data", "unavailable"]
    source_kind: Literal["provider_reported", "user_provided"] | None
    source: str | None
    detail: str | None
    evidence: Evidence | None
    retrieved_at: datetime | None
    latest_arrival_date_on_page: date | None
    freshness_as_of_ist: date
    reported_today_records: int
    historical_records: int
    future_dated_records: int
    next_offset: int | None
    rejected_records: int
    prices: list[MarketPrice]
    trends: list[MarketTrend]
    limitation: str = (
        "Arrival dates do not include a time of day. Date filtering and trends use the returned page. "
        "Arrival date determines freshness. Retrieval time only dates the fetch. "
        "The feed is not a complete historical archive."
    )


def matches_market(query: MarketFilter, price: MarketPrice) -> bool:
    return all(
        expected is None or actual.casefold() == expected.casefold()
        for expected, actual in (
            (query.state, price.state), (query.district, price.district),
            (query.mandi, price.mandi), (query.commodity, price.commodity),
        )
    )


def build_market_result(
    request: MarketRequest, page: MarketPage | None, detail: str | None
) -> MarketResult:
    source_kind = source = retrieved_at = evidence = next_offset = None
    rejected = 0
    if page is not None:
        source_kind, source, retrieved_at, evidence = "provider_reported", AGMARKNET.title, page.retrieved_at, AGMARKNET
        prices = page.prices
        next_offset = page.next_offset
        rejected = page.rejected_records
    elif request.supplied_prices or request.source_mode == "user_provided":
        source_kind, source = "user_provided", request.supplied_source
        filtered = [price for price in request.supplied_prices if matches_market(request, price)
                    and (request.start is None or price.arrival_date >= request.start)
                    and (request.end is None or price.arrival_date <= request.end)]
        filtered.sort(key=lambda price: price.arrival_date, reverse=True)
        prices = filtered[request.offset:request.offset + request.limit]
        if len(filtered) > request.offset + request.limit:
            next_offset = request.offset + request.limit
    else:
        prices = []
    prices = sorted(
        (price for price in prices if (request.start is None or price.arrival_date >= request.start)
         and (request.end is None or price.arrival_date <= request.end)),
        key=lambda price: price.arrival_date,
        reverse=True,
    )
    groups: dict[tuple[str, str, str | None, str | None], dict[date, list[Decimal]]] = {}
    seen = set()
    for price in prices:
        identity = tuple(price.model_dump().values())
        if identity in seen:
            continue
        seen.add(identity)
        group = (price.district, price.mandi, price.variety, price.grade)
        daily = groups.setdefault(group, {})
        daily.setdefault(price.arrival_date, []).append(price.modal_inr_per_kg)
    trends = []
    for (district, mandi, variety, grade), days in groups.items():
        medians = [(day, median(prices)) for day, prices in sorted(days.items())]
        change = _money(medians[-1][1] - medians[0][1]) if len(medians) > 1 else None
        trends.append(MarketTrend(
            district=district, mandi=mandi, variety=variety, grade=grade,
            points=[TrendPoint(day=day, median_modal_inr_per_kg=_money(value), row_count=len(days[day]))
                    for day, value in medians],
            modal_change_inr_per_kg=change,
        ))
    today = india_today()
    return MarketResult(
        status="available" if prices else "no_data" if source_kind else "unavailable",
        source_kind=source_kind, source=source, detail=detail, evidence=evidence,
        retrieved_at=retrieved_at, rejected_records=rejected,
        latest_arrival_date_on_page=prices[0].arrival_date if prices else None,
        freshness_as_of_ist=today,
        reported_today_records=sum(price.arrival_date == today for price in prices),
        historical_records=sum(price.arrival_date < today for price in prices),
        future_dated_records=sum(price.arrival_date > today for price in prices),
        next_offset=next_offset, prices=prices, trends=trends,
    )


class ProductionInputs(FarmContract):
    expected_yield: Number
    yield_mass_unit: MassUnit
    yield_basis: Literal["total", "per_acre", "per_ha"]
    cultivation_cost: Number
    cost_basis: Literal["total", "per_acre", "per_ha"]


class ProfitInputs(ProductionInputs):
    price: Number
    price_unit: MassUnit
    currency: Literal["INR"] = "INR"


class ProfitScenario(ProfitInputs):
    crop: Label
    area: Positive
    area_unit: Literal["acre", "ha"]


class ProfitRequest(FarmContract):
    scenarios: list[ProfitScenario] = Field(min_length=1, max_length=20)
    price_changes_percent: list[Annotated[int, Field(ge=-100, le=1000)]] = Field(
        default_factory=lambda: [-20, -10, 10, 20], max_length=12
    )


class PriceSensitivity(FarmContract):
    price_change_percent: int
    price_inr_per_kg: Decimal
    net_profit_inr: Decimal


class ProfitResult(FarmContract):
    crop: str
    area_ha: Decimal
    expected_yield_kg: Decimal
    price_inr_per_kg: Decimal
    gross_revenue_inr: Decimal
    cultivation_cost_inr: Decimal
    net_profit_inr: Decimal
    net_profit_inr_per_ha: Decimal
    roi_percent: Decimal | None
    break_even_price_inr_per_kg: Decimal | None
    break_even_yield_kg: Decimal | None
    price_sensitivity: list[PriceSensitivity]


class ProductionTotals(FarmContract):
    area_ha: Decimal
    expected_yield_kg: Decimal
    cultivation_cost_inr: Decimal
    break_even_price_inr_per_kg: Decimal | None


def normalize_production(
    inputs: ProductionInputs, area: Decimal, area_unit: Literal["acre", "ha"],
) -> ProductionTotals:
    with localcontext(prec=50):
        area_ha = area * (ACRE_IN_HA if area_unit == "acre" else 1)
        areas = {"total": Decimal(1), "per_acre": area_ha / ACRE_IN_HA, "per_ha": area_ha}
        output = inputs.expected_yield * _kg_per_unit(inputs.yield_mass_unit) * areas[inputs.yield_basis]
        cost = inputs.cultivation_cost * areas[inputs.cost_basis]
        return ProductionTotals(
            area_ha=area_ha, expected_yield_kg=output, cultivation_cost_inr=cost,
            break_even_price_inr_per_kg=_money(cost / output) if output else None,
        )


class ProfitComparison(FarmContract):
    scenarios: list[ProfitResult]
    source: str = "user_supplied_scenario"
    ranked_by: str = "net_profit_inr_per_ha"
    limitation: str = (
        "Scenario calculations hold expected yield and costs constant across price changes. "
        "They assume all expected output is sold at the entered price."
    )


def compare_profit(request: ProfitRequest) -> ProfitComparison:
    results = [calculate_profit(scenario, request.price_changes_percent) for scenario in request.scenarios]
    return ProfitComparison(scenarios=sorted(results, key=lambda item: item.net_profit_inr_per_ha, reverse=True))


def calculate_profit(scenario: ProfitScenario, changes: list[int]) -> ProfitResult:
    with localcontext(prec=50):
        return _profit(scenario, changes)


def _profit(scenario: ProfitScenario, changes: list[int]) -> ProfitResult:
    production = normalize_production(scenario, scenario.area, scenario.area_unit)
    area_ha = production.area_ha
    output_kg = production.expected_yield_kg
    price = scenario.price / _kg_per_unit(scenario.price_unit)
    cost = production.cultivation_cost_inr
    revenue = output_kg * price
    profit = revenue - cost
    return ProfitResult(
        crop=scenario.crop, area_ha=area_ha, expected_yield_kg=output_kg,
        price_inr_per_kg=price, gross_revenue_inr=_money(revenue), cultivation_cost_inr=_money(cost),
        net_profit_inr=_money(profit), net_profit_inr_per_ha=_money(profit / area_ha),
        roi_percent=_money(profit / cost * 100) if cost else None,
        break_even_price_inr_per_kg=production.break_even_price_inr_per_kg,
        break_even_yield_kg=_money(cost / price) if price else None,
        price_sensitivity=[
            PriceSensitivity(
                price_change_percent=change, price_inr_per_kg=price * (1 + Decimal(change) / 100),
                net_profit_inr=_money(revenue * (1 + Decimal(change) / 100) - cost),
            )
            for change in changes
        ],
    )
