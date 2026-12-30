"""Dependency-free QR Code Model 2 SVG encoder for short payment payloads."""
from __future__ import annotations

from typing import Iterable


_RS_BLOCKS_M = {
    1: ((1, 26, 16),),
    2: ((1, 44, 28),),
    3: ((1, 70, 44),),
    4: ((2, 50, 32),),
    5: ((2, 67, 43),),
    6: ((4, 43, 27),),
    7: ((4, 49, 31),),
    8: ((2, 60, 38), (2, 61, 39)),
    9: ((3, 58, 36), (2, 59, 37)),
    10: ((4, 69, 43), (1, 70, 44)),
}

_ALIGNMENT_POSITIONS = {
    1: (),
    2: (6, 18),
    3: (6, 22),
    4: (6, 26),
    5: (6, 30),
    6: (6, 34),
    7: (6, 22, 38),
    8: (6, 24, 42),
    9: (6, 26, 46),
    10: (6, 28, 50),
}

_EXP = [0] * 512
_LOG = [0] * 256
_value = 1
for _index in range(255):
    _EXP[_index] = _value
    _LOG[_value] = _index
    _value <<= 1
    if _value & 0x100:
        _value ^= 0x11D
for _index in range(255, 512):
    _EXP[_index] = _EXP[_index - 255]


def _gf_mul(left: int, right: int) -> int:
    if left == 0 or right == 0:
        return 0
    return _EXP[_LOG[left] + _LOG[right]]


def _poly_multiply(left: list[int], right: list[int]) -> list[int]:
    result = [0] * (len(left) + len(right) - 1)
    for left_index, left_value in enumerate(left):
        if left_value == 0:
            continue
        for right_index, right_value in enumerate(right):
            if right_value:
                result[left_index + right_index] ^= _gf_mul(left_value, right_value)
    while len(result) > 1 and result[0] == 0:
        result.pop(0)
    return result


def _generator_polynomial(degree: int) -> list[int]:
    result = [1]
    for exponent in range(degree):
        result = _poly_multiply(result, [1, _EXP[exponent]])
    return result


def _reed_solomon(data: list[int], degree: int) -> list[int]:
    generator = _generator_polynomial(degree)
    remainder = list(data) + [0] * degree
    for index in range(len(data)):
        coefficient = remainder[index]
        if coefficient == 0:
            continue
        for offset in range(1, len(generator)):
            remainder[index + offset] ^= _gf_mul(generator[offset], coefficient)
    return remainder[-degree:]


def _append_bits(bits: list[int], value: int, length: int) -> None:
    for shift in range(length - 1, -1, -1):
        bits.append((value >> shift) & 1)


def _data_codewords(data: bytes, version: int) -> list[int]:
    specification = _RS_BLOCKS_M[version]
    blocks = [
        (total_count, data_count)
        for count, total_count, data_count in specification
        for _ in range(count)
    ]
    capacity_bits = sum(data_count for _, data_count in blocks) * 8
    count_bits = 8 if version < 10 else 16
    bits: list[int] = []
    _append_bits(bits, 0b0100, 4)
    _append_bits(bits, len(data), count_bits)
    for byte in data:
        _append_bits(bits, byte, 8)
    if len(bits) > capacity_bits:
        raise ValueError("QR payload exceeds the supported version capacity")
    if len(bits) + 4 <= capacity_bits:
        _append_bits(bits, 0, 4)
    while len(bits) % 8:
        bits.append(0)
    pad_bytes = (0xEC, 0x11)
    pad_index = 0
    while len(bits) < capacity_bits:
        _append_bits(bits, pad_bytes[pad_index % 2], 8)
        pad_index += 1
    codewords = [
        int("".join(str(bit) for bit in bits[index:index + 8]), 2)
        for index in range(0, len(bits), 8)
    ]
    split_blocks: list[list[int]] = []
    offset = 0
    for _, data_count in blocks:
        split_blocks.append(codewords[offset:offset + data_count])
        offset += data_count
    error_blocks = [
        _reed_solomon(block, total_count - len(block))
        for block, (total_count, _) in zip(split_blocks, blocks)
    ]
    interleaved: list[int] = []
    for index in range(max(len(block) for block in split_blocks)):
        for block in split_blocks:
            if index < len(block):
                interleaved.append(block[index])
    for index in range(max(len(block) for block in error_blocks)):
        for block in error_blocks:
            if index < len(block):
                interleaved.append(block[index])
    return interleaved


