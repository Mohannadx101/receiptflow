import os
from unittest import mock

from conftest import load_lambda

os.environ.setdefault("TABLE_NAME", "test-table")
os.environ.setdefault("AWS_DEFAULT_REGION", "eu-west-3")
with mock.patch("boto3.client"), mock.patch("boto3.resource"):
    app = load_lambda("processor")


def test_valid_png():
    assert app.check_upload("receipts/u/r.png", 1000, b"\x89PNG\r\n\x1a\n") is None


def test_wrong_extension():
    assert app.check_upload("receipts/u/r.exe", 1000, b"MZ") == "unsupported_type.exe"


def test_too_large():
    assert app.check_upload("receipts/u/r.jpg", 6 * 1024 * 1024, b"\xff\xd8\xff") == "too_large"


def test_fake_png():
    assert app.check_upload("receipts/u/r.png", 10, b"hello wo") == "content_does_not_match_type"
