"""Fail-closed verification of native TRX payments on a TRON SolidityNode."""

from __future__ import annotations

import hashlib
import json
import re
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Mapping


DEFAULT_SOLIDITY_NODE = "https://api.trongrid.io"
TXID_RE = re.compile(r"^[0-9a-fA-F]{64}$")
SUN_PER_TRX = 1_000_000


class PaymentVerificationError(ValueError):
    """The submitted transaction cannot safely be credited as a TRX payment."""


@dataclass(frozen=True)
class VerifiedPayment:
    txid: str
    from_address: str
    to_address: str
    amount_sun: int
    amount_trx: float
    block_number: int


def _decode_address(address: str) -> str:
    """Return a canonical 21-byte TRON address hex string (41-prefixed)."""
    if not isinstance(address, str) or not address:
        raise PaymentVerificationError("invalid address")
    value = address.strip()
    if re.fullmatch(r"(?i)41[0-9a-f]{40}", value):
        return value.lower()
    if not re.fullmatch(r"T[1-9A-HJ-NP-Za-km-z]{33}", value):
        raise PaymentVerificationError("invalid address")
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    number = 0
    for char in value:
        number = number * 58 + alphabet.index(char)
    raw = number.to_bytes((number.bit_length() + 7) // 8, "big")
    raw = b"\0" * (len(value) - len(value.lstrip("1"))) + raw
    if len(raw) != 25:
        raise PaymentVerificationError("invalid address")
    payload, checksum = raw[:21], raw[21:]
    expected = hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    if checksum != expected or payload[0] != 0x41:
        raise PaymentVerificationError("invalid address")
    return payload.hex()


def _post_json(opener: Callable[..., Any], url: str, txid: str, timeout: float) -> Any:
    request = urllib.request.Request(
        url,
        data=json.dumps({"value": txid}).encode("ascii"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    with opener(request, timeout=timeout) as response:
        data = response.read(1_000_001)
    if len(data) > 1_000_000:
        raise PaymentVerificationError("malformed node response")
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PaymentVerificationError("malformed node response") from exc


def verify_trx_payment(
    txid: str,
    receiving_address: str,
    *,
    solidity_node: str = DEFAULT_SOLIDITY_NODE,
    opener: Callable[..., Any] | None = None,
    timeout: float = 10.0,
) -> VerifiedPayment:
    """Verify a single successful, solidified native TRX transfer.

    ``solidity_node`` is the base URL of a trusted TRON mainnet SolidityNode;
    transaction and transaction-info endpoints are queried independently.
    Any uncertainty, including network/API errors, rejects the payment.
    """
    if not isinstance(txid, str) or not TXID_RE.fullmatch(txid):
        raise PaymentVerificationError("invalid transaction id")
    if not isinstance(solidity_node, str) or not solidity_node.startswith("https://"):
        raise PaymentVerificationError("SolidityNode must use HTTPS")
    base = solidity_node.rstrip("/")
    expected_to = _decode_address(receiving_address)
    fetch = opener or urllib.request.urlopen
    try:
        tx = _post_json(fetch, f"{base}/walletsolidity/gettransactionbyid", txid, timeout)
        info = _post_json(fetch, f"{base}/walletsolidity/gettransactioninfobyid", txid, timeout)
    except PaymentVerificationError:
        raise
    except Exception as exc:
        raise PaymentVerificationError("SolidityNode request failed") from exc

    if not isinstance(tx, Mapping) or not tx or not isinstance(info, Mapping) or not info:
        raise PaymentVerificationError("transaction is missing or not solidified")
    returned_id = tx.get("txID")
    if not isinstance(returned_id, str) or returned_id.lower() != txid.lower():
        raise PaymentVerificationError("transaction id mismatch")
    info_id = info.get("id", returned_id)
    if not isinstance(info_id, str) or info_id.lower() != txid.lower():
        raise PaymentVerificationError("transaction info id mismatch")

    block_number = info.get("blockNumber")
    if isinstance(block_number, bool) or not isinstance(block_number, int) or block_number <= 0:
        raise PaymentVerificationError("transaction is not solidified")
    receipt = info.get("receipt")
    execution_result = receipt.get("result") if isinstance(receipt, Mapping) else info.get("result")
    if execution_result != "SUCCESS":
        raise PaymentVerificationError("transaction execution was not successful")

    raw_data = tx.get("raw_data")
    contracts = raw_data.get("contract") if isinstance(raw_data, Mapping) else None
    if not isinstance(contracts, list) or len(contracts) != 1:
        raise PaymentVerificationError("transaction must contain exactly one contract")
    contract = contracts[0]
    if not isinstance(contract, Mapping) or contract.get("type") != "TransferContract":
        raise PaymentVerificationError("transaction is not a native TRX transfer")
    parameter = contract.get("parameter")
    value = parameter.get("value") if isinstance(parameter, Mapping) else None
    if not isinstance(value, Mapping):
        raise PaymentVerificationError("malformed transfer contract")
    try:
        sender = _decode_address(value.get("owner_address"))
        recipient = _decode_address(value.get("to_address"))
    except PaymentVerificationError as exc:
        raise PaymentVerificationError("malformed transfer addresses") from exc
    amount = value.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
        raise PaymentVerificationError("transfer amount must be positive")
    if recipient != expected_to:
        raise PaymentVerificationError("payment recipient mismatch")
    return VerifiedPayment(
        txid=txid.lower(),
        from_address=sender,
        to_address=recipient,
        amount_sun=amount,
        amount_trx=amount / SUN_PER_TRX,
        block_number=block_number,
    )