def _bch_digit(value: int) -> int:
    return value.bit_length()


def _bch_type_info(value: int) -> int:
    generator = 0x537
    remainder = value << 10
    while _bch_digit(remainder) - _bch_digit(generator) >= 0:
        remainder ^= generator << (_bch_digit(remainder) - _bch_digit(generator))
    return ((value << 10) | remainder) ^ 0x5412


def _bch_type_number(value: int) -> int:
    generator = 0x1F25
    remainder = value << 12
    while _bch_digit(remainder) - _bch_digit(generator) >= 0:
        remainder ^= generator << (_bch_digit(remainder) - _bch_digit(generator))
    return (value << 12) | remainder


def _mask_bit(mask: int, row: int, column: int) -> bool:
    if mask == 0:
        return (row + column) % 2 == 0
    if mask == 1:
        return row % 2 == 0
    if mask == 2:
        return column % 3 == 0
    if mask == 3:
        return (row + column) % 3 == 0
    if mask == 4:
        return (row // 2 + column // 3) % 2 == 0
    if mask == 5:
        return (row * column) % 2 + (row * column) % 3 == 0
    if mask == 6:
        return ((row * column) % 2 + (row * column) % 3) % 2 == 0
    return ((row * column) % 3 + (row + column) % 2) % 2 == 0


def _place_probe(matrix: list[list[bool | None]], row: int, column: int) -> None:
    size = len(matrix)
    for relative_row in range(-1, 8):
        for relative_column in range(-1, 8):
            target_row = row + relative_row
            target_column = column + relative_column
            if not (0 <= target_row < size and 0 <= target_column < size):
                continue
            outer = (
                (0 <= relative_row <= 6 and relative_column in (0, 6))
                or (0 <= relative_column <= 6 and relative_row in (0, 6))
            )
            center = 2 <= relative_row <= 4 and 2 <= relative_column <= 4
            matrix[target_row][target_column] = outer or center


def _draw_matrix(version: int, codewords: Iterable[int], mask: int,
                 test_info: bool) -> list[list[bool]]:
    size = version * 4 + 17
    matrix: list[list[bool | None]] = [[None for _ in range(size)] for _ in range(size)]
    _place_probe(matrix, 0, 0)
    _place_probe(matrix, size - 7, 0)
    _place_probe(matrix, 0, size - 7)
    positions = _ALIGNMENT_POSITIONS[version]
    for row in positions:
        for column in positions:
            if matrix[row][column] is not None:
                continue
            for relative_row in range(-2, 3):
                for relative_column in range(-2, 3):
                    dark = (abs(relative_row) == 2 or abs(relative_column) == 2
                            or (relative_row == 0 and relative_column == 0))
                    matrix[row + relative_row][column + relative_column] = dark
    for index in range(8, size - 8):
        if matrix[index][6] is None:
            matrix[index][6] = index % 2 == 0
        if matrix[6][index] is None:
            matrix[6][index] = index % 2 == 0
    type_info = _bch_type_info(mask)
    for index in range(15):
        dark = (not test_info) and bool((type_info >> index) & 1)
        if index < 6:
            matrix[index][8] = dark
        elif index < 8:
            matrix[index + 1][8] = dark
        else:
            matrix[size - 15 + index][8] = dark
    for index in range(15):
        dark = (not test_info) and bool((type_info >> index) & 1)
        if index < 8:
            matrix[8][size - index - 1] = dark
        elif index < 9:
            matrix[8][15 - index] = dark
        else:
            matrix[8][15 - index - 1] = dark
    matrix[size - 8][8] = not test_info
    if version >= 7:
        type_number = _bch_type_number(version)
        for index in range(18):
            dark = (not test_info) and bool((type_number >> index) & 1)
            matrix[index // 3][index % 3 + size - 11] = dark
            matrix[index % 3 + size - 11][index // 3] = dark
    codeword_list = list(codewords)
    increment = -1
    row = size - 1
    bit_index = 7
    byte_index = 0
    column = size - 1
    while column > 0:
        if column == 6:
            column -= 1
        while True:
            for offset in range(2):
                target_column = column - offset
                if matrix[row][target_column] is not None:
                    continue
                dark = False
                if byte_index < len(codeword_list):
                    dark = bool((codeword_list[byte_index] >> bit_index) & 1)
                if _mask_bit(mask, row, target_column):
                    dark = not dark
                matrix[row][target_column] = dark
                bit_index -= 1
                if bit_index == -1:
                    byte_index += 1
                    bit_index = 7
            row += increment
            if row < 0 or row >= size:
                row -= increment
                increment = -increment
                break
        column -= 2
    return [[bool(value) for value in line] for line in matrix]


def _lost_point(matrix: list[list[bool]]) -> float:
    size = len(matrix)
    lost = 0.0
    for row in range(size):
        for column in range(size):
            same = 0
            dark = matrix[row][column]
            for row_offset in (-1, 0, 1):
                for column_offset in (-1, 0, 1):
                    if row_offset == 0 and column_offset == 0:
                        continue
                    target_row = row + row_offset
                    target_column = column + column_offset
                    if 0 <= target_row < size and 0 <= target_column < size:
                        if matrix[target_row][target_column] == dark:
                            same += 1
            if same > 5:
                lost += 3 + same - 5
    for row in range(size - 1):
        for column in range(size - 1):
            dark_count = sum((
                matrix[row][column], matrix[row + 1][column],
                matrix[row][column + 1], matrix[row + 1][column + 1],
            ))
            if dark_count in (0, 4):
                lost += 3
    dark_pattern = (True, False, True, True, True, False, True)
    for row in range(size):
        for column in range(size - 6):
            if tuple(matrix[row][column:column + 7]) == dark_pattern:
                lost += 40
    for column in range(size):
        for row in range(size - 6):
            if tuple(matrix[row + index][column] for index in range(7)) == dark_pattern:
                lost += 40
    dark_count = sum(sum(1 for value in line if value) for line in matrix)
    lost += abs(100.0 * dark_count / (size * size) - 50.0) / 5.0 * 10.0
    return lost


def _version_for(data: bytes) -> int:
    for version in sorted(_RS_BLOCKS_M):
        capacity = sum(count * data_count
                       for count, _, data_count in _RS_BLOCKS_M[version]) * 8
        count_bits = 8 if version < 10 else 16
        if 4 + count_bits + len(data) * 8 <= capacity:
            return version
    raise ValueError("QR payload is too long")


def qr_matrix(value: str) -> list[list[bool]]:
    """Return the dark-module matrix for a UTF-8 byte-mode QR code."""
    data = value.encode("utf-8")
    version = _version_for(data)
    codewords = _data_codewords(data, version)
    best_mask = 0
    best_matrix: list[list[bool]] | None = None
    best_score = float("inf")
    for mask in range(8):
        candidate = _draw_matrix(version, codewords, mask, test_info=True)
        score = _lost_point(candidate)
        if score < best_score:
            best_score = score
            best_mask = mask
            best_matrix = candidate
    return _draw_matrix(version, codewords, best_mask, test_info=False)


def qr_svg(value: str, *, border: int = 4) -> str:
    """Render a compact inline SVG QR code."""
    matrix = qr_matrix(value)
    modules = len(matrix)
    size = modules + border * 2
    commands = []
    for row, line in enumerate(matrix):
        for column, dark in enumerate(line):
            if dark:
                commands.append(f"M{column + border} {row + border}h1v1h-1z")
    path = "".join(commands)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" '
        f'role="img" aria-label="TRON deposit address QR code" '
        f'shape-rendering="crispEdges">'
        f'<rect width="{size}" height="{size}" fill="#fff"/>'
        f'<path d="{path}" fill="#111827"/></svg>'
    )
