"""What each radio can do. Add a radio only with values checked on a real one.
bands: (key label, band memory code, lowest MHz, highest MHz)
sleep: where the radio keeps its Power OFF Setting (for Remote Control), from Icom's CI-V guides; only ever read
ab: has VFO A and B (the IC-7610 has MAIN and SUB instead). equal: copies the VFO in use to the other one"""
MODELS = {
    "IC-7610": dict(
        addr=0x98, usb="IC-7610", audio="USB Audio CODEC", ranges=[(30_000, 60_000_000)], receivers=2, second="SUB", ab=False, equal=0xB1, sleep=b"\x01\x35",
        bands=[("1.8", 1, 1, 2), ("3.5", 2, 3, 4), ("7", 3, 7, 8), ("10", 4, 10, 11), ("14", 5, 14, 15), ("18", 6, 18, 19),
               ("21", 7, 21, 22), ("24", 8, 24, 25), ("28", 9, 28, 30), ("50", 10, 50, 54)],
        modes=["LSB", "USB", "CW", "CW-R", "AM", "FM", "RTTY", "PSK"], data=3, data_high=True,
        att=[0, 6, 12, 18], preamp=[0, 1, 2]),
    "IC-9700": dict(
        addr=0xA2, usb="IC-9700", audio="2- USB Audio CODEC", receivers=2, second="VFO B", ab=True, equal=0xA0, sleep=b"\x01\x46",
        ranges=[(144_000_000, 148_000_000), (430_000_000, 450_000_000), (1_240_000_000, 1_300_000_000)],
        bands=[("144", 1, 144, 148), ("430", 2, 430, 450), ("1200", 3, 1240, 1300)],
        modes=["LSB", "USB", "CW", "CW-R", "AM", "FM", "RTTY", "DV"], data=1, data_high=False,
        att=[0, 10], preamp=[0, 1], exclusive=True),   # MAIN and SUB cannot be on the same band
    # From Icom's CI-V guide and wfview's rig file. NOT yet tried on a real one.
    "IC-7300MK2": dict(
        addr=0xB6, usb="IC-7300MK2", audio="USB Audio CODEC", ranges=[(30_000, 74_800_000)], receivers=1, second="VFO B", ab=True, equal=0xA0, sleep=b"\x01\x09",
        bands=[("1.8", 1, 1, 2), ("3.5", 2, 3, 4), ("7", 3, 7, 8), ("10", 4, 10, 11), ("14", 5, 14, 15), ("18", 6, 18, 19),
               ("21", 7, 21, 22), ("24", 8, 24, 25), ("28", 9, 28, 30), ("50", 10, 50, 54)],
        modes=["LSB", "USB", "CW", "CW-R", "AM", "FM", "RTTY"], data=1, data_high=True, att=[0, 20], preamp=[0, 1, 2]),
}
