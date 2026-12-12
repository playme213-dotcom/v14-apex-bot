import json

import pytest

from live.tron_payments import PaymentVerificationError, verify_trx_payment


TXID = "a" * 64
RECEIVER = "41" + "11" * 20
SENDER = "41" + "22" * 20
NODE = "https://solidity.example"


class FakeResponse:
    def __init__(self, payload):
        self.data = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, limit=-1):
        return self.data if limit < 0 else self.data[:limit]


def make_tx(**overrides):
    tx = {
        "txID": TXID,
        "raw_data": {
            "contract": [{
                "type": "TransferContract",
                "parameter": {"value": {
                    "owner_address": SENDER,
                    "to_address": RECEIVER,
                    "amount": 2_500_000,
                }},
            }]
        },
    }
    tx.update(overrides)
    return tx


def make_info(**overrides):
    return {"id": TXID, "blockNumber": 123, "receipt": {"result": "SUCCESS"}, **overrides}


def fake_opener_for(tx=None, info=None):
    responses = iter([make_tx() if tx is None else tx, make_info() if info is None else info])
    calls = []

    def opener(request, timeout):
        calls.append((request, timeout))
        return FakeResponse(next(responses))

    return opener, calls


def test_verifies_one_solidified_native_trx_transfer():
    opener, calls = fake_opener_for()
    payment = verify_trx_payment(TXID, RECEIVER, solidity_node=NODE, opener=opener)

    assert payment.txid == TXID
    assert payment.from_address == SENDER.lower()
    assert payment.to_address == RECEIVER.lower()
    assert payment.amount_sun == 2_500_000
    assert payment.amount_trx == 2.5
    assert payment.block_number == 123
    assert [call[0].full_url for call in calls] == [
        NODE + "/walletsolidity/gettransactionbyid",
        NODE + "/walletsolidity/gettransactioninfobyid",
    ]
    assert all(json.loads(call[0].data) == {"value": TXID} and call[1] == 10.0 for call in calls)


@pytest.mark.parametrize("bad_txid", ["", "f" * 63, "g" * 64, "a" * 64 + "a"])
def test_rejects_invalid_txid_without_network_request(bad_txid):
    def should_not_call(*_args, **_kwargs):
        pytest.fail("invalid txid must be rejected before network access")

    with pytest.raises(PaymentVerificationError):
        verify_trx_payment(bad_txid, RECEIVER, solidity_node=NODE, opener=should_not_call)


@pytest.mark.parametrize("tx,info", [
    ({}, make_info()),
    (make_tx(txID="b" * 64), make_info()),
    (make_tx(), {}),
    (make_tx(), make_info(blockNumber=0)),
    (make_tx(), make_info(receipt={"result": "FAILED"})),
    (make_tx(raw_data={"contract": []}), make_info()),
    (make_tx(raw_data={"contract": [{"type": "TransferContract"}, {"type": "TransferContract"}]}), make_info()),
    (make_tx(raw_data={"contract": [{"type": "TriggerSmartContract"}]}), make_info()),
    (make_tx(raw_data={"contract": [{"type": "TransferContract",
                                     "parameter": {"value": {"owner_address": SENDER,
                                                              "to_address": RECEIVER,
                                                              "amount": 1}}},
                                    {"type": "TransferContract"}]}), make_info()),
    (make_tx(raw_data={"contract": [{"type": "TransferContract",
                                     "parameter": {"value": {"owner_address": SENDER,
                                                              "to_address": SENDER,
                                                              "amount": 1}}}]}), make_info()),
    (make_tx(raw_data={"contract": [{"type": "TransferContract",
                                     "parameter": {"value": {"owner_address": SENDER,
                                                              "to_address": RECEIVER,
                                                              "amount": 0}}}]}), make_info()),
])
def test_fails_closed_for_invalid_or_mismatched_transactions(tx, info):
    opener, _ = fake_opener_for(tx, info)
    with pytest.raises(PaymentVerificationError):
        verify_trx_payment(TXID, RECEIVER, solidity_node=NODE, opener=opener)


def test_rejects_duplicate_or_malformed_node_payload():
    class RawResponse(FakeResponse):
        def __init__(self, data):
            self.data = data

    responses = iter([b'{"txID":"' + TXID.encode() + b'"}', b"not-json"])

    def opener(_request, timeout):
        return RawResponse(next(responses))

    with pytest.raises(PaymentVerificationError):
        verify_trx_payment(TXID, RECEIVER, solidity_node=NODE, opener=opener)


def test_rejects_non_https_endpoint():
    with pytest.raises(PaymentVerificationError):
        verify_trx_payment(TXID, RECEIVER, solidity_node="http://node.example", opener=lambda *_a, **_k: None)


def test_network_error_fails_closed():
    def broken_opener(*_args, **_kwargs):
        raise OSError("network unavailable")

    with pytest.raises(PaymentVerificationError, match="request failed"):
        verify_trx_payment(TXID, RECEIVER, solidity_node=NODE, opener=broken_opener)
