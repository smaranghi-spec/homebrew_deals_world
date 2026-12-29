"""Deal classifier, relevance filter, price/coupon extractor, and quality scorer."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlparse

from ..models import RawDeal, SourceConfig
from .affiliate import strip_www


# Strong negative filters to exclude video game console modding & macOS Homebrew CLI
NEGATIVE_KEYWORDS: tuple[str, ...] = (
    "nintendo",
    "wii ",
    "wiiu",
    "3ds",
    "ps vita",
    "psvita",
    "playstation",
    "xbox",
    "switch cfw",
    "jailbreak",
    "gameboy",
    "emulator",
    "macos",
    "brew install",
    "homebrew formula",
    "homebrew cask",
    "d&d",
    "dnd",
    "dungeons & dragons",
    "dungeon master",
    "5e ",
    "pathfinder",
    "tabletop rpg",
    "warhammer",
)

HOMEBREW_KEYWORDS: tuple[str, ...] = (
    # Core terms (EN + DE + IT + FR + ES + NL)
    "homebrew",
    "home brew",
    "homebrewing",
    "home brewing",
    "beer brewing",
    "all-grain",
    "all grain",
    "bierbrauen",
    "braukessel",
    "gäreimer",
    "zapfanlage",
    "bierzapfanlage",
    "birra fatta in casa",
    "kit birra",
    "fermentatore",
    "fermentatori",
    "pentola birra",
    "pentola per produzione birra",
    "impianto birra",
    "birrificazione",
    "malti luppolati",
    "malto",
    "luppolo",
    "luppoli",
    "lievito per birra",
    "lievito per sidro",
    "tappatrice",
    "imbottigliatrice",
    "mosto",
    "bacbrewing",
    "brasserie maison",
    "brassage",
    "cuve de brassage",
    "kit biere",
    "kit bière",
    "cerveza casera",
    "kit cerveza",
    "bierbrouwen",
    "brouwketel",
    "vergistingsvat",
    # Popular brands & all-in-one systems
    "grainfather",
    "brewzilla",
    "robobrew",
    "anvil foundry",
    "ss brewtech",
    "spike brewing",
    "blichmann",
    "kegland",
    "fermzilla",
    "digiboil",
    "klarstein mundschenk",
    "klarstein brauheld",
    "speidel braumeister",
    "clawhammer supply",
    "northern brewer",
    "morebeer",
    "brewhardware",
    "yakima valley hops",
    "williams brewing",
    "brouwland",
    "braumarkt",
    "the malt miller",
    # Equipment & parts
    "corny keg",
    "cornelius keg",
    "ball lock",
    "pin lock",
    "kegerator",
    "keezer",
    "intertap",
    "nukatap",
    "perlick",
    "co2 regulator",
    "beer line",
    "duotight",
    "evabarrier",
    "wort chiller",
    "plate chiller",
    "immersion chiller",
    "mash tun",
    "brew kettle",
    "boil kettle",
    "grain mill",
    "malt mill",
    "sparge",
    "refractometer",
    "hydrometer",
    "tilt hydrometer",
    "rapt pill",
    "ispindel",
    "plaato",
    "inkbird",
    "glycol chiller",
    "conical fermenter",
    "carboy",
    "demijohn",
    "airlock",
    "blowoff",
    "auto-siphon",
    "bottling wand",
    "bottle capper",
    "swing top bottle",
    "star san",
    "starsan",
    "pbw cleaner",
    "yeast starter",
    "stir plate",
    "erlenmeyer",
    # Ingredients
    "pellet hops",
    "cryo hops",
    "hop pellets",
    "liquid yeast",
    "dry yeast",
    "lallemand",
    "fermentis",
    "wyeast",
    "white labs",
    "omega yeast",
    "malt extract",
    "maris otter",
    "pilsner malt",
    "dextrose",
    "campden",
    "yeast nutrient",
    "mead making",
    "cider making",
    "winemaking",
)

DEAL_SIGNAL_KEYWORDS: tuple[str, ...] = (
    "% off",
    "percent off",
    "sale",
    "deal",
    "discount",
    "clearance",
    "promo",
    "coupon",
    "voucher",
    "code ",
    "code:",
    "price drop",
    "lowest price",
    "all-time low",
    "bargain",
    "steal",
    "bogo",
    "flash sale",
    "free shipping",
    "save $",
    "save €",
    "save £",
    "save up to",
    "reduced",
    "markdown",
    "bundle deal",
    "rabatt",
    "angebot",
    "sconto",
    "sconti",
    "offerta",
    "offerte",
    "promozion",
    "outlet",
    "saldi",
    "black friday",
)

TOP_BRANDS: tuple[str, ...] = (
    "grainfather",
    "brewzilla",
    "kegland",
    "fermzilla",
    "ss brewtech",
    "spike brewing",
    "blichmann",
    "anvil",
    "inkbird",
    "tilt",
    "rapt pill",
    "nukatap",
    "intertap",
    "perlick",
    "yakima valley",
    "morebeer",
    "northern brewer",
    "speidel",
)

CATEGORY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "kegging",
        (
            "keg",
            "kegerator",
            "keezer",
            "co2",
            "regulator",
            "faucet",
            "tap",
            "nukatap",
            "intertap",
            "perlick",
            "ball lock",
            "pin lock",
            "duotight",
            "evabarrier",
            "draft",
            "shank",
            "manifold",
            "nitro",
            "growler",
            "picnic tap",
        ),
    ),
    (
        "fermentation",
        (
            "ferment",
            "fermzilla",
            "fermentatore",
            "fermentatori",
            "isobarico",
            "isobarici",
            "carboy",
            "conical",
            "unitank",
            "spunding",
            "glycol",
            "temp control",
            "temperature controller",
            "inkbird",
            "airlock",
            "demijohn",
            "yeast starter",
            "stir plate",
            "heating wrap",
            "chamber",
        ),
    ),
    (
        "measuring",
        (
            "hydrometer",
            "refractometer",
            "tilt ",
            "rapt pill",
            "ispindel",
            "plaato",
            "thermometer",
            "ph meter",
            "scale",
            "digital gauge",
            "sensor",
        ),
    ),
    (
        "ingredients",
        (
            "hops",
            "hop ",
            "pellet",
            "cryo",
            "malt",
            "malti",
            "luppolo",
            "luppoli",
            "lievito",
            "lieviti",
            "sidro",
            "grain",
            "yeast",
            "fermentis",
            "lallemand",
            "wyeast",
            "white labs",
            "omega yeast",
            "extract",
            "lme",
            "dme",
            "honey",
            "nutrient",
            "recipe kit",
            "ingredient kit",
            "water chemistry",
            "gypsum",
        ),
    ),
    (
        "bottling",
        (
            "bottle",
            "bottling",
            "capper",
            "tappatrice",
            "imbottigliatrice",
            "tappi",
            "crown cap",
            "swing top",
            "star san",
            "starsan",
            "pbw",
            "sanitizer",
            "cleaner",
            "siphon",
            "auto-siphon",
            "can seamer",
            "canning",
            "brush",
            "drying tree",
        ),
    ),
    (
        "kits",
        (
            "starter kit",
            "brewing kit",
            "beer kit",
            "mead kit",
            "cider kit",
            "book",
            "handbook",
            "guide",
            "gift",
            "deluxe kit",
        ),
    ),
    (
        "equipment",
        (
            "grainfather",
            "brewzilla",
            "robobrew",
            "foundry",
            "digiboil",
            "braumeister",
            "mundschenk",
            "kettle",
            "mash tun",
            "chiller",
            "mill",
            "pump",
            "burner",
            "propane",
            "induction",
            "brew bag",
            "biab",
            "sparge",
            "all-in-one",
            "tri-clamp",
            "triclamp",
            "stainless",
        ),
    ),
)

PRICE_REGEX = re.compile(
    r"(?P<currency>US\$|CA\$|AU\$|A\$|C\$|€|£|\$)\s?(?P<amount>\d{1,5}(?:[.,]\d{2})?)"
    r"|(?P<amount_post>\d{1,5}(?:[.,]\d{2})?)\s?(?P<currency_post>€|EUR|USD|GBP|CAD|AUD)",
    re.IGNORECASE,
)

DISCOUNT_REGEX = re.compile(
    r"(?:(?:save|take|get|extra)\s+(?:up\s+to\s+)?(?P<pct_save>\d{1,2})\s*%)"
    r"|(?:(?:up\s+to\s+|extra\s+)?(?P<pct>\d{1,2})\s*%\s*(?:off|discount|rabatt|sconto))",
    re.IGNORECASE,
)

COUPON_REGEX = re.compile(
    r"(?:promo\s+code|coupon\s+code|discount\s+code|use\s+code|code)\s*[:#]?\s*['\"]?([A-Z0-9][A-Z0-9_-]{3,19})['\"]?",
    re.IGNORECASE,
)

TLD_REGION_MAP: dict[str, str] = {
    ".co.uk": "UK",
    ".uk": "UK",
    ".de": "EU",
    ".fr": "EU",
    ".it": "IT",
    ".es": "EU",
    ".nl": "EU",
    ".be": "EU",
    ".eu": "EU",
    ".at": "EU",
    ".pl": "EU",
    ".ca": "CA",
    ".com.au": "AU",
    ".au": "AU",
    ".co.nz": "AU",
}

US_MERCHANT_DOMAINS: set[str] = {
    "morebeer.com",
    "northernbrewer.com",
    "homebrewing.org",
    "brewhardware.com",
    "williamsbrewing.com",
    "yakimavalleyhops.com",
    "kegconnection.com",
    "kegfactory.com",
    "ssbrewtech.com",
    "spikebrewing.com",
    "anvilbrewing.com",
    "amazon.com",
}


@dataclass
class ClassificationResult:
    accepted: bool
    reject_reason: Optional[str]
    category: str
    region: str
    score: int
    price_text: Optional[str] = None
    original_price_text: Optional[str] = None
    discount_percent: Optional[int] = None
    coupon_code: Optional[str] = None
    currency: Optional[str] = None


def _normalize_currency(symbol: str) -> str:
    s = symbol.upper().strip()
    if s in {"$", "US$", "USD"}:
        return "USD"
    if s in {"€", "EUR"}:
        return "EUR"
    if s in {"£", "GBP"}:
        return "GBP"
    if s in {"CA$", "C$", "CAD"}:
        return "CAD"
    if s in {"AU$", "A$", "AUD"}:
        return "AUD"
    return "USD"


def extract_prices(text: str) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Extract (deal_price, original_price, currency) from title/summary."""
    matches: list[tuple[str, float, str]] = []
    for m in PRICE_REGEX.finditer(text):
        raw_cur = m.group("currency") or m.group("currency_post") or "$"
        raw_amt = m.group("amount") or m.group("amount_post") or ""
        if not raw_amt:
            continue
        try:
            numeric = float(raw_amt.replace(",", "."))
        except ValueError:
            continue
        if numeric <= 0 or numeric > 99999:
            continue
        cur = _normalize_currency(raw_cur)
        formatted = f"{raw_cur.strip()}{raw_amt}" if m.group("currency") else f"{raw_amt} {raw_cur.strip()}"
        matches.append((formatted, numeric, cur))

    if not matches:
        return None, None, None
    if len(matches) == 1:
        return matches[0][0], None, matches[0][2]

    # When two prices exist (e.g. "$299 (was $399)"), lower is typically deal price
    first, second = matches[0], matches[1]
    if first[1] < second[1] and second[1] <= first[1] * 3.5:
        return first[0], second[0], first[2]
    if second[1] < first[1] and first[1] <= second[1] * 3.5:
        return second[0], first[0], second[2]
    return first[0], None, first[2]


def extract_discount_percent(text: str) -> Optional[int]:
    m = DISCOUNT_REGEX.search(text)
    if not m:
        return None
    raw_pct = m.group("pct_save") or m.group("pct")
    if not raw_pct:
        return None
    pct = int(raw_pct)
    return pct if 5 <= pct <= 95 else None


def extract_coupon_code(text: str) -> Optional[str]:
    m = COUPON_REGEX.search(text)
    if not m:
        return None
    code = m.group(1).upper()
    if code in {"HERE", "LINK", "BELOW", "FREE", "SALE", "DEAL", "CODE", "WITH", "FROM", "THIS", "YOUR"}:
        return None
    return code


def detect_category(text: str, default_category: Optional[str] = None) -> str:
    lower = text.lower()
    best_cat = default_category or "equipment"
    best_hits = 0
    for cat, keywords in CATEGORY_RULES:
        hits = sum(1 for kw in keywords if kw in lower)
        if hits > best_hits:
            best_hits = hits
            best_cat = cat
    return best_cat


def detect_region(
    url: str,
    text: str,
    currency: Optional[str],
    source_region: str = "GLOBAL",
    affiliate_region: Optional[str] = None,
) -> str:
    if affiliate_region:
        return affiliate_region

    host = strip_www(urlparse(url).netloc)
    for tld, reg in TLD_REGION_MAP.items():
        if host.endswith(tld):
            return reg
    if host in US_MERCHANT_DOMAINS:
        return "US"
    if host.endswith("aliexpress.com") or host.endswith("aliexpress.us"):
        return "GLOBAL"

    lower = text.lower()
    if any(k in lower for k in ("ships worldwide", "worldwide shipping", "global shipping", "international shipping")):
        return "GLOBAL"
    if currency == "GBP":
        return "UK"
    if currency == "EUR":
        return "IT" if source_region == "IT" else "EU"
    if currency == "AUD":
        return "AU"
    if currency == "CAD":
        return "CA"

    if source_region and source_region != "GLOBAL":
        return source_region
    return "GLOBAL"


