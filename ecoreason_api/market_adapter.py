from datetime import UTC, datetime

from ecoreason_api.climate import INDIA_TIME
from ecoreason_api.market import MarketFilter, MarketPage, MarketPrice, matches_market
from ecoreason_api.providers import ProviderUnavailable
from ecoreason_api.upstream import MARKET_URL, UpstreamJSON


class DataGovMarketProvider:
    def __init__(self, http: UpstreamJSON) -> None:
        self._http = http

    async def fetch(self, key: str) -> MarketPage:
        query = MarketFilter.model_validate_json(key)
        filters = {
            field: value for field, value in (
                ("state", query.state), ("district", query.district),
                ("market", query.mandi), ("commodity", query.commodity),
            ) if value is not None
        }
        payload = await self._http.get(MARKET_URL, {
            "format": "json", "offset": query.offset, "limit": query.limit,
            **{f"filters[{field}]": value for field, value in filters.items()},
        })
        if (not isinstance(payload, dict) or not isinstance(payload.get("records"), list)
                or payload.get("status", "ok") not in ("ok", "success", 200)):
            raise ProviderUnavailable("Data.gov.in did not return a usable market page.")
        records = payload["records"]
        if len(records) > query.limit:
            raise ProviderUnavailable("Data.gov.in returned a page larger than requested.")

        prices = []
        rejected = 0
        now = datetime.now(UTC)
        reporting_date = now.astimezone(INDIA_TIME).date()
        for record in records:
            try:
                price = MarketPrice(
                    state=record["state"],
                    district=record["district"],
                    mandi=record["market"],
                    commodity=record["commodity"],
                    variety=record.get("variety") or None,
                    grade=record.get("grade") or None,
                    arrival_date=datetime.strptime(record["arrival_date"], "%d/%m/%Y").date(),
                    minimum=record["min_price"],
                    maximum=record["max_price"],
                    modal=record["modal_price"],
                    price_unit="quintal",
                )
            except (AttributeError, KeyError, TypeError, ValueError):
                rejected += 1
                continue
            if price.arrival_date <= reporting_date and matches_market(query, price):
                prices.append(price)
            else:
                rejected += 1

        if records and not prices:
            raise ProviderUnavailable("Data.gov.in returned no valid matching market records on this page.")
        consumed = query.offset + len(records)
        total = payload.get("total")
        if isinstance(total, str) and total.isascii() and total.isdecimal() and len(total) < 16:
            total = int(total)
        has_more = len(records) == query.limit
        if type(total) is int and total >= consumed:
            has_more = consumed < total
        return MarketPage(
            prices=prices, retrieved_at=now,
            next_offset=consumed if records and has_more and consumed <= 1_000_000 else None,
            rejected_records=rejected,
        )
