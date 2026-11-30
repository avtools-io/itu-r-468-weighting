"""Regenerate the README's filter-response plots with Matplotlib."""

from pathlib import Path

import matplotlib.pyplot as plt

from itu_r_468_weighting.filter import r468


def render_response(*, unit, output_path):
    # Logarithmic sampling keeps the low-frequency part of the curve visible.
    frequencies = [10 ** (1 + 4 * i / 1200) for i in range(1201)]
    figure, axes = plt.subplots(figsize=(8, 4.5), layout="constrained")
    for reference, color in ((1000, "tab:blue"), (2000, "tab:orange")):
        gains = [
            r468(frequency_hz=f, reference_hz=reference, unit=unit) for f in frequencies
        ]
        axes.semilogx(
            frequencies, gains, color=color, label=f"{reference // 1000} kHz reference"
        )
        axes.plot(reference, 0 if unit == "db" else 1, "o", color=color)

    axes.set(
        title="ITU-R BS.468-4 noise-weighting filter response",
        xlabel="Frequency (Hz)",
        ylabel="Gain (dB)" if unit == "db" else "Amplitude gain (linear)",
        xlim=(10, 100000),
    )
    axes.grid(True, which="major", alpha=0.4)
    axes.legend()
    figure.savefig(output_path, dpi=150)
    plt.close(figure)


if __name__ == "__main__":
    directory = Path(__file__).resolve().parent / "images"
    directory.mkdir(exist_ok=True)
    render_response(unit="db", output_path=directory / "filter_gain_db.png")
    render_response(unit="linear", output_path=directory / "filter_gain.png")
