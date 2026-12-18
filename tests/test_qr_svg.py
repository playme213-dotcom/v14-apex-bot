import hashlib

import pytest

from live.qr_svg import qr_matrix, qr_svg


@pytest.mark.parametrize(("payload", "size", "digest"), [
    ("TJRyW3nnn4qP6nB7x4z6r9c3xGjM2Q8sBv", 29,
     "74ae561701b9cb0470bd3a24f1d3e88a7c2c80856ca19b98870b42283bac80d3"),
    ("hello world", 21,
     "851bd1031e2539fc5e015f26d9096341dd6514602a440a5806dd968b7c1c2355"),
])
def test_qr_matrix_matches_reference_encoder(payload, size, digest):
    matrix = qr_matrix(payload)
    rows = "\n".join("".join("1" if cell else "0" for cell in row) for row in matrix)
    assert len(matrix) == size
    assert hashlib.sha256(rows.encode()).hexdigest() == digest


def test_qr_svg_contains_quiet_zone_and_path():
    svg = qr_svg("TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t")
    assert svg.startswith("<svg ")
    assert "aria-label=\"TRON deposit address QR code\"" in svg
    assert "<rect width=\"37\" height=\"37\" fill=\"#fff\"/>" in svg
    assert "<path d=\"M" in svg


def test_qr_rejects_oversized_payload():
    with pytest.raises(ValueError, match="too long"):
        qr_matrix("X" * 300)
