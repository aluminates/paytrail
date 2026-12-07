"""Send the scanned Form 168 PDF (data/gold/uploads/F168/form168_scan.pdf) through SIE OCR page by page
and print the rows the Form 168 parser reads. SIE_MODE=live calls SIE (needs SIE_API_KEY or SIE_BASE_URL);
mock mode answers from the gold answer key.

  make data && SIE_MODE=live python scripts/smoke_pdf.py [path/to/scan.pdf]
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from paytrail.deductions.form168 import parse  # noqa: E402
from paytrail.read.pipeline import read_photo  # noqa: E402
from paytrail.read.sie_client import flush_calls, get_gateway  # noqa: E402
from paytrail.settings import get_settings  # noqa: E402


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "gold" / "uploads" / "F168" / "form168_scan.pdf"
    if not path.exists():
        sys.exit(f"{path} not found: run `make data` first")
    print(f"SIE_MODE={get_settings().sie_mode}; file {path.name}; OCR model {get_gateway().k.model('ocr')}")
    started = time.perf_counter()
    result = read_photo(get_gateway(), path.read_bytes(), mime="application/pdf")
    print(f"method {result.method}; doc type {result.doc_type}; {len(result.text)} characters; "
          f"{time.perf_counter() - started:.1f}s; problems: {result.problems or 'none'}")
    parsed = parse(result.text)
    for row in parsed.rows:
        print(f"  {row['tan']}  {row['payment_date']}  {row['tax_year']} {row['quarter']}  TDS {row['tds'] / 100:,.2f}")
    print(f"{len(parsed.rows)} rows; by TAN and quarter: {parsed.by_tan_quarter()}; problems: {parsed.problems or 'none'}")
    flush_calls()


if __name__ == "__main__":
    main()
