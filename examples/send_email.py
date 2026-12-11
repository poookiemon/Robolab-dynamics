#!/usr/bin/env python3
"""
Compose and send an email (default recipient: tim.meyer@med.uni-goettingen.de).

Stdlib only (smtplib + email). Credentials are NEVER hardcoded: they come from
environment variables or an interactive prompt (getpass), following the same
pattern as contractiondb's get_credentials():

  SMTP_HOST      SMTP server hostname        (e.g. smtp.uni-goettingen.de)
  SMTP_PORT      SMTP port                   (default 587 with STARTTLS)
  SMTP_USER      SMTP login / From address   (default: prompt)
  SMTP_PASSWORD  SMTP password / app token  (default: getpass prompt)
  SMTP_FROM      From: header override       (default: SMTP_USER)

Usage:
  # dry run - print the composed email, send nothing (default attachments: the
  # generated Ca2+ protocol JSONs, if present)
  python examples/send_email.py --dry-run

  # really send (prompts for credentials if env vars are missing)
  python examples/send_email.py --subject "Ca2+ protocols" --body "See attached."

  # custom recipient / body from file / explicit attachments / save a draft .eml
  python examples/send_email.py --to tim.meyer@med.uni-goettingen.de \
      --subject "RoboLab run" --body-file body.txt \
      --attach "protocols/Machine 1 - 8x1000 uL/crc_8ch_1000ul_ca2_dose_response.json" \
      --save-eml draft.eml
"""

import argparse
import getpass
import os
import smtplib
import ssl
import sys
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from typing import List, Optional

DEFAULT_TO = "tim.meyer@med.uni-goettingen.de"

# Default attachments: the generated Ca2+ protocol JSONs from the two-machine
# workflow (Machine 3 prep + Machine 1 8ch curve), relative to the repo root.
_REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ATTACHMENTS = [
    _REPO_ROOT / "protocols" / "Machine 3 - 300 uL" / "ca2_reservoir_prep_300ul.json",
    _REPO_ROOT / "protocols" / "Machine 1 - 8x1000 uL" / "crc_8ch_1000ul_ca2_dose_response.json",
]

# =============================================================================
# MESSAGE BUILDING
# =============================================================================

def build_message(to: str, from_addr: str, subject: str, body: str,
                  attachments: List[Path]) -> EmailMessage:
    """Build the EmailMessage with plain-text body and JSON file attachments."""
    msg = EmailMessage()
    msg["To"] = to
    msg["From"] = from_addr
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="robolab.local")
    msg.set_content(body)
    for path in attachments:
        data = path.read_bytes()
        # JSON files attach as application/json
        msg.add_attachment(
            data,
            maintype="application",
            subtype="json",
            filename=path.name,
        )
    return msg


def resolve_credentials(args: argparse.Namespace) -> tuple:
    """Resolve SMTP host/port/user/password from CLI args, env vars, or prompts.

    Returns (host, port, use_ssl, user, password, from_addr).
    """
    host = args.smtp_host or os.environ.get("SMTP_HOST")
    if not host:
        host = input("SMTP host (e.g. smtp.uni-goettingen.de): ").strip()
    port = args.smtp_port or int(os.environ.get("SMTP_PORT", "0")) or None
    use_ssl = args.ssl or (port == 465)
    if port is None:
        port = 465 if use_ssl else 587

    user = args.smtp_user or os.environ.get("SMTP_USER")
    if not user:
        user = input("SMTP username / From address: ").strip()
    password = os.environ.get("SMTP_PASSWORD")
    if not password:
        password = getpass.getpass(f"SMTP password for {user}: ")
    from_addr = args.from_addr or os.environ.get("SMTP_FROM") or user
    return host, port, use_ssl, user, password, from_addr


# =============================================================================
# SENDING
# =============================================================================

def send_message(host: str, port: int, use_ssl: bool,
                 user: str, password: str, msg: EmailMessage) -> None:
    """Send the message via SMTP (implicit SSL on 465, STARTTLS otherwise)."""
    if use_ssl:
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(host, port, context=context, timeout=30) as smtp:
            smtp.login(user, password)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=30) as smtp:
            smtp.ehlo()
            smtp.starttls(context=ssl.create_default_context())
            smtp.ehlo()
            smtp.login(user, password)
            smtp.send_message(msg)


# =============================================================================
# CLI
# =============================================================================