def classify_deal(
    raw: RawDeal,
    source: Optional[SourceConfig] = None,
    resolved_url: Optional[str] = None,
    affiliate_region: Optional[str] = None,
) -> ClassificationResult:
    """Filter non-homebrew / non-deal items, extract deal metadata, and score quality."""
    combined = f"{raw.title} {raw.summary}"
    lower = combined.lower()
    target_url = resolved_url or raw.url

    # 1. Exclude false-positive meanings of "homebrew" (gaming, macOS CLI, D&D)
    for neg in NEGATIVE_KEYWORDS:
        if neg in lower:
            return ClassificationResult(
                accepted=False,
                reject_reason=f"negative_keyword:{neg.strip()}",
                category="equipment",
                region=raw.region_hint,
                score=0,
            )

    require_hb = source.require_homebrew_keyword if source else True
    require_deal = source.require_deal_keyword if source else False

    has_hb_kw = any(kw in lower for kw in HOMEBREW_KEYWORDS)
    if require_hb and not has_hb_kw:
        return ClassificationResult(
            accepted=False,
            reject_reason="missing_homebrew_keyword",
            category="equipment",
            region=raw.region_hint,
            score=0,
        )

    price_text, orig_price_text, currency = extract_prices(raw.price_hint or combined)
    if not price_text and raw.price_hint:
        price_text = raw.price_hint.strip()
    discount_pct = extract_discount_percent(combined)
    coupon_code = extract_coupon_code(combined)
    has_deal_kw = any(kw in lower for kw in DEAL_SIGNAL_KEYWORDS)

    # Compute implied discount if both deal price and original price exist
    if discount_pct is None and price_text and orig_price_text:
        p1 = re.search(r"\d+(?:[.,]\d{2})?", price_text)
        p2 = re.search(r"\d+(?:[.,]\d{2})?", orig_price_text)
        if p1 and p2:
            v1 = float(p1.group(0).replace(",", "."))
            v2 = float(p2.group(0).replace(",", "."))
            if v2 > v1 > 0:
                calc = round((1.0 - (v1 / v2)) * 100)
                if 5 <= calc <= 95:
                    discount_pct = calc

    if require_deal and not (has_deal_kw or discount_pct is not None or coupon_code is not None):
        return ClassificationResult(
            accepted=False,
            reject_reason="missing_deal_signal",
            category="equipment",
            region=raw.region_hint,
            score=0,
        )

    category = detect_category(combined, default_category=raw.default_category)
    region = detect_region(
        target_url,
        combined,
        currency,
        source_region=raw.region_hint,
        affiliate_region=affiliate_region,
    )

    # Compute deal quality score (0-100)
    score = 35
    if raw.trusted_deal_feed:
        score += 18
    if has_hb_kw:
        score += 12
    if has_deal_kw:
        score += 10
    if price_text:
        score += 10
    if discount_pct is not None:
        if discount_pct >= 30:
            score += 18
        elif discount_pct >= 15:
            score += 12
        else:
            score += 6
    if coupon_code:
        score += 8
    if any(brand in lower for brand in TOP_BRANDS):
        score += 8
    if raw.image_url:
        score += 4

    score = max(0, min(100, score))

    return ClassificationResult(
        accepted=True,
        reject_reason=None,
        category=category,
        region=region,
        score=score,
        price_text=price_text,
        original_price_text=orig_price_text,
        discount_percent=discount_pct,
        coupon_code=coupon_code,
        currency=currency,
    )
