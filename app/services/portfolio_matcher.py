"""Smart niche-aware portfolio matcher using the 9 real live scanned reference websites."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class PortfolioProject:
    key: str
    name: str
    url: str
    short_description: str
    strength_note: str
    keywords: tuple[str, ...]
    niches: tuple[str, ...]
    supports_mobile_app: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


PORTFOLIO_PROJECTS: tuple[PortfolioProject, ...] = (
    PortfolioProject(
        key="spanish_eye_clinic",
        name="Spanish Eye Clinic",
        url="https://www.spanisheyeclinic.ae/",
        short_description="specialist eye clinic in Dubai covering LASIK, cataract surgery, and direct patient consultations",
        strength_note="clear treatment breakdown, specialist profiles, and straightforward consultation booking",
        keywords=("eye", "ophthalm", "lasik", "cataract", "optom", "vision", "medical", "clinic", "doctor", "patient", "health", "specialist"),
        niches=("clinic", "dentist"),
    ),
    PortfolioProject(
        key="dubai_cosmetic_surgery",
        name="Dubai Cosmetic Surgery Clinic",
        url="https://www.dubaicosmeticsurgery.com/",
        short_description="aesthetic & plastic surgery clinic featuring treatments, before/after results, hair transplant packages, and consultation booking",
        strength_note="trust-building results showcase and direct consultation request flow",
        keywords=("cosmetic", "aesthetic", "aesthetics", "surgery", "plastic", "medspa", "med-spa", "med spa", "botox", "laser", "derma", "skin", "hair transplant", "dental", "implant", "smile", "orthodont"),
        niches=("med_spa", "clinic", "dentist"),
    ),
    PortfolioProject(
        key="noa_spa",
        name="Noa Spa Abu Dhabi",
        url="https://noaspa.ae/",
        short_description="luxury massage, Moroccan bath, and wellness spa center with treatment menus, packages, and direct booking",
        strength_note="easy treatment browsing, packages, and quick booking/call journey",
        keywords=("spa", "massage", "salon", "beauty", "nail", "hair", "barber", "brow", "lash", "grooming", "wellness", "facial", "hammam", "moroccan bath", "tan", "wax"),
        niches=("salon_spa", "med_spa"),
    ),
    PortfolioProject(
        key="olaverve",
        name="Olaverve",
        url="https://olaverve.co.za/",
        short_description="5-star boutique apartments and short-let stays in Cape Town with direct booking alongside Airbnb",
        strength_note="clean visual presentation helping guests compare rooms/properties and book directly without marketplace fees",
        keywords=("hotel", "boutique", "stay", "stays", "apartment", "airbnb", "villa", "lodge", "guest", "hospitality", "resort", "real estate", "property", "properties", "lettings", "rental", "realty"),
        niches=("boutique_hotel", "real_estate"),
    ),
    PortfolioProject(
        key="house_of_limo",
        name="House Of Limo",
        url="https://limogroup.ng/",
        short_description="renewable energy, smart homes, gate automation, turnkey renovations, and interior decor site built for quote enquiries",
        strength_note="clear service showcase with a direct quote-request and WhatsApp contact path",
        keywords=("interior", "decor", "architect", "renovation", "remodel", "smart home", "automation", "solar", "energy", "roof", "roofer", "roofing", "contractor", "construction", "builder", "plumb", "hvac", "electrical", "handyman", "home improvement", "landscap"),
        niches=("interior_design", "roofer_contractor", "plumber", "hvac"),
    ),
    PortfolioProject(
        key="lolas",
        name="Lola's",
        url="https://www.lolas.co.uk/",
        short_description="UK handcrafted bakery & cake shop with online ordering for delivery and collection",
        strength_note="visual menu presentation and smooth online ordering flow",
        keywords=("bakery", "cake", "cupcake", "patisserie", "dessert", "sweet", "cafe", "coffee", "catering", "florist", "gift"),
        niches=("restaurant",),
    ),
    PortfolioProject(
        key="foodcourt",
        name="FoodCourt",
        url="https://www.getfoodcourt.com/",
        short_description="chef-prepared meal delivery brand featuring mobile ordering across web, iOS, and Android apps",
        strength_note="smooth mobile-first ordering experience built around repeat customer retention",
        keywords=("food", "delivery", "restaurant", "meal", "kitchen", "bistro", "dining", "takeaway", "app", "mobile app"),
        niches=("restaurant",),
        supports_mobile_app=True,
    ),
    PortfolioProject(
        key="simple_kneads",
        name="Simple Kneads",
        url="https://simplekneads.com/",
        short_description="artisan gluten-free sourdough e-commerce storefront with online bundles and direct-to-door delivery",
        strength_note="clean product pages, bundle offers, and seamless online checkout",
        keywords=("ecommerce", "e-commerce", "bread", "organic", "food brand", "sourdough", "grocery", "pantry", "nutrition", "supplement", "store"),
        niches=(),
    ),
    PortfolioProject(
        key="thus_essentials",
        name="Thus Essentials",
        url="https://thusessentials.com/",
        short_description="contemporary women's fashion e-commerce brand with lookbook storytelling and online shopping bag",
        strength_note="editorial brand feel with clean collection browsing and checkout",
        keywords=("fashion", "apparel", "clothing", "dress", "wear", "boutique", "jewelry", "jewellery", "luxury brand", "wardrobe", "style", "accessories"),
        niches=(),
    ),
)


def match_portfolio_project(
    *,
    niche_key: str = "",
    business_name: str = "",
    specialty: str = "",
    is_mobile_app_pitch: bool = False,
) -> PortfolioProject | None:
    """Return the single best-fitting portfolio project, or None if NONE genuinely fits.

    Strict rule: NEVER force an unrelated reference link (e.g. never show a bakery to an accountant!).
    """
    niche_low = (niche_key or "").strip().lower()
    blob = f"{specialty or ''} {business_name or ''} {niche_low.replace('_', ' ')}".lower()

    # Exact mobile-app pitch for restaurant/food always prefers FoodCourt
    if is_mobile_app_pitch and any(k in blob for k in ("restaurant", "food", "cafe", "kitchen", "delivery")):
        return next(p for p in PORTFOLIO_PROJECTS if p.key == "foodcourt")

    best_proj: PortfolioProject | None = None
    best_score = 0

    for proj in PORTFOLIO_PROJECTS:
        score = 0
        if niche_low and niche_low in proj.niches:
            score += 4
        kw_hits = 0
        for kw in proj.keywords:
            if re.search(rf"\b{re.escape(kw)}", blob):
                kw_hits += 1
        score += kw_hits * 3
        if is_mobile_app_pitch and proj.supports_mobile_app:
            score += 2

        # Disqualify accountants/lawyers/gyms when only weak unrelated words match
        if niche_low in ("accountant", "law_firm", "gym_fitness") and kw_hits < 2:
            score = 0

        if score > best_score:
            best_score = score
            best_proj = proj

    # Minimum confidence threshold — if nothing genuinely fits, attach NO link!
    if best_score < 4:
        return None
    return best_proj


def format_portfolio_proof_plain(project: PortfolioProject | None) -> str | None:
    """Return a clean plain-text description (no URL) for Step 1/2 deliverability."""
    if project is None:
        return None
    return f"{project.name} ({project.short_description} — {project.strength_note})"


def format_portfolio_proof_with_link(project: PortfolioProject | None) -> str | None:
    """Return a concise reference line with URL for Step 2/DM/Lead Profile."""
    if project is None:
        return None
    return f"{project.name} ({project.url}) — {project.short_description}"
