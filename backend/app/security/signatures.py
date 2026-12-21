import hashlib
import hmac
import time

def generate_signature(
    secret: str,
    timestamp: int,
    raw_payload: bytes,
) -> str:
    message = str(timestamp).encode() + b"." + raw_payload

    signature = hmac.new(
        key=secret.encode(),
        msg=message,
        digestmod=hashlib.sha256,
    )

    return signature.hexdigest()

def verify_signature(
    secret: str,
    timestamp: int,
    raw_payload: bytes,
    received_signature: str,
) -> bool:
    expected_signature = generate_signature(
        secret, timestamp, raw_payload
    )

    return hmac.compare_digest(
        expected_signature,
        received_signature,
    )

def verify_timestamp(
        timestamp:int,
        tolerence:int = 300
)->bool:
    current_time = int(time.time())

    difference = abs(current_time - timestamp)
    return difference <= tolerence