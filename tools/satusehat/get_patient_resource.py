#!/usr/bin/env python3
"""Fetch full FHIR Patient resource(s) by NIK or UUID using token from $TBFHIR_HOME."""

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

TBFHIR_HOME = Path(os.environ.get("TBFHIR_HOME", Path.home() / ".tbfhir"))
DEFAULT_TOKEN_FILE = str(TBFHIR_HOME / "access_token.json")
NIK_SYSTEM = "https://fhir.kemkes.go.id/id/nik"


def load_access_token(token_file: str) -> str:
    token_path = Path(token_file)
    if not token_path.exists():
        print(f"ERROR: Token file not found: {token_path}", file=sys.stderr)
        sys.exit(1)
    with open(token_path, "r", encoding="utf-8") as fh:
        token_data = json.load(fh)
    access_token = token_data.get("access_token")
    if not access_token:
        print(f"ERROR: No 'access_token' field found in {token_path}", file=sys.stderr)
        sys.exit(1)
    expires_at = token_data.get("expires_at")
    if expires_at:
        try:
            expiry = datetime.fromisoformat(expires_at)
            if datetime.now(expiry.tzinfo) >= expiry:
                print(
                    f"WARNING: Token in {token_path} expired at {expires_at}. "
                    "Re-run get_access_token.py to refresh it.",
                    file=sys.stderr,
                )
        except ValueError:
            pass
    return access_token


def _http_get(url: str, access_token: str, timeout: int) -> dict:
    request = Request(
        url,
        headers={"Accept": "application/fhir+json", "Authorization": f"Bearer {access_token}"},
        method="GET",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            status_code = response.getcode()
    except HTTPError as exc:
        error_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"FHIR request failed ({exc.code}): {error_body}") from exc
    except URLError as exc:
        raise RuntimeError(f"FHIR request failed: {exc.reason}") from exc

    if status_code < 200 or status_code >= 300:
        raise RuntimeError(f"FHIR request failed ({status_code}): {body}")
    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"FHIR response is not valid JSON: {body}") from exc


def fetch_patient_by_uuid(fhir_base_url: str, uuid_val: str, access_token: str, timeout: int) -> dict:
    url = f"{fhir_base_url.rstrip('/')}/Patient/{uuid_val}"
    resource = _http_get(url, access_token, timeout)
    if resource.get("resourceType") != "Patient":
        raise RuntimeError(f"Unexpected resourceType '{resource.get('resourceType')}' for UUID {uuid_val}")
    return resource


def fetch_patients_by_nik(fhir_base_url: str, nik: str, access_token: str, timeout: int) -> list:
    params = urlencode({"identifier": f"{NIK_SYSTEM}|{nik}"})
    url = f"{fhir_base_url.rstrip('/')}/Patient?{params}"
    bundle = _http_get(url, access_token, timeout)
    if bundle.get("resourceType") != "Bundle":
        raise RuntimeError(f"Unexpected resourceType '{bundle.get('resourceType')}'; expected Bundle.")
    return [
        e.get("resource", {})
        for e in bundle.get("entry", [])
        if e.get("resource", {}).get("resourceType") == "Patient"
    ]


def main():
    parser = argparse.ArgumentParser(description="Fetch full FHIR Patient resource(s) by NIK or UUID")
    lookup = parser.add_mutually_exclusive_group(required=True)
    lookup.add_argument("--nik", nargs="+", help="One or more NIK values to look up")
    lookup.add_argument("--uuid", nargs="+", help="One or more Patient UUID values to fetch")
    parser.add_argument("--fhir_base_url", required=True, help="FHIR server base URL")
    parser.add_argument("--token_file", default=DEFAULT_TOKEN_FILE, help=f"Path to access_token.json (default: {DEFAULT_TOKEN_FILE})")
    parser.add_argument("--timeout", type=int, default=30, help="Request timeout in seconds")
    parser.add_argument("--out", default="", help="Optional path to write results as JSON")
    args = parser.parse_args()

    if os.environ.get("TBFHIR_STATIC_TOKEN"):
        access_token = os.environ["TBFHIR_STATIC_TOKEN"]
    else:
        access_token = load_access_token(args.token_file)

    all_results = []
    had_error = False

    if args.nik:
        for nik in args.nik:
            try:
                resources = fetch_patients_by_nik(args.fhir_base_url, nik, access_token, args.timeout)
            except RuntimeError as exc:
                print(f"ERROR ({nik}): {exc}", file=sys.stderr)
                all_results.append({"nik": nik, "error": str(exc)})
                had_error = True
                continue
            if not resources:
                print(f"No patient found for NIK {nik}.")
                had_error = True
            all_results.append({"nik": nik, "patients": resources})
    elif args.uuid:
        for uuid_val in args.uuid:
            try:
                resource = fetch_patient_by_uuid(args.fhir_base_url, uuid_val, access_token, args.timeout)
            except RuntimeError as exc:
                print(f"ERROR ({uuid_val}): {exc}", file=sys.stderr)
                all_results.append({"uuid": uuid_val, "error": str(exc)})
                had_error = True
                continue
            all_results.append({"uuid": uuid_val, "patient": resource})

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(all_results, fh, indent=2)

    if had_error:
        sys.exit(1)


if __name__ == "__main__":
    main()
