import math


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in kilometres between two WGS84 points."""
    r = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return round(r * c, 2)


UNIT_TO_KG_FACTORS = {
    "kg": 1.0,
    "portions": 0.4,  # documented assumption: ~400g average meal portion
    "items": 0.25,    # documented assumption: ~250g average packaged/bakery item
}


def to_kg(quantity: float, unit: str) -> float:
    """Convert supported units to kilograms using explicit documented factors."""
    factor = UNIT_TO_KG_FACTORS.get(unit.lower(), 1.0)
    return round(max(0.0, float(quantity)) * factor, 2)
