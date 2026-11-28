#!/usr/bin/env python3
"""Small command-line client for testing the ReceiptFlow API before the web app exists.

  python scripts/rf.py signup you@example.com 'Passw0rd1'
  python scripts/rf.py login  you@example.com 'Passw0rd1'
  python scripts/rf.py upload ~/receipt.png
  python scripts/rf.py list [--month 2026-11] [--status needs_review]
  python scripts/rf.py get <receiptId>
  python scripts/rf.py edit <receiptId> store="Costa Coffee" total=47.25 category=Food
  python scripts/rf.py summary [--month 2026-11]
"""
import argparse
import json
import mimetypes
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import boto3

STACK = "receiptflow"
TOKEN_FILE = Path.home() / ".receiptflow_token"


def outputs():
    stack = boto3.client("cloudformation").describe_stacks(StackName=STACK)["Stacks"][0]
    return {o["OutputKey"]: o["OutputValue"] for o in stack["Outputs"]}


def request(method, url, token=None, body=None, raw=None, headers=None):
    headers = dict(headers or {})
    data = raw
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = token
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req) as res:
            text = res.read().decode()
            return res.status, (json.loads(text) if text else None)
    except urllib.error.HTTPError as e:
        text = e.read().decode()
        try:
            return e.code, json.loads(text)
        except json.JSONDecodeError:
            return e.code, text


def token():
    if not TOKEN_FILE.exists():
        sys.exit("Not logged in. Run: python scripts/rf.py login EMAIL PASSWORD")
    saved = json.loads(TOKEN_FILE.read_text())
    if saved["expires"] < time.time():
        sys.exit("Login expired (1 hour). Run login again.")
    return saved["idToken"]


def api(method, path, body=None):
    code, data = request(method, outputs()["ApiUrl"] + path, token(), body)
    print(f"HTTP {code}")
    print(json.dumps(data, indent=2, ensure_ascii=False))
    return code, data


def signup(args):
    out = outputs()
    idp = boto3.client("cognito-idp")
    idp.sign_up(ClientId=out["UserPoolClientId"], Username=args.email, Password=args.password,
                UserAttributes=[{"Name": "email", "Value": args.email}])
    # For CLI testing we confirm the account directly (the web app will use the emailed code).
    idp.admin_confirm_sign_up(UserPoolId=out["UserPoolId"], Username=args.email)
    print("Account created and confirmed. Now run login.")


def login(args):
    res = boto3.client("cognito-idp").initiate_auth(
        ClientId=outputs()["UserPoolClientId"], AuthFlow="USER_PASSWORD_AUTH",
        AuthParameters={"USERNAME": args.email, "PASSWORD": args.password})["AuthenticationResult"]
    TOKEN_FILE.write_text(json.dumps({"idToken": res["IdToken"], "expires": time.time() + res["ExpiresIn"] - 60}))
    TOKEN_FILE.chmod(0o600)
    print(f"Logged in. Token saved to {TOKEN_FILE} (valid 1 hour).")


def upload(args):
    path = Path(args.file).expanduser()
    ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    code, data = api("POST", "/uploads", {"contentType": ctype})
    if code != 200:
        return
    post = data["upload"]
    boundary = uuid.uuid4().hex
    parts = []
    for k, v in post["fields"].items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
                 f'Content-Type: {ctype}\r\n\r\n'.encode() + path.read_bytes() + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    s3_code, s3_body = request("POST", post["url"], raw=b"".join(parts),
                               headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    print(f"S3 upload: HTTP {s3_code} {'OK' if s3_code == 204 else s3_body}")
    if s3_code == 204:
        print(f"Wait ~10 seconds, then: python scripts/rf.py get {data['receiptId']}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("signup", "login"):
        s = sub.add_parser(name)
        s.add_argument("email")
        s.add_argument("password")
    sub.add_parser("upload").add_argument("file")
    ls = sub.add_parser("list")
    ls.add_argument("--month")
    ls.add_argument("--status")
    sub.add_parser("get").add_argument("id")
    ed = sub.add_parser("edit")
    ed.add_argument("id")
    ed.add_argument("changes", nargs="+", help='field=value, e.g. total=47.25 category=Food')
    sm = sub.add_parser("summary")
    sm.add_argument("--month")
    args = p.parse_args()

    if args.cmd == "signup":
        signup(args)
    elif args.cmd == "login":
        login(args)
    elif args.cmd == "upload":
        upload(args)
    elif args.cmd == "list":
        q = "&".join(f"{k}={v}" for k, v in (("month", args.month), ("status", args.status)) if v)
        api("GET", "/receipts" + (f"?{q}" if q else ""))
    elif args.cmd == "get":
        api("GET", f"/receipts/{args.id}")
    elif args.cmd == "edit":
        api("PATCH", f"/receipts/{args.id}", dict(c.split("=", 1) for c in args.changes))
    elif args.cmd == "summary":
        api("GET", "/summary" + (f"?month={args.month}" if args.month else ""))


if __name__ == "__main__":
    main()
