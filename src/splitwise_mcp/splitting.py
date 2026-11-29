"""
Split calculation: turn a total and a split ratio into exact dollar owed shares.

Pure functions with no I/O, so the logic is easy to test and shared by the
client, the tool handlers, and the batch push tool.

Supported ``split_ratio`` forms:

- ``"X/Y"``: integer percentages for the payer and the partner, X + Y = 100
  (``"50/50"``, ``"75/25"``, ``"100/0"``).
- ``"payer:X,partner:Y"``: exact dollar shares that must sum to the total
  within one cent (leading ``$``, whitespace and key order are tolerated).
  The key names are configurable through ``payer_name`` / ``partner_name``.

Rounding rule: owed shares are whole cents and always sum exactly to the
total. When a percentage split does not divide evenly, the leftover cent(s)
go to the person named by ``remainder_to`` (``"partner"`` by default, or
``"payer"``): the other person's share is rounded down and the remainder
person owes the rest.
"""

from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Dict, Tuple

CENT = Decimal("0.01")
REMAINDER_CHOICES = ("partner", "payer")


def to_cents(amount) -> Decimal:
    """Convert a number or numeric string to a Decimal rounded to cents."""
    try:
        value = Decimal(str(amount))
    except InvalidOperation:
        raise ValueError(f"Invalid amount: {amount!r}")
    if not value.is_finite():
        raise ValueError(f"Invalid amount: {amount!r}")
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def calculate_split(
    amount,
    split_ratio: str,
    payer_name: str = "payer",
    partner_name: str = "partner",
    remainder_to: str = "partner",
) -> Tuple[float, float]:
    """
    Calculate (payer_owed, partner_owed) for ``amount`` under ``split_ratio``.

    Both shares are rounded to cents and sum exactly to ``amount``.

    Raises:
        ValueError: If the ratio is malformed, does not reconcile with the
            amount, or ``remainder_to`` is not "partner" or "payer".
    """
    if remainder_to not in REMAINDER_CHOICES:
        raise ValueError(
            f"Invalid remainder_to: {remainder_to!r}. Use 'partner' or 'payer'"
        )

    if ":" in split_ratio:
        payer_owed, partner_owed = _exact_split(
            amount, split_ratio, payer_name, partner_name, remainder_to
        )
    else:
        payer_owed, partner_owed = _percent_split(amount, split_ratio, remainder_to)
    return (float(payer_owed), float(partner_owed))


def _percent_split(amount, split_ratio: str, remainder_to: str) -> Tuple[Decimal, Decimal]:
    try:
        parts = split_ratio.split("/")
        if len(parts) != 2:
            raise ValueError(f"Invalid split ratio format: {split_ratio}")
        payer_pct = int(parts[0])
        partner_pct = int(parts[1])
        if payer_pct < 0 or partner_pct < 0 or payer_pct + partner_pct != 100:
            raise ValueError(f"Split ratio must sum to 100: {split_ratio}")
    except ValueError:
        raise ValueError(
            f"Invalid split ratio: {split_ratio}. Use format 'X/Y' where X+Y=100"
        )

    total = to_cents(amount)

    if remainder_to == "partner":
        # Round the payer's share down; the partner absorbs any leftover cent.
        payer_owed = (total * payer_pct / 100).quantize(CENT, rounding=ROUND_FLOOR)
        partner_owed = total - payer_owed
    else:
        partner_owed = (total * partner_pct / 100).quantize(CENT, rounding=ROUND_FLOOR)
        payer_owed = total - partner_owed
    return (payer_owed, partner_owed)


def _exact_split(
    amount,
    split_ratio: str,
    payer_name: str,
    partner_name: str,
    remainder_to: str,
) -> Tuple[Decimal, Decimal]:
    hint = (
        f"Use format '{payer_name}:X,{partner_name}:Y' with dollar amounts "
        "that sum to the expense amount"
    )
    names = (payer_name.lower(), partner_name.lower())
    shares: Dict[str, Decimal] = {}

    for raw_part in split_ratio.split(","):
        part = raw_part.strip()
        if not part:
            continue
        if ":" not in part:
            raise ValueError(f"Invalid split ratio: {split_ratio}. Segment '{part}' has no ':'. {hint}")
        name, _, value = part.partition(":")
        name = name.strip().lower()
        value = value.strip()
        if value.startswith("$"):
            value = value[1:].strip()
        if name not in names:
            raise ValueError(f"Invalid split ratio: {split_ratio}. Unknown person '{name}'. {hint}")
        if name in shares:
            raise ValueError(f"Invalid split ratio: {split_ratio}. Duplicate share for '{name}'. {hint}")
        try:
            share = Decimal(value)
        except InvalidOperation:
            raise ValueError(f"Invalid split ratio: {split_ratio}. Share for '{name}' is not a number: '{value}'. {hint}")
        if not share.is_finite():
            raise ValueError(f"Invalid split ratio: {split_ratio}. Share for '{name}' is not a finite number: '{value}'. {hint}")
        if share < 0:
            raise ValueError(f"Invalid split ratio: {split_ratio}. Share for '{name}' is negative: {share}. {hint}")
        shares[name] = share.quantize(CENT, rounding=ROUND_HALF_UP)

    missing = [n for n in names if n not in shares]
    if missing:
        raise ValueError(f"Invalid split ratio: {split_ratio}. Missing share for {', '.join(missing)}. {hint}")

    payer_owed = shares[names[0]]
    partner_owed = shares[names[1]]
    total = to_cents(amount)
    share_sum = payer_owed + partner_owed

    if abs(share_sum - total) > CENT:
        raise ValueError(
            f"Split shares do not match amount: {payer_name}={payer_owed} + {partner_name}={partner_owed} "
            f"= {share_sum}, but amount is {total} (difference {share_sum - total})"
        )

    # Any 1-cent gap goes to the remainder person so shares sum exactly to total.
    if remainder_to == "partner":
        partner_owed = total - payer_owed
        if partner_owed < 0:
            raise ValueError(
                f"Split shares do not match amount: {payer_name}={payer_owed} exceeds amount {total}"
            )
    else:
        payer_owed = total - partner_owed
        if payer_owed < 0:
            raise ValueError(
                f"Split shares do not match amount: {partner_name}={partner_owed} exceeds amount {total}"
            )
    return (payer_owed, partner_owed)
