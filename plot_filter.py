"""Regenerate the README's filter-response plots with Matplotlib."""

from pathlib import Path

import matplotlib.pyplot as plt

from itu_r_468_weighting.filter import r468


def render_response(*, unit, output_path):
    # Match the original plot ranges and use denser sampling at low frequencies
    # on the logarithmic dB plot. Both curves end at the original 24 kHz.
    if unit == "db":
        frequencies = [10 * 2400 ** (i / 1200) for i in range(1201)]
    else:
        frequencies = range(0, 24001, 20)
    figure, axes = plt.subplots(figsize=(6.4, 4.8), dpi=100)
    for reference, color in ((1000, "blue"), (2000, "red")):
        gains = [
            r468(frequency_hz=f, reference_hz=reference, unit=unit) for f in frequencies
        ]
        axes.plot(frequencies, gains, color=color, label=f"{reference // 1000} kHz")
        axes.plot(reference, 0 if unit == "db" else 1, "o", color=color)

    axes.set(xlabel="Frequency (Hz)", ylabel="Gain (dB)" if unit == "db" else "Gain")
    if unit == "db":
        axes.set(xscale="symlog", xlim=(10, 100000), ylim=(-50, 20))
        axes.grid(True)
    axes.legend(loc="upper left")
    figure.savefig(output_path)
    plt.close(figure)


if __name__ == "__main__":
    directory = Path(__file__).resolve().parent / "images"
    directory.mkdir(exist_ok=True)
    render_response(unit="db", output_path=directory / "filter_gain_db.png")
    render_response(unit="linear", output_path=directory / "filter_gain.png")
