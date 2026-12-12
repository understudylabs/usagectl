"""Propose new Persona parameters: python -m scripts.update_persona_population SHARES.csv.

Use one row per person with builder, delegator, controller, marathoner columns
in whole or fractional percentages from 0 to 100. Leave missing shares blank.
This prints candidate parameters; it never edits the frozen methods.
The population mean is the letter cutoff in logit space, so adopting a new
mean also moves the cutoff. The spread output is sqrt(E[sigma^2]), the square
root of the posterior expected variance.
"""

import argparse
import csv
import json
from math import fsum, sqrt
from pathlib import Path

from usagectl import persona_card as card

PRIOR_WEIGHT = 10


def update(logits, prior_mean, prior_sd):
    """Use mu, kappa, alpha, beta with E[variance] = beta / (alpha - 1).

    Set kappa to 10 and 2 * (alpha - 1) to 10, so both the mean and
    variance have ten observations' worth of prior weight. Return the
    posterior mean and the square root of the posterior expected variance.
    """
    count = len(logits)
    if not count:
        return prior_mean, prior_sd
    sample_mean = fsum(logits) / count
    kappa = PRIOR_WEIGHT + count
    alpha = 1 + kappa / 2
    beta = (PRIOR_WEIGHT * prior_sd**2 + fsum((value - sample_mean)**2 for value in logits)
            + PRIOR_WEIGHT * count / kappa * (sample_mean - prior_mean)**2) / 2
    return (PRIOR_WEIGHT * prior_mean + count * sample_mean) / kappa, sqrt(beta / (alpha - 1))


def read_shares(stream):
    reader = csv.reader(stream, strict=True)
    columns = next(reader, [])
    if len(columns) != len(card.AXIS_KEYS) or set(columns) != set(card.AXIS_KEYS):
        raise ValueError("Expected CSV columns: " + ", ".join(card.AXIS_KEYS))
    logits = {axis: [] for axis in card.AXIS_KEYS}
    for row in reader:
        if len(row) != len(columns):
            raise ValueError(f"CSV line {reader.line_num} needs one field per axis.")
        for axis, value in zip(columns, row):
            if not value.strip():
                continue
            try:
                share = float(value)
            except ValueError:
                share = -1
            if not 0 <= share <= 100:
                raise ValueError(f"CSV line {reader.line_num}: {axis} must be a percentage from 0 to 100.")
            logits[axis].append(card.logit(share))
    return logits


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_path", type=Path)
    parser.add_argument("--method", choices=tuple(card.POPULATIONS), default=card.METHOD)
    args = parser.parse_args()
    try:
        with args.csv_path.open(encoding="utf-8-sig", newline="") as stream:
            logits = read_shares(stream)
    except (OSError, ValueError, csv.Error) as error:
        parser.error(str(error))
    result = {}
    for axis, prior in card.POPULATIONS[args.method]["axes"].items():
        mean, sd = update(logits[axis], card.logit(prior["line"]), prior["sd"])
        result[axis] = {"mean": mean, "sd": sd}
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
