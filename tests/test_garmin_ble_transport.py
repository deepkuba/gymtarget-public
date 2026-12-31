import unittest

from garmin_ble_transport import cobs_decode, cobs_encode, gfdi_build, gfdi_parse


class GarminBleProtocolTests(unittest.TestCase):
    def test_cobs_round_trip_handles_zeroes_and_long_blocks(self):
        payload = b"\x00hello\x00" + bytes(range(1, 255)) + b"\x00"
        self.assertEqual(cobs_decode(cobs_encode(payload)), payload)

    def test_gfdi_round_trip_preserves_sequence_and_payload(self):
        frame = gfdi_build(5036, b"\x01\x02\x00", seq=17)
        self.assertEqual(gfdi_parse(frame), (5036, 17, b"\x01\x02\x00"))

    def test_gfdi_rejects_bad_crc(self):
        frame = bytearray(gfdi_build(5030, b"\x08\x00"))
        frame[-1] ^= 0xFF
        self.assertIsNone(gfdi_parse(bytes(frame)))


if __name__ == "__main__":
    unittest.main()
