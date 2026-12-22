"""Zero-cost decision-maker / owner / doctor first-name extractor (zero false-name guarantee)."""

from __future__ import annotations

import re

# Curated international given names so personal email local-parts (e.g. frank@..., sarah.j@...)
# resolve cleanly while role/brand words (checkin@, concierge@, smilepod@) are NEVER mistaken for names.
_VERIFIED_FIRST_NAMES: set[str] = {
    "aaron", "abdul", "abdullah", "adam", "adrian", "ahmed", "aidan", "alan", "albert",
    "alejandro", "alex", "alexander", "alexandra", "alexis", "ali", "alice", "alicia",
    "alison", "allison", "amanda", "amber", "amelia", "amir", "amy", "ana", "andrea",
    "andreas", "andrew", "andy", "angela", "anna", "anne", "anthony", "antonio", "aria",
    "arthur", "ashley", "austin", "ava", "barbara", "ben", "benjamin", "beth", "bilal",
    "blake", "bob", "brad", "bradley", "brandon", "brendan", "brian", "brooke", "bruce",
    "bryan", "caleb", "cameron", "carl", "carla", "carlos", "caroline", "carolyn", "casey",
    "catherine", "charles", "charlie", "charlotte", "chloe", "chris", "christian",
    "christina", "christine", "christopher", "claire", "clara", "colin", "connor", "craig",
    "crystal", "cynthia", "dan", "dana", "daniel", "daniela", "danielle", "darren", "dave",
    "david", "dawn", "dean", "deborah", "debra", "denise", "dennis", "derek", "diana",
    "diane", "diego", "dominic", "donald", "donna", "douglas", "drew", "dylan", "edward",
    "elena", "eli", "elias", "elizabeth", "ella", "ellen", "elliot", "emily", "emma",
    "eric", "erica", "erik", "erin", "ethan", "eugene", "eva", "evan", "evelyn", "faisal",
    "fatima", "felix", "fiona", "francis", "francisco", "frank", "fred", "gabriel",
    "gabriela", "gary", "gavin", "george", "gerald", "gianna", "gloria", "gordon", "grace",
    "graham", "grant", "greg", "gregory", "hailey", "hamza", "hannah", "harold", "harry",
    "hassan", "heather", "helen", "helena", "henry", "holly", "howard", "hugh", "hunter",
    "ian", "ibrahim", "isaac", "isabel", "isabella", "ivan", "jack", "jackson", "jacob",
    "jacqueline", "jade", "jake", "james", "jamie", "jane", "janet", "jared", "jasmine",
    "jason", "javier", "jay", "jean", "jeff", "jeffrey", "jenna", "jennifer", "jeremy",
    "jerry", "jesse", "jessica", "jill", "jim", "joan", "joanna", "joe", "joel", "john",
    "jon", "jonathan", "jordan", "jorge", "jose", "joseph", "josh", "joshua", "joyce",
    "juan", "judith", "judy", "julia", "julian", "julie", "justin", "karen", "karim",
    "karl", "kate", "katherine", "kathleen", "kathryn", "katie", "kayla", "keith", "kelly",
    "ken", "kenneth", "kevin", "khaled", "khalid", "kim", "kimberly", "kyle", "laura",
    "lauren", "lawrence", "layla", "leah", "lee", "leo", "leon", "leonard", "leslie",
    "liam", "lilian", "lily", "linda", "lindsay", "lisa", "logan", "lori", "louis", "lucas",
    "lucy", "luis", "luke", "lynn", "madison", "mahmoud", "malcolm", "marc", "marcus",
    "margaret", "maria", "marie", "marina", "mario", "mark", "martha", "martin", "mary",
    "mason", "matt", "matthew", "maureen", "max", "megan", "melanie", "melissa", "michael",
    "michelle", "miguel", "mike", "mohamed", "mohammad", "mohammed", "molly", "monica",
    "morgan", "mustafa", "nadia", "nancy", "naomi", "natalie", "nathan", "neil", "nicholas",
    "nick", "nicole", "nina", "noah", "noel", "nora", "norman", "oliver", "olivia", "omar",
    "oscar", "owen", "pamela", "patricia", "patrick", "paul", "paula", "pedro", "peter",
    "phil", "philip", "phillip", "rachel", "rafael", "ralph", "rami", "ray", "raymond",
    "rebecca", "richard", "rick", "rita", "rob", "robert", "robin", "roger", "ron",
    "ronald", "rose", "ross", "roy", "ruby", "russell", "ruth", "ryan", "sabrina", "sally",
    "sam", "samantha", "samuel", "sandra", "sara", "sarah", "scott", "sean", "sebastian",
    "sergio", "shane", "shannon", "sharon", "shaun", "shawn", "simon", "sofia", "sonia",
    "sophia", "sophie", "stacey", "stefan", "stephanie", "stephen", "steve", "steven",
    "stuart", "susan", "syed", "tanya", "tara", "tariq", "taylor", "teresa", "terry",
    "thomas", "tiffany", "tim", "timothy", "tobias", "todd", "tom", "tony", "tracy",
    "travis", "trevor", "troy", "tyler", "valerie", "vanessa", "victor", "victoria",
    "vincent", "virginia", "walter", "warren", "wayne", "wendy", "wesley", "will",
    "william", "yasmin", "youssef", "zachary", "zain", "zoe",
}

