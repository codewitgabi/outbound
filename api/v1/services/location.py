import re

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.v1.models.location import Location

_TOKEN_RE = re.compile(r"[,\s]+")


class LocationService:
    """The only place location/IATA lookups happen — deterministic, DB-backed ground truth."""

    async def search(self, db: AsyncSession, query: str, limit: int = 10) -> list[Location]:
        query = query.strip()
        if not query:
            return []

        # A bare 3-letter code is exact and exclusive — resolving it via substring
        # matching against city/country names causes false positives (e.g. "FRA"
        # is also a substring of "France" and "San Francisco").
        if len(query) == 3 and query.isalpha():
            exact = await db.scalar(select(Location).where(Location.iata_code == query.upper()))
            if exact:
                return [exact]

        tokens = [t for t in _TOKEN_RE.split(query) if len(t) >= 2]
        if not tokens:
            return []

        # Broad candidate pool: any row matching at least one token anywhere.
        conditions = [
            or_(Location.city.ilike(f"%{t}%"), Location.country.ilike(f"%{t}%")) for t in tokens
        ]
        stmt = select(Location).where(or_(*conditions)).limit(200)
        candidates = (await db.execute(stmt)).scalars().all()
        if not candidates:
            return []

        # Rank by how many tokens each row actually satisfies, so a combined query
        # like "Frankfurt, Germany" or "FRA, Germany" resolves to the one place
        # matching on both city and country, not every row matching just one token
        # (e.g. every other country containing "land", or "France" for "FRA").
        def score(loc: Location) -> int:
            city, country = loc.city.lower(), loc.country.lower()
            return sum(1 for t in tokens if t.lower() in city or t.lower() in country)

        scored = sorted(candidates, key=score, reverse=True)
        top_score = score(scored[0])
        if top_score == 0:
            return []

        best = [loc for loc in scored if score(loc) == top_score]
        best.sort(key=lambda loc: (loc.country, loc.city))
        return best[:limit]

    async def get_by_iata_code(self, db: AsyncSession, iata_code: str) -> Location | None:
        stmt = select(Location).where(Location.iata_code == iata_code.upper())
        return await db.scalar(stmt)


location_service = LocationService()
