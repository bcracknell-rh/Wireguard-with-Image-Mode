"""Run the AWS CLI with credentials loaded from a local YAML file."""

import os
from pathlib import Path
import re
import sys

import yaml


def main():
    if len(sys.argv) < 3:
        sys.exit("Usage: aws-with-credentials.py CREDENTIALS.yml AWS_COMMAND [ARGS...]")

    try:
        credentials = yaml.safe_load(Path(sys.argv[1]).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError):
        sys.exit("Could not read the AWS credentials YAML file.")

    if not isinstance(credentials, dict):
        sys.exit("The AWS credentials file must contain a YAML mapping.")

    environment = os.environ.copy()
    for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_SECURITY_TOKEN"):
        environment.pop(name, None)

    for key in ("aws_access_key_id", "aws_secret_access_key", "aws_session_token"):
        name = key.upper()
        value = credentials.get(key)
        if key == "aws_session_token" and value in (None, ""):
            environment.pop(name, None)
            continue
        if not isinstance(value, str) or not re.fullmatch(r"[!-~]+", value):
            sys.exit(f"Set {key} to a non-empty, quoted AWS credential value.")
        environment[name] = value

    try:
        os.execvpe("aws", ["aws", *sys.argv[2:]], environment)
    except OSError:
        sys.exit("Could not start the AWS CLI. Check that aws is installed and on PATH.")


if __name__ == "__main__":
    main()