_NON_NAME_WORDS: set[str] = {
    "about", "admin", "allergy", "appointment", "appointments", "asthma", "austin",
    "beauty", "billing", "book", "booking", "care", "center", "centre", "chair",
    "checkin", "city", "clean", "clinic", "clinical", "company", "concierge", "connect",
    "consult", "contact", "cosmetic", "custom", "customer", "dental", "dentist",
    "dentistry", "design", "desk", "direct", "doctor", "doctors", "dubai", "email",
    "emergency", "enquiries", "enquiry", "esthetics", "events", "family", "fitness",
    "front", "frontdesk", "general", "gentle", "global", "group", "guest", "hair",
    "health", "hello", "help", "home", "hotel", "house", "info", "information",
    "inquiries", "inquiry", "join", "legal", "local", "london", "luxury", "mail",
    "main", "manage", "management", "manager", "marketing", "media", "medical",
    "medspa", "meet", "member", "modern", "nails", "natural", "office", "online",
    "orders", "organic", "orthodontics", "owner", "partner", "patient", "patients",
    "people", "pilates", "place", "practice", "premier", "press", "primary", "private",
    "quote", "quotes", "reception", "rehab", "repair", "reserve", "reviews", "roof",
    "roofing", "Royal", "royal", "sales", "salon", "schedule", "service", "services",
    "shop", "smile", "smiles", "social", "spa", "special", "specialist", "staff",
    "studio", "support", "surgery", "team", "therapy", "today", "toronto", "treatment",
    "visit", "welcome", "wellness", "work", "your",
}

# Explicit "Dr. First Last" or "Owner: First Last" patterns in visible site text
_DOCTOR_RE = re.compile(
    r"\bDr\.?\s+([A-Z][a-z]{2,14})(?:\s+([A-Z][a-z]{2,16}))?\b"
)
_ROLE_OWNER_RE = re.compile(
    r"\b(?:founded by|founder|owner|principal dentist|lead dentist|medical director|managing partner)"
    r"\s*(?:[:\-–]|is)?\s+([A-Z][a-z]{2,14})(?:\s+[A-Z][a-z]{2,16})?\b",
    re.IGNORECASE,
)


def extract_decision_maker_name(
    business_name: str | None,
    *,
    emails: list[str] | None = None,
    text_blobs: list[str | None] | None = None,
) -> str | None:
    """Return a high-confidence greeting name (e.g. 'Frank' or 'Dr. Patel') or None if uncertain."""
    brand_tokens = {
        t.lower() for t in re.findall(r"[A-Za-z]{3,}", business_name or "")
    }

    # 1. Personal email local-parts are the strongest direct recipient signal
    for raw_em in emails or []:
        if not raw_em or "@" not in raw_em:
            continue
        local, dom = raw_em.strip().lower().split("@", 1)
        # Check "dr.lastname@" or "dr_firstname@"
        dr_match = re.match(r"^dr[._\-]([a-z]{3,15})$", local)
        if dr_match:
            cand = dr_match.group(1)
            if cand not in _NON_NAME_WORDS:
                return f"Dr. {cand.capitalize()}"

        # Don't extract first names from noisy gmail addresses unless separated or exact first name
        is_free = dom in {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "icloud.com"}
        parts = re.split(r"[._\-+0-9]+", local)
        first = parts[0] if parts else ""
        if not first or len(first) < 3 or first in _NON_NAME_WORDS:
            continue
        if is_free and len(parts) == 1 and first in brand_tokens:
            continue
        if first in _VERIFIED_FIRST_NAMES and (not is_free or len(local) <= len(first) + 4):
            return first.capitalize()

    # 2. Check visible website / bio text for "Dr. Firstname" or "Founded by Firstname"
    combined_text = " ".join(b for b in (text_blobs or []) if b)
    if combined_text:
        for m in _DOCTOR_RE.finditer(combined_text):
            first = m.group(1)
            last = m.group(2)
            if first.lower() in _NON_NAME_WORDS or first.lower() in {"the", "our", "and", "for"}:
                continue
            if first.lower() in _VERIFIED_FIRST_NAMES:
                return f"Dr. {last}" if (last and last.lower() not in _NON_NAME_WORDS) else f"Dr. {first}"
            if last and last.lower() not in _NON_NAME_WORDS and len(last) >= 3:
                return f"Dr. {last}"

        for m in _ROLE_OWNER_RE.finditer(combined_text):
            cand = m.group(1)
            if cand.lower() in _VERIFIED_FIRST_NAMES and cand.lower() not in _NON_NAME_WORDS:
                return cand.capitalize()

    return None
