"""Build the example device report (docs/img/example_report.html and its first-page PNG).

Runs the HaLow, CBRS, Wi-Fi (2.4 GHz and U-NII), LTE and co-location examples under one DUT,
"Specter sensor (example)", into a temporary results root, then runs `rfcomp report` on it.
Your real results folder (~/rfcomp-results) is not touched.

From the repository root:

    uv run --extra pdf --with pypdfium2 python examples/report/build_example_report.py

Without the pdf extra it builds the HTML only. The first-page PNG needs the PDF and pypdfium2.
Pass --keep to keep the temporary results root (its path is printed).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DUT = "Specter sensor (example)"
DOCS = REPO / "docs" / "img"

# the README example commands, minus --dut (each run here uses DUT above)
RUNS: list[list[str]] = [
    ["analyze", "examples/halow/halow_sim_1mhz_915_24dbm_pass.csv", "--tech", "halow",
     "--antenna-gain", "6", "--center", "915"],
    ["analyze", "examples/halow/halow_sim_1mhz_902p5_24dbm_fail.csv", "--tech", "halow",
     "--antenna-gain", "6", "--center", "902.5"],
    ["analyze", "examples/cbrs/cbrs_eud_sensor_pass.csv", "--tech", "cbrs", "--class", "eud",
     "--bw", "10", "--channel-low", "3620", "--antenna-gain", "2"],
    ["analyze", "examples/cbrs/cbrs_catA_gateway_psd_fail.csv", "--tech", "cbrs", "--class",
     "catA", "--bw", "10", "--center", "3605", "--antenna-gain", "6", "--papr", "8.5"],
    ["analyze", "examples/wifi24/wifi24_ch6_ofdm20_17dbm_pass.csv", "--tech", "wifi24",
     "--antenna-gain", "2", "--channel", "6"],
    ["analyze", "examples/wifi24/wifi24_ch11_ofdm20_22dbm_fail.csv", "--tech", "wifi24",
     "--antenna-gain", "2", "--channel", "11"],
    ["analyze", "examples/unii/unii2c_ch100_18dbm_pass.csv", "--tech", "unii", "--class",
     "apIndoor", "--bw", "20", "--channel", "100", "--antenna-gain", "3"],
    ["analyze", "examples/unii/unii2a_ch64_23dbm_fail.csv", "--tech", "unii", "--class",
     "client", "--bw", "20", "--channel", "64", "--antenna-gain", "3"],
    ["analyze", "examples/lte/lte_b66_portable_pass.csv", "--tech", "lte", "--band", "B66",
     "--device", "portable", "--bw", "20", "--channel-low", "1720", "--antenna-gain", "2",
     "--papr", "7.5"],
    ["analyze", "examples/lte/lte_b13_mobile_ps_fail.csv", "--tech", "lte", "--band", "B13",
     "--device", "mobile", "--bw", "10", "--center", "782", "--antenna-gain", "0"],
    ["coloc", "im", "examples/coloc/specter_sensor.yaml"],
    ["coloc", "mpe", "examples/coloc/specter_sensor.yaml"],
    ["coloc", "plan", "examples/coloc/specter_sensor.yaml"],
]  # fmt: skip


def rfcomp(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "rfcomp.cli", *args],
        cwd=REPO,
        env={**os.environ, "RFCOMP_OPERATOR": "example"},
        capture_output=True,
        text=True,
        check=False,
    )


def first_page_png(pdf: Path, png: Path) -> bool:
    try:
        import pypdfium2
    except ImportError:
        return False
    doc = pypdfium2.PdfDocument(pdf)
    doc[0].render(scale=1.5).to_pil().save(png, optimize=True)
    return True


def main() -> int:
    from rfcomp.reports.device_report import pdf_available

    keep = "--keep" in sys.argv[1:]
    root = Path(tempfile.mkdtemp(prefix="rfcomp-example-report-"))
    try:
        for args in RUNS:
            r = rfcomp(*args, "--dut", DUT, "--out", str(root))
            if r.returncode not in (0, 1):  # PASS or FAIL; 2 = bad input
                print(r.stdout, r.stderr, file=sys.stderr)
                return 2
            print(f"{'PASS' if r.returncode == 0 else 'FAIL'}  {' '.join(args[:3])}")
        fmt = "both" if pdf_available() else "html"
        r = rfcomp(
            "report", "--dut", DUT, "--out", str(root), "--format", fmt,
            "--prepared-by", "example", "--title", f"Pre-compliance report: {DUT}",
        )  # fmt: skip
        print(r.stdout, end="")
        if r.returncode not in (0, 1):
            print(r.stderr, file=sys.stderr)
            return 2
        folder = Path(r.stdout.rsplit("Report: ", 1)[1].strip())
        shutil.copyfile(folder / f"{folder.name}.html", DOCS / "example_report.html")
        print(f"Wrote {DOCS / 'example_report.html'}")
        pdf = folder / f"{folder.name}.pdf"
        if pdf.is_file() and first_page_png(pdf, DOCS / "example_report.png"):
            print(f"Wrote {DOCS / 'example_report.png'}")
        else:
            print("Skipped the PNG: needs the pdf extra and pypdfium2 (see the docstring).")
        return 0
    finally:
        if keep:
            print(f"Kept results root {root}")
        else:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
