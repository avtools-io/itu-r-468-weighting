"""Examples for the zero-dependency scalar API."""

from itu_r_468_weighting.filter import r468

if __name__ == "__main__":
    print("1 kHz reference:", r468(frequency_hz=1000), "dB")
    print("6.3 kHz:", r468(frequency_hz=6300), "dB")
    print("2 kHz reference:", r468(frequency_hz=2000, reference_hz=2000, unit="linear"))
    print("DC:", r468(frequency_hz=0), "dB")