def main() -> int:
    parser = argparse.ArgumentParser(
        description=f"Compose and send an email (default recipient: {DEFAULT_TO}). "
                    "Credentials come from SMTP_* env vars or an interactive prompt - never hardcoded."
    )
    parser.add_argument("--to", default=DEFAULT_TO, help=f"Recipient (default {DEFAULT_TO}).")
    parser.add_argument("--from", dest="from_addr", default=None,
                        help="From: address (default: SMTP_FROM env or SMTP user).")
    parser.add_argument("--subject", default="RoboLab Dynamics - Ca2+ protocol files",
                        help="Email subject.")
    parser.add_argument("--body", default=None, help="Email body text (plain text).")
    parser.add_argument("--body-file", default=None, type=Path,
                        help="Read the email body from this file instead of --body.")
    parser.add_argument("--attach", action="append", default=None, type=Path,
                        help="Attachment path (repeatable). Default: the generated Ca2+ protocol JSONs.")
    parser.add_argument("--no-attach", action="store_true", help="Send without attachments.")
    parser.add_argument("--smtp-host", default=None, help="SMTP host (env SMTP_HOST).")
    parser.add_argument("--smtp-port", type=int, default=None, help="SMTP port (env SMTP_PORT; 465=SSL, else 587+STARTTLS).")
    parser.add_argument("--ssl", action="store_true", help="Use implicit SSL (port 465).")
    parser.add_argument("--smtp-user", default=None, help="SMTP user (env SMTP_USER).")
    parser.add_argument("--dry-run", action="store_true",
                        help="Compose and print the email but do NOT send (no credentials needed).")
    parser.add_argument("--save-eml", default=None, type=Path,
                        help="Also save the composed message as an .eml draft file.")
    args = parser.parse_args()

    # Body
    if args.body_file:
        body = args.body_file.read_text(encoding="utf-8")
    elif args.body:
        body = args.body
    else:
        body = (
            "Hi Tim,\n\n"
            "attached are the generated Ca2+ protocol JSON files from the RoboLab workflow:\n"
            "  - ca2_reservoir_prep_300ul.json          (Machine 3, 300 uL 1ch: pre-dilution of the 1 M Ca2+ stock into 6 x 30 mL reservoir wells)\n"
            "  - crc_8ch_1000ul_ca2_dose_response.json  (Machine 1, 8ch 1000 uL: Ca2+ dose-response on the 48-well Myriamed plates)\n\n"
            "Best regards,\nRoboLab Dynamics\n"
        )

    # Attachments
    if args.no_attach:
        attachments: List[Path] = []
    elif args.attach:
        attachments = [Path(p) for p in args.attach]
    else:
        attachments = [p for p in DEFAULT_ATTACHMENTS if p.exists()]
    missing = [p for p in attachments if not p.exists()]
    if missing:
        parser.error(f"Attachment(s) not found: {missing}")

    from_addr = args.from_addr or os.environ.get("SMTP_FROM") or os.environ.get("SMTP_USER") or "robolab@localhost"
    msg = build_message(args.to, from_addr, args.subject, body, attachments)

    if args.save_eml:
        args.save_eml.write_bytes(msg.as_bytes())
        print(f"Draft saved -> {args.save_eml}")

    print("=" * 60)
    print(f"To:      {msg['To']}")
    print(f"From:    {msg['From']}")
    print(f"Subject: {msg['Subject']}")
    print(f"Attachments: {[p.name for p in attachments] or '(none)'}")
    print("-" * 60)
    print(body)
    print("=" * 60)

    if args.dry_run:
        print("DRY RUN - nothing was sent.")
        return 0

    host, port, use_ssl, user, password, from_addr = resolve_credentials(args)
    # Rebuild From header if it was resolved from credentials
    if args.from_addr is None and os.environ.get("SMTP_FROM") is None and os.environ.get("SMTP_USER") is None:
        msg.replace_header("From", from_addr)
    print(f"Sending via {host}:{port} ({'SSL' if use_ssl else 'STARTTLS'}) as {user} ...")
    try:
        send_message(host, port, use_ssl, user, password, msg)
    except Exception as e:
        print(f"ERROR sending email: {e}", file=sys.stderr)
        return 1
    print(f"Email sent to {args.to} ({len(attachments)} attachment(s)).")
    return 0


if __name__ == "__main__":
    sys.exit(main())


