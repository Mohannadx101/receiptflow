"""Simple store-name rules for auto-categorization. Users can always change the category."""
CATEGORIES = ["Groceries", "Food", "Transport", "Pharmacy", "Shopping", "Other"]

RULES = {
    "Pharmacy": ["pharmacy", "pharma", "ezaby", "seif", "misr pharm", "drug", "صيدلية", "صيدليات", "العزبي", "سيف"],
    "Groceries": ["carrefour", "spinneys", "seoudi", "kazyon", "metro market", "hyper", "supermarket",
                  "market", "grocery", "gourmet", "khair zaman", "oscar", "كارفور", "سعودي", "كازيون",
                  "ماركت", "هايبر", "بقالة", "خير زمان"],
    "Food": ["restaurant", "cafe", "café", "coffee", "starbucks", "costa", "mcdonald", "kfc", "burger",
             "pizza", "hardee", "subway", "bakery", "grill", "kitchen", "مطعم", "كافيه", "قهوة", "مخبز", "فول", "كشري"],
    "Transport": ["uber", "careem", "indrive", "didi", "swvl", "fuel", "petrol", "gas station", "wataniya",
                  "chillout", "mobil", "shell", "parking", "metro ticket", "اوبر", "كريم", "بنزين", "وطنية", "موقف"],
    "Shopping": ["mall", "zara", "h&m", "lc waikiki", "defacto", "ikea", "amazon", "noon", "b.tech",
                 "2b", "raya", "jumia", "store", "shop", "مول", "محل"],
}


def categorize(store):
    name = (store or "").lower()
    if not name:
        return "Other"
    for category, words in RULES.items():          # Pharmacy first: "pharmacy store" is a pharmacy
        if any(w in name for w in words):
            return category
    return "Other"
