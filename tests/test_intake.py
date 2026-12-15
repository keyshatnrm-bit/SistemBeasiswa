"""Generated fixtures only; never use survey files or the configured application DB."""
import csv
import io

import pytest


def test_csv_staging_preserves_zero_and_orders_dynamic_fields():
    from app.intake import stage_upload

    specs = [{"code": code, "scales": [{"type": "range", "integer": False, "min": 0,
              "max": 10, "min_inclusive": True, "max_inclusive": True, "score": 1}]}
             for code in ("C1", "NEW")]
    data = b"\xef\xbb\xbf NEW , consent ,id_alternatif,C1\r\n7,YA,A001,0\r\n"
    records = stage_upload("test.csv", data, specs)
    assert records == [(2, "A001", {"C1": "0", "NEW": "7"})]
