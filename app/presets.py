"""Curated international target cities (with IANA timezones & Overpass bboxes) and niches."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class CityPreset:
    """Target city metadata for Overpass discovery and timezone-aware sending."""

    key: str
    city: str
    region: str
    country_code: str
    country_name: str
    timezone: str
    # Overpass bounding box: (south, west, north, east)
    bbox: tuple[float, float, float, float]


@dataclass(frozen=True)
class NichePreset:
    """High-ticket business niche mapped to OpenStreetMap tag filters."""

    key: str
    label: str
    # Each tuple is (osm_tag_key, osm_tag_value) combined with OR in Overpass
    osm_tags: tuple[tuple[str, str], ...]
    typical_value_hint: str


INTERNATIONAL_CITIES: dict[str, CityPreset] = {
    # United States
    "us_austin": CityPreset("us_austin", "Austin", "TX", "US", "United States", "America/Chicago", (30.13, -97.94, 30.52, -97.56)),
    "us_miami": CityPreset("us_miami", "Miami", "FL", "US", "United States", "America/New_York", (25.66, -80.34, 25.92, -80.12)),
    "us_new_york": CityPreset("us_new_york", "New York", "NY", "US", "United States", "America/New_York", (40.66, -74.05, 40.85, -73.85)),
    "us_los_angeles": CityPreset("us_los_angeles", "Los Angeles", "CA", "US", "United States", "America/Los_Angeles", (33.94, -118.49, 34.18, -118.15)),
    "us_chicago": CityPreset("us_chicago", "Chicago", "IL", "US", "United States", "America/Chicago", (41.75, -87.78, 42.02, -87.58)),
    "us_denver": CityPreset("us_denver", "Denver", "CO", "US", "United States", "America/Denver", (39.61, -105.11, 39.84, -104.80)),
    "us_seattle": CityPreset("us_seattle", "Seattle", "WA", "US", "United States", "America/Los_Angeles", (47.50, -122.44, 47.73, -122.24)),
    "us_boston": CityPreset("us_boston", "Boston", "MA", "US", "United States", "America/New_York", (42.26, -71.19, 42.40, -70.98)),
    "us_dallas": CityPreset("us_dallas", "Dallas", "TX", "US", "United States", "America/Chicago", (32.66, -96.95, 32.95, -96.65)),
    "us_atlanta": CityPreset("us_atlanta", "Atlanta", "GA", "US", "United States", "America/New_York", (33.65, -84.53, 33.89, -84.29)),
    # United Kingdom
    "gb_london": CityPreset("gb_london", "London", "Greater London", "GB", "United Kingdom", "Europe/London", (51.40, -0.25, 51.60, 0.08)),
    "gb_manchester": CityPreset("gb_manchester", "Manchester", "Greater Manchester", "GB", "United Kingdom", "Europe/London", (53.40, -2.35, 53.55, -2.14)),
    "gb_birmingham": CityPreset("gb_birmingham", "Birmingham", "West Midlands", "GB", "United Kingdom", "Europe/London", (52.40, -2.01, 52.56, -1.78)),
    "gb_edinburgh": CityPreset("gb_edinburgh", "Edinburgh", "Scotland", "GB", "United Kingdom", "Europe/London", (55.89, -3.33, 56.00, -3.08)),
    "gb_bristol": CityPreset("gb_bristol", "Bristol", "South West", "GB", "United Kingdom", "Europe/London", (51.40, -2.68, 51.51, -2.50)),
    # Canada
    "ca_toronto": CityPreset("ca_toronto", "Toronto", "ON", "CA", "Canada", "America/Toronto", (43.58, -79.55, 43.82, -79.22)),
    "ca_vancouver": CityPreset("ca_vancouver", "Vancouver", "BC", "CA", "Canada", "America/Vancouver", (49.20, -123.22, 49.32, -123.02)),
    "ca_calgary": CityPreset("ca_calgary", "Calgary", "AB", "CA", "Canada", "America/Edmonton", (50.90, -114.23, 51.18, -113.90)),
    # Australia
    "au_sydney": CityPreset("au_sydney", "Sydney", "NSW", "AU", "Australia", "Australia/Sydney", (-33.96, 151.08, -33.76, 151.31)),
    "au_melbourne": CityPreset("au_melbourne", "Melbourne", "VIC", "AU", "Australia", "Australia/Melbourne", (-37.92, 144.85, -37.72, 145.10)),
    "au_brisbane": CityPreset("au_brisbane", "Brisbane", "QLD", "AU", "Australia", "Australia/Brisbane", (-27.56, 152.94, -27.38, 153.14)),
    "au_perth": CityPreset("au_perth", "Perth", "WA", "AU", "Australia", "Australia/Perth", (-32.04, 115.75, -31.86, 115.96)),
    # Europe
    "nl_amsterdam": CityPreset("nl_amsterdam", "Amsterdam", "North Holland", "NL", "Netherlands", "Europe/Amsterdam", (52.31, 4.78, 52.43, 5.01)),
    "ie_dublin": CityPreset("ie_dublin", "Dublin", "Leinster", "IE", "Ireland", "Europe/Dublin", (53.27, -6.38, 53.41, -6.13)),
    "ch_zurich": CityPreset("ch_zurich", "Zurich", "ZH", "CH", "Switzerland", "Europe/Zurich", (47.32, 8.46, 47.43, 8.61)),
    "ch_geneva": CityPreset("ch_geneva", "Geneva", "GE", "CH", "Switzerland", "Europe/Zurich", (46.17, 6.10, 46.24, 6.19)),
    "de_berlin": CityPreset("de_berlin", "Berlin", "Berlin", "DE", "Germany", "Europe/Berlin", (52.42, 13.24, 52.59, 13.56)),
    "de_munich": CityPreset("de_munich", "Munich", "Bavaria", "DE", "Germany", "Europe/Berlin", (48.08, 11.46, 48.20, 11.67)),
    "fr_paris": CityPreset("fr_paris", "Paris", "Ile-de-France", "FR", "France", "Europe/Paris", (48.81, 2.25, 48.90, 2.42)),
    "es_madrid": CityPreset("es_madrid", "Madrid", "Community of Madrid", "ES", "Spain", "Europe/Madrid", (40.37, -3.76, 40.48, -3.62)),
    "es_barcelona": CityPreset("es_barcelona", "Barcelona", "Catalonia", "ES", "Spain", "Europe/Madrid", (41.35, 2.10, 41.44, 2.23)),
    "it_milan": CityPreset("it_milan", "Milan", "Lombardy", "IT", "Italy", "Europe/Rome", (45.42, 9.12, 45.51, 9.25)),
    "pt_lisbon": CityPreset("pt_lisbon", "Lisbon", "Lisbon", "PT", "Portugal", "Europe/Lisbon", (38.69, -9.22, 38.78, -9.09)),
    "be_brussels": CityPreset("be_brussels", "Brussels", "Brussels", "BE", "Belgium", "Europe/Brussels", (50.80, 4.30, 50.89, 4.44)),
    "at_vienna": CityPreset("at_vienna", "Vienna", "Vienna", "AT", "Austria", "Europe/Vienna", (48.16, 16.29, 48.26, 16.46)),
    "se_stockholm": CityPreset("se_stockholm", "Stockholm", "Stockholm", "SE", "Sweden", "Europe/Stockholm", (59.29, 17.96, 59.38, 18.14)),
    "dk_copenhagen": CityPreset("dk_copenhagen", "Copenhagen", "Capital Region", "DK", "Denmark", "Europe/Copenhagen", (55.64, 12.48, 55.72, 12.63)),
    "no_oslo": CityPreset("no_oslo", "Oslo", "Oslo", "NO", "Norway", "Europe/Oslo", (59.88, 10.67, 59.96, 10.83)),
    "lu_luxembourg": CityPreset("lu_luxembourg", "Luxembourg", "Luxembourg", "LU", "Luxembourg", "Europe/Luxembourg", (49.58, 6.08, 49.64, 6.17)),
    # Middle East & Asia-Pacific
    "ae_dubai": CityPreset("ae_dubai", "Dubai", "Dubai", "AE", "United Arab Emirates", "Asia/Dubai", (25.06, 55.12, 25.27, 55.38)),
    "ae_abudhabi": CityPreset("ae_abudhabi", "Abu Dhabi", "Abu Dhabi", "AE", "United Arab Emirates", "Asia/Dubai", (24.40, 54.32, 24.53, 54.48)),
    "qa_doha": CityPreset("qa_doha", "Doha", "Doha", "QA", "Qatar", "Asia/Qatar", (25.23, 51.45, 25.36, 51.58)),
    "sg_singapore": CityPreset("sg_singapore", "Singapore", "Central", "SG", "Singapore", "Asia/Singapore", (1.26, 103.75, 1.38, 103.92)),
    "nz_auckland": CityPreset("nz_auckland", "Auckland", "Auckland", "NZ", "New Zealand", "Pacific/Auckland", (-36.93, 174.69, -36.80, 174.86)),
    "nz_wellington": CityPreset("nz_wellington", "Wellington", "Wellington", "NZ", "New Zealand", "Pacific/Auckland", (-41.33, 174.73, -41.25, 174.82)),
    "hk_hong_kong": CityPreset("hk_hong_kong", "Hong Kong", "Hong Kong", "HK", "Hong Kong", "Asia/Hong_Kong", (22.25, 114.12, 22.34, 114.23)),
    "cn_shanghai": CityPreset("cn_shanghai", "Shanghai", "Shanghai", "CN", "China", "Asia/Shanghai", (31.14, 121.38, 31.30, 121.56)),
    "cn_beijing": CityPreset("cn_beijing", "Beijing", "Beijing", "CN", "China", "Asia/Shanghai", (39.84, 116.30, 39.99, 116.49)),
    "cn_shenzhen": CityPreset("cn_shenzhen", "Shenzhen", "Guangdong", "CN", "China", "Asia/Shanghai", (22.49, 113.90, 22.60, 114.12)),
    "cn_guangzhou": CityPreset("cn_guangzhou", "Guangzhou", "Guangdong", "CN", "China", "Asia/Shanghai", (23.08, 113.22, 23.18, 113.38)),
    "tw_taipei": CityPreset("tw_taipei", "Taipei", "Taipei", "TW", "Taiwan", "Asia/Taipei", (25.00, 121.48, 25.09, 121.59)),
    "jp_tokyo": CityPreset("jp_tokyo", "Tokyo", "Tokyo", "JP", "Japan", "Asia/Tokyo", (35.62, 139.65, 35.74, 139.81)),
    "kr_seoul": CityPreset("kr_seoul", "Seoul", "Seoul", "KR", "South Korea", "Asia/Seoul", (37.49, 126.92, 37.59, 127.08)),
    # More North America & UK
    "ca_montreal": CityPreset("ca_montreal", "Montreal", "QC", "CA", "Canada", "America/Toronto", (45.45, -73.68, 45.57, -73.51)),
    "ca_ottawa": CityPreset("ca_ottawa", "Ottawa", "ON", "CA", "Canada", "America/Toronto", (45.36, -75.80, 45.46, -75.61)),
    "us_san_francisco": CityPreset("us_san_francisco", "San Francisco", "CA", "US", "United States", "America/Los_Angeles", (37.71, -122.52, 37.82, -122.36)),
    "us_phoenix": CityPreset("us_phoenix", "Phoenix", "AZ", "US", "United States", "America/Phoenix", (33.36, -112.20, 33.58, -111.94)),
    "us_houston": CityPreset("us_houston", "Houston", "TX", "US", "United States", "America/Chicago", (29.65, -95.55, 29.88, -95.25)),
    "us_san_diego": CityPreset("us_san_diego", "San Diego", "CA", "US", "United States", "America/Los_Angeles", (32.68, -117.26, 32.88, -117.04)),
    "gb_leeds": CityPreset("gb_leeds", "Leeds", "West Yorkshire", "GB", "United Kingdom", "Europe/London", (53.75, -1.65, 53.85, -1.46)),
    "gb_glasgow": CityPreset("gb_glasgow", "Glasgow", "Scotland", "GB", "United Kingdom", "Europe/London", (55.82, -4.35, 55.90, -4.16)),
    # More Europe
    "pl_warsaw": CityPreset("pl_warsaw", "Warsaw", "Masovia", "PL", "Poland", "Europe/Warsaw", (52.16, 20.90, 52.30, 21.12)),
    "pl_krakow": CityPreset("pl_krakow", "Krakow", "Lesser Poland", "PL", "Poland", "Europe/Warsaw", (50.02, 19.86, 50.10, 20.02)),
    "cz_prague": CityPreset("cz_prague", "Prague", "Prague", "CZ", "Czech Republic", "Europe/Prague", (50.03, 14.34, 50.13, 14.54)),
    "fi_helsinki": CityPreset("fi_helsinki", "Helsinki", "Uusimaa", "FI", "Finland", "Europe/Helsinki", (60.15, 24.84, 60.24, 25.06)),
    "gr_athens": CityPreset("gr_athens", "Athens", "Attica", "GR", "Greece", "Europe/Athens", (37.94, 23.68, 38.04, 23.79)),
    "hu_budapest": CityPreset("hu_budapest", "Budapest", "Budapest", "HU", "Hungary", "Europe/Budapest", (47.45, 18.98, 47.56, 19.14)),
    "ro_bucharest": CityPreset("ro_bucharest", "Bucharest", "Bucharest", "RO", "Romania", "Europe/Bucharest", (44.38, 26.02, 44.49, 26.18)),
    "it_rome": CityPreset("it_rome", "Rome", "Lazio", "IT", "Italy", "Europe/Rome", (41.84, 12.41, 41.95, 12.56)),
    "de_hamburg": CityPreset("de_hamburg", "Hamburg", "Hamburg", "DE", "Germany", "Europe/Berlin", (53.50, 9.88, 53.62, 10.10)),
    "de_frankfurt": CityPreset("de_frankfurt", "Frankfurt", "Hesse", "DE", "Germany", "Europe/Berlin", (50.07, 8.58, 50.16, 8.74)),
    "nl_rotterdam": CityPreset("nl_rotterdam", "Rotterdam", "South Holland", "NL", "Netherlands", "Europe/Amsterdam", (51.88, 4.40, 51.96, 4.55)),
    "tr_istanbul": CityPreset("tr_istanbul", "Istanbul", "Istanbul", "TR", "Turkey", "Europe/Istanbul", (40.96, 28.88, 41.10, 29.12)),
    # Middle East & Africa
    "sa_riyadh": CityPreset("sa_riyadh", "Riyadh", "Riyadh", "SA", "Saudi Arabia", "Asia/Riyadh", (24.62, 46.60, 24.80, 46.80)),
    "sa_jeddah": CityPreset("sa_jeddah", "Jeddah", "Makkah", "SA", "Saudi Arabia", "Asia/Riyadh", (21.48, 39.10, 21.64, 39.24)),
    "il_tel_aviv": CityPreset("il_tel_aviv", "Tel Aviv", "Tel Aviv", "IL", "Israel", "Asia/Jerusalem", (32.04, 34.74, 32.12, 34.82)),
    "za_cape_town": CityPreset("za_cape_town", "Cape Town", "Western Cape", "ZA", "South Africa", "Africa/Johannesburg", (-34.02, 18.36, -33.86, 18.54)),
    "za_johannesburg": CityPreset("za_johannesburg", "Johannesburg", "Gauteng", "ZA", "South Africa", "Africa/Johannesburg", (-26.26, 27.95, -26.06, 28.14)),
    "ke_nairobi": CityPreset("ke_nairobi", "Nairobi", "Nairobi", "KE", "Kenya", "Africa/Nairobi", (-1.34, 36.74, -1.22, 36.88)),
    "gh_accra": CityPreset("gh_accra", "Accra", "Greater Accra", "GH", "Ghana", "Africa/Accra", (5.53, -0.26, 5.65, -0.12)),
    "ma_casablanca": CityPreset("ma_casablanca", "Casablanca", "Casablanca-Settat", "MA", "Morocco", "Africa/Casablanca", (33.53, -7.68, 33.62, -7.54)),
    "eg_cairo": CityPreset("eg_cairo", "Cairo", "Cairo", "EG", "Egypt", "Africa/Cairo", (29.98, 31.18, 30.12, 31.34)),
    # Latin America
    "mx_mexico_city": CityPreset("mx_mexico_city", "Mexico City", "CDMX", "MX", "Mexico", "America/Mexico_City", (19.34, -99.22, 19.47, -99.09)),
    "mx_monterrey": CityPreset("mx_monterrey", "Monterrey", "Nuevo Leon", "MX", "Mexico", "America/Monterrey", (25.62, -100.40, 25.74, -100.24)),
    "br_sao_paulo": CityPreset("br_sao_paulo", "Sao Paulo", "SP", "BR", "Brazil", "America/Sao_Paulo", (-23.64, -46.72, -23.48, -46.56)),
    "br_rio": CityPreset("br_rio", "Rio de Janeiro", "RJ", "BR", "Brazil", "America/Sao_Paulo", (-23.02, -43.30, -22.88, -43.16)),
    "co_bogota": CityPreset("co_bogota", "Bogota", "Bogota", "CO", "Colombia", "America/Bogota", (4.58, -74.14, 4.74, -74.02)),
    "co_medellin": CityPreset("co_medellin", "Medellin", "Antioquia", "CO", "Colombia", "America/Bogota", (6.18, -75.62, 6.30, -75.52)),
    "cl_santiago": CityPreset("cl_santiago", "Santiago", "RM", "CL", "Chile", "America/Santiago", (-33.50, -70.70, -33.38, -70.56)),
    "ar_buenos_aires": CityPreset("ar_buenos_aires", "Buenos Aires", "CABA", "AR", "Argentina", "America/Argentina/Buenos_Aires", (-34.66, -58.50, -34.55, -58.36)),
    # South & Southeast Asia
    "in_bengaluru": CityPreset("in_bengaluru", "Bengaluru", "Karnataka", "IN", "India", "Asia/Kolkata", (12.88, 77.52, 13.04, 77.68)),
    "in_mumbai": CityPreset("in_mumbai", "Mumbai", "Maharashtra", "IN", "India", "Asia/Kolkata", (19.00, 72.80, 19.16, 72.92)),
    "my_kuala_lumpur": CityPreset("my_kuala_lumpur", "Kuala Lumpur", "KL", "MY", "Malaysia", "Asia/Kuala_Lumpur", (3.08, 101.64, 3.20, 101.76)),
    "th_bangkok": CityPreset("th_bangkok", "Bangkok", "Bangkok", "TH", "Thailand", "Asia/Bangkok", (13.68, 100.46, 13.82, 100.62)),
    "ph_manila": CityPreset("ph_manila", "Manila", "Metro Manila", "PH", "Philippines", "Asia/Manila", (14.52, 120.96, 14.66, 121.08)),
    "id_jakarta": CityPreset("id_jakarta", "Jakarta", "Jakarta", "ID", "Indonesia", "Asia/Jakarta", (-6.28, 106.76, -6.14, 106.90)),
}


NICHES: dict[str, NichePreset] = {
    "dentist": NichePreset(
        key="dentist",
        label="Dentists & Dental Clinics",
        osm_tags=(("amenity", "dentist"), ("healthcare", "dentist")),
        typical_value_hint="High patient LTV; online booking & mobile trust convert strongly.",
    ),
    "med_spa": NichePreset(
        key="med_spa",
        label="Med-Spas & Aesthetics Clinics",
        osm_tags=(("shop", "beauty"), ("leisure", "spa"), ("healthcare", "clinic")),
        typical_value_hint="Visual brand & instant booking are critical for high-ticket treatments.",
    ),
    "law_firm": NichePreset(
        key="law_firm",
        label="Law Firms & Attorneys",
        osm_tags=(("office", "lawyer"),),
        typical_value_hint="Trust, authority, and fast mobile contact forms drive consultation leads.",
    ),
    "accountant": NichePreset(
        key="accountant",
        label="Accountants & Tax Advisors",
        osm_tags=(("office", "accountant"), ("office", "tax_advisor")),
        typical_value_hint="Outdated websites hurt credibility with high-value B2B clients.",
    ),
    "roofer_contractor": NichePreset(
        key="roofer_contractor",
        label="Roofers & Home Contractors",
        osm_tags=(("craft", "roofer"), ("craft", "builder"), ("craft", "carpenter")),
        typical_value_hint="High job value; clean quote forms and project galleries win jobs.",
    ),
    "plumber": NichePreset(
        key="plumber",
        label="Plumbers",
        osm_tags=(("craft", "plumber"),),
        typical_value_hint="Emergency mobile visitors bounce fast from slow or non-mobile sites.",
    ),
    "hvac": NichePreset(
        key="hvac",
        label="HVAC & Heating",
        osm_tags=(("craft", "hvac"), ("craft", "heating_engineer")),
        typical_value_hint="Big ticket installations; trust badges & fast quote CTAs boost calls.",
    ),
    "real_estate": NichePreset(
        key="real_estate",
        label="Real Estate Agencies",
        osm_tags=(("office", "estate_agent"),),
        typical_value_hint="Listing showcase and lead-capture speed directly affect commissions.",
    ),
    "boutique_hotel": NichePreset(
        key="boutique_hotel",
        label="Boutique Hotels & Guesthouses",
        osm_tags=(("tourism", "hotel"), ("tourism", "guest_house")),
        typical_value_hint="Direct-booking sites save them 15-20% OTA commission fees.",
    ),
    "salon_spa": NichePreset(
        key="salon_spa",
        label="Hair Salons & Day Spas",
        osm_tags=(("shop", "hairdresser"), ("shop", "massage")),
        typical_value_hint="Many rely solely on Instagram and lose Google search bookings.",
    ),
    "interior_design": NichePreset(
        key="interior_design",
        label="Interior Designers & Architects",
        osm_tags=(("office", "architect"), ("shop", "interior_decoration")),
        typical_value_hint="Design-led businesses instantly value a crisp, modern portfolio site.",
    ),
    "clinic": NichePreset(
        key="clinic",
        label="Private Health & Physio Clinics",
        osm_tags=(("amenity", "clinic"), ("healthcare", "physiotherapist"), ("healthcare", "chiropractor")),
        typical_value_hint="Patients check mobile speed, services, and booking friction first.",
    ),
    "restaurant": NichePreset(
        key="restaurant",
        label="Independent Restaurants",
        osm_tags=(("amenity", "restaurant"),),
        typical_value_hint="HTML menus, reservations, and mobile speed outperform slow PDF menus.",
    ),
    "gym_fitness": NichePreset(
        key="gym_fitness",
        label="Gyms, Pilates & Fitness Studios",
        osm_tags=(("leisure", "fitness_centre"), ("leisure", "sports_centre")),
        typical_value_hint="Trial-class signups and clear schedules convert local search traffic.",
    ),
    "auto_detailing": NichePreset(
        key="auto_detailing",
        label="Auto Detailing, Ceramic Coating & PPF",
        osm_tags=(("shop", "car_repair"), ("amenity", "car_wash")),
        typical_value_hint="High-ticket ceramic/PPF packages convert fast when pricing & booking are clear.",
    ),
    "wedding_events": NichePreset(
        key="wedding_events",
        label="Wedding Planners, Catering & Event Decor",
        osm_tags=(("craft", "caterer"), ("shop", "florist"), ("office", "event_management")),
        typical_value_hint="$1k–$5k+ event bookings; owner-operated with fast WhatsApp & DM replies.",
    ),
    "photography_studio": NichePreset(
        key="photography_studio",
        label="Photography & Creative Production Studios",
        osm_tags=(("craft", "photographer"), ("shop", "photo")),
        typical_value_hint="Visual portfolio & direct session booking win high-margin clients.",
    ),
}


def get_city_preset(key: str) -> CityPreset | None:
    """Return a CityPreset by key, or None if not found."""
    return INTERNATIONAL_CITIES.get(key)


def get_niche_preset(key: str) -> NichePreset | None:
    """Return a NichePreset by key, or None if not found."""
    return NICHES.get(key)


def get_timezone_for_city(country_code: str, city_name: str) -> str | None:
    """Look up IANA timezone for a preset city by country code + city name."""
    cc = country_code.strip().upper()
    target = city_name.strip().lower()
    for preset in INTERNATIONAL_CITIES.values():
        if preset.country_code == cc and preset.city.lower() == target:
            return preset.timezone
    return None


def list_presets() -> dict[str, list[dict[str, Any]]]:
    """Serialize all curated city and niche presets for API responses."""
    return {
        "cities": [
            {
                **asdict(c),
                "bbox": list(c.bbox),
            }
            for c in INTERNATIONAL_CITIES.values()
        ],
        "niches": [
            {
                "key": n.key,
                "label": n.label,
                "osm_tags": [list(t) for t in n.osm_tags],
                "typical_value_hint": n.typical_value_hint,
            }
            for n in NICHES.values()
        ],
    }
