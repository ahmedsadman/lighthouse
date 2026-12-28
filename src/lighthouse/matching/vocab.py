"""Editable vocabularies for title matching (spec section 9)."""

SENIORITY: frozenset[str] = frozenset({
    "junior", "jr", "senior", "sr", "lead", "staff", "principal", "intern",
    "i", "ii", "iii", "iv", "1", "2", "3", "4", "5",
})

FILLER_WORDS: frozenset[str] = frozenset({"development", "application", "applications"})

GENERIC_WORDS: frozenset[str] = frozenset({
    "engineer", "developer", "manager", "analyst", "specialist", "assistant", "consultant",
    "lead", "officer", "coordinator", "director", "administrator", "architect", "associate",
    "designer", "technician", "representative", "executive", "supervisor", "scientist",
    "programmer", "agent", "advisor", "operator", "clerk", "planner", "producer", "strategist",
    "researcher", "owner", "head", "intern", "engineering", "technical", "support",
})

# Each group is a set of phrases that mean the same role. Edit freely.
BUILTIN_SYNONYMS: list[frozenset[str]] = [
    frozenset({"software engineer", "software developer", "swe", "sde"}),
    frozenset({"backend engineer", "backend developer", "server-side developer"}),
    frozenset({"frontend engineer", "frontend developer", "ui developer"}),
    frozenset({"full-stack engineer", "full-stack developer"}),
    frozenset({"mobile developer", "mobile engineer", "app developer"}),
    frozenset({"ios developer", "ios engineer"}),
    frozenset({"android developer", "android engineer"}),
    frozenset({"devops engineer", "site reliability engineer", "sre", "platform engineer"}),
    frozenset({"data engineer", "etl developer", "data pipeline engineer"}),
    frozenset({"data scientist", "machine learning scientist", "applied scientist"}),
    frozenset({"machine learning engineer", "ml engineer", "ai engineer"}),
    frozenset({"data analyst", "business intelligence analyst", "bi analyst"}),
    frozenset({"qa engineer", "test engineer", "quality assurance engineer", "sdet"}),
    frozenset({"security engineer", "cybersecurity engineer", "information security engineer"}),
    frozenset({"product manager", "product owner"}),
    frozenset({"ux designer", "ui/ux designer", "product designer"}),
    frozenset({"project manager", "program manager"}),
    frozenset({"registered nurse", "rn", "staff nurse"}),
    frozenset({"customer support specialist", "customer service representative", "customer support agent"}),
    frozenset({"accountant", "staff accountant"}),
    frozenset({"hr manager", "human resources manager"}),
]
