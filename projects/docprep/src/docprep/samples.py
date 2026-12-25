"""Byte-deterministic independent synthetic corpus (no real people or private data)."""

import json
import random
import string
from pathlib import Path
from typing import Any, cast

# Authored expected source/action units, deliberately not derived from processor output.
_KEY = [
    ("01-exact-copy.txt", "exact_duplicate", "finding:duplicate:dropped", 1),
    ("03-near-copy.txt", "near_duplicate", "finding:duplicate:dropped", 1),
    ("05-borderline-copy.txt", "near_duplicate_borderline", "review:near_duplicate_borderline", 1),
    ("06-boilerplate.html", "boilerplate", "finding:boilerplate:kept", 1),
    ("07-email.txt", "pii_email", "finding:pii_email:redacted", 1),
    ("08-phone.txt", "pii_phone", "finding:pii_phone:redacted", 1),
    ("09-card.txt", "card_number", "finding:pii_card:redacted", 1),
    ("10-secret.txt", "secret", "finding:secret:flagged", 1),
    ("11-scanned.pdf", "scanned_pdf", "quarantine:needs_ocr", 1),
    ("12-garbled.pdf", "garbled_pdf", "finding:parser_choice:kept", 1),
    ("13-columns.pdf", "two_column_pdf", "finding:columns_detected:kept", 1),
    ("14-short.txt", "too_short", "quarantine:too_short", 1),
    ("15-encoding.txt", "non_utf8_encoding", "finding:encoding_repaired:kept", 1),
    ("16-empty.txt", "empty_file", "quarantine:empty", 1),
    ("17-later.docx", "later_format", "finding:docx:kept", 2),
]


def generate_samples(root: Path) -> tuple[Path, Path]:
    """Create 60 inputs plus a separate key; refuse existing collections rather than overwrite."""
    try:
        from reportlab.pdfgen import canvas  # noqa: PLC0415 - optional samples extra
    except ImportError:
        raise ValueError("samples extra missing; run uv sync --extra samples") from None
    inputs = root / "inputs"
    if inputs.exists():
        raise ValueError("sample inputs already exist; choose a new directory")
    inputs.mkdir(parents=True)
    rng = random.Random(20261225)
    texts = [
        " ".join("".join(rng.choices(string.ascii_lowercase, k=8)) for _ in range(180))
        for _ in range(60)
    ]
    values: dict[str, bytes] = {
        "00-exact-original.txt": texts[0].encode(),
        "01-exact-copy.txt": texts[0].encode(),
        "02-near-original.txt": ("Published 2025-01-02\n" + texts[2]).encode(),
        "03-near-copy.txt": (
            "Published 2024-01-02\n" + texts[2] + " revised explanatory appendix"
        ).encode(),
        "04-borderline-original.txt": texts[4].encode(),
        "05-borderline-copy.txt": (
            " ".join(texts[4].split()[:162]) + " " + " ".join(texts[5].split()[:18])
        ).encode(),
        "06-boilerplate.html": (
            "<html><nav>Home Links Contact</nav><main><h1>Guide</h1><p>"
            + texts[6]
            + "</p></main><footer>Copyright</footer></html>"
        ).encode(),
        "07-email.txt": (texts[7] + "\nContact synthetic@example.test").encode(),
        "08-phone.txt": (texts[8] + "\nTelephone +1 (202) 555-0147").encode(),
        "09-card.txt": (texts[9] + "\nTest card 4111 1111 1111 1111").encode(),
        "10-secret.txt": (texts[10] + "\napi_key=sk-syntheticabcdefghijklmnop").encode(),
        "14-short.txt": b"A tiny synthetic memo.",
        "15-encoding.txt": (texts[15] + "\ncaf\u00e9 legacy encoding").encode("cp1252"),
        "16-empty.txt": b"",
        "17-later.docx": b"Later-phase unsupported fixture, not a runtime DOCX promise.",
    }
    for index in range(18, 60):
        values[f"{index:02d}-clean.md"] = (f"# Synthetic guide {index}\n" + texts[index]).encode()
    for name, data in values.items():
        (inputs / name).write_bytes(data)
    native = cast(Any, canvas)
    for name in ("11-scanned.pdf", "12-garbled.pdf", "13-columns.pdf"):
        pdf = native.Canvas(str(inputs / name), invariant=1, pageCompression=0, pagesize=(612, 792))
        pdf.setTitle("Synthetic corpus")
        pdf.setAuthor("DocPrep")
        if name == "12-garbled.pdf":
            # Bad alphabetic-word ratio is real parser-quality evidence.
            for index in range(22):
                pdf.drawString(40, 740 - index * 22, "123456 987654 456789 654321 234567")
        elif name == "13-columns.pdf":
            for index in range(16):
                pdf.drawString(35, 740 - index * 22, f"Left synthetic topic {index}")
                pdf.drawString(345, 740 - index * 22, f"Right synthetic topic {index}")
        pdf.showPage()
        pdf.save()
    key_path = root / "answer_key.json"
    key_path.write_text(
        json.dumps(
            [
                {"source": source, "problem": problem, "check": check, "phase": phase}
                for source, problem, check, phase in _KEY
            ],
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return inputs, key_path
