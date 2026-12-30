"""Named APDUs for deliberate, single-command exploration.

These are examples, not an automatic card scan.  The UI should let the user
inspect and edit one command before passing it to the selected RRG client.
"""

from __future__ import annotations

from dataclasses import dataclass

from .apdu import normalize_apdu_hex


@dataclass(frozen=True)
class ApduTemplate:
    name: str
    apdu_hex: str
    description: str


APDU_TEMPLATES = (
    ApduTemplate("Select PPSE", "00A404000E325041592E5359532E444446303100",
                 "Select the contactless payment directory (2PAY.SYS.DDF01)."),
    ApduTemplate("Select Visa AID", "00A4040007A000000003101000",
                 "Select the common Visa application identifier."),
    ApduTemplate("Select Mastercard AID", "00A4040007A000000004101000",
                 "Select the common Mastercard application identifier."),
    ApduTemplate("Select CB AID", "00A4040007A000000042101000",
                 "Select the common Cartes Bancaires application identifier."),
    ApduTemplate("GPO empty PDOL", "80A8000002830000",
                 "Request processing options with an empty PDOL value."),
    ApduTemplate("Read SFI 1 record 1", "00B2010C00",
                 "Read record 1 from short file identifier 1."),
    ApduTemplate("Read SFI 2 record 1", "00B2011400",
                 "Read record 1 from short file identifier 2."),
    ApduTemplate("Read SFI 1 record 2", "00B2020C00",
                 "Read record 2 from short file identifier 1."),
    ApduTemplate("Get ATC", "80CA9F3600",
                 "Request the application transaction counter (tag 9F36)."),
    ApduTemplate("Get PIN try counter", "80CA9F1700",
                 "Request the PIN try counter (tag 9F17)."),
    ApduTemplate("Get challenge", "0084000008",
                 "Request eight challenge bytes."),
)


def template_by_name(name: str) -> ApduTemplate:
    """Return one exact named template, rejecting unknown names."""
    for template in APDU_TEMPLATES:
        if template.name == name:
            return template
    raise ValueError(f"Unknown APDU template: {name}")


assert all(normalize_apdu_hex(item.apdu_hex) == item.apdu_hex for item in APDU_TEMPLATES)
