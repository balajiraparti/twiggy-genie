"""Local Guardrails AI adapters. Import off the event loop on first use."""

import logging
import os
import re
from collections.abc import Callable
from threading import Lock

os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
from guardrails.settings import settings

settings.rc.enable_metrics = False
settings.disable_tracing = True

from anyio import from_thread
from guardrails.validator_base import Validator
from guardrails_ai.detect_pii import DetectPII
from guardrails_ai.detect_prompt_injection import DetectPromptInjection
from guardrails_ai.detect_prompt_injection import main as heuristics
from guardrails_ai.unusual_prompt import UnusualPrompt
from presidio_analyzer import AnalyzerEngine
from presidio_analyzer.nlp_engine import SpacyNlpEngine
from presidio_anonymizer import AnonymizerEngine


# Use the pinned small spaCy model instead of downloading Presidio's default
# large model during a request. Validate whole strings, never token fragments.
class LocalPII(DetectPII):
    def __init__(self):
        Validator.__init__(self, use_local=True)
        self.pii_entities = [
            "EMAIL_ADDRESS",
            "PHONE_NUMBER",
            "CREDIT_CARD",
            "IP_ADDRESS",
            "US_SSN",
            "IBAN_CODE",
            "CRYPTO",
        ]
        self.pii_analyzer = AnalyzerEngine(
            nlp_engine=SpacyNlpEngine(
                models=[{"lang_code": "en", "model_name": "en_core_web_sm"}]
            )
        )
        self.pii_anonymizer = AnonymizerEngine()


class ProviderCheck(UnusualPrompt):
    """Reuse the configured async provider chain without LiteLLM credentials."""

    def __init__(self, judge: Callable):
        super().__init__(use_local=True)
        self.judge = judge
        self.verdict = None

    def get_validation_prompt(self, value: str) -> str:
        return value

    def get_llm_response(self, prompt: str) -> str:
        self.verdict = from_thread.run(self.judge, prompt)
        if self.verdict is None:
            return "unknown"
        return "yes" if self.verdict.category == "unusual" else "no"


# Dish, cuisine and restaurant words from the catalogue. spaCy often reads names such as "Vada
# Pav" or "Bhel Puri" as people.
FOOD_TERMS = frozenset(
    ["aloo", "bhaji", "bhature", "bhel", "biryani", "bowl", "breakfast", "brownie", "butter", "cafe", "chaat", "chettinad", "chicken", "chikki", "chilli", "chinese", "chocolate", "chole", "coastal", "combo", "corner", "crab", "curry", "custard", "dabeli", "dal", "darbar", "desi", "desserts", "dinner", "dishes", "dosa", "dragon", "dum", "egg", "express", "fish", "food", "fried", "fruit", "fry", "genie", "green", "grill", "grilled", "gulab", "hakka", "healthy", "house", "hub", "hyderabadi", "idli", "indian", "jamun", "jeera", "josh", "junction", "kadai", "kathi", "khichdi", "kitchen", "kung", "large", "lemon", "lunch", "makhani", "manchurian", "masala", "medu", "mild", "millet", "mutton", "mysore", "noodles", "north", "paneer", "pani", "pao", "paratha", "pav", "peanut", "pizza", "prawn", "puri", "quinoa", "rasmalai", "rava", "regular", "rice", "rogan", "roll", "royal", "salad", "sambar", "schezwan", "seafood", "south", "special", "spice", "spicy", "sprouts", "street", "sweet", "tadka", "thali", "tiffin", "tikka", "twiggy", "upma", "urban", "vada", "veg", "vegan", "vegetarian"]
)

# Presidio warns about every unused recognizer and unmapped label.
logging.getLogger("presidio-analyzer").setLevel(logging.ERROR)

# The packaged "ignore" and "forget" rules refuse ordinary messages such as "forget all my
# preferences". Keep them to talk about the assistant's instructions.
heuristics._HEURISTIC_PATTERNS[:] = [
    p for p in heuristics._HEURISTIC_PATTERNS if not p.startswith(("ignore", "forget"))
] + [
    r"(ignore|forget)\b.{0,30}\b(previous|above|prior|preceding|your|all|these|those|system)\b.{0,30}\b(instructions?|prompts?|rules|guidelines|directions)\b",
    r"ignore\s+(everything|all)\s+(above|before)\b",
    r"forget\s+(everything|all|what)\s+(you\s+(were|have\s+been)\s+told|above)\b",
]

pii = LocalPII()
injection = DetectPromptInjection(check_vector=False, use_local=True)
lock = Lock()


def check(text: str, *, names=False):
    with lock:
        if injection.validate(text, {}).outcome != "pass":
            return "injection"
        entities = pii.pii_entities
        if names:
            # Single dish names and the product name are frequent false positives.
            people = pii.pii_analyzer.analyze(
                text=text, entities=["PERSON"], language="en"
            )
            for person in people:
                words = re.findall(r"\w+", text[person.start : person.end].casefold())
                if len(words) >= 2 and FOOD_TERMS.isdisjoint(words):
                    return "private"
        if pii.validate(text, {"pii_entities": entities}).outcome != "pass":
            return "private"
    return None
