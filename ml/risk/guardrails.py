"""Payment-specific guardrails (PLAN §3.5). They only ever RAISE the model's tier."""

from __future__ import annotations

TIERS = ("low", "medium", "high")


def tier_for(score: float, low: float = 0.30, high: float = 0.70) -> str:
    if score > high:
        return "high"
    if score >= low:
        return "medium"
    return "low"


def max_tier(*tiers: str) -> str:
    return max(tiers, key=TIERS.index)


def guardrail_tier(flags: dict) -> tuple[str, list[str]]:
    """Minimum tier implied by what the change touches, with the reasons."""
    reasons = []
    money, schema = bool(flags.get("money_path")), bool(flags.get("schema_change"))
    if money and schema:
        return "high", ["touches the money path and the database schema"]
    tier = "low"
    if money:
        tier, reasons = "medium", reasons + ["touches the money path (settlement / recon / gate / money helpers)"]
    if schema:
        tier, reasons = "medium", reasons + ["changes the database schema"]
    if flags.get("infra_change"):
        tier = max_tier(tier, "medium")
        reasons.append("changes deployment / pipeline infrastructure")
    return tier, reasons
