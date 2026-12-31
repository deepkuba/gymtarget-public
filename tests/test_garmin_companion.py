import tempfile
import unittest
from pathlib import Path

from garmin_companion import CableTransport, parse_companion_uri


class GarminCompanionTests(unittest.TestCase):
    def test_parses_https_handoff_and_rejects_unsafe_sources(self):
        source = parse_companion_uri(
            "gymtarget://import?source=https%3A%2F%2Ffitness.example%2Fcompanion-download%2Ftoken"
        )
        self.assertEqual(source, "https://fitness.example/companion-download/token")

        for uri in (
            "https://fitness.example/file.fit",
            "gymtarget://other?source=https%3A%2F%2Ffitness.example%2Fx",
            "gymtarget://import?source=file%3A%2F%2F%2Fetc%2Fpasswd",
            "gymtarget://import?source=http%3A%2F%2Fevil.example%2Fx",
        ):
            with self.subTest(uri=uri), self.assertRaises(ValueError):
                parse_companion_uri(uri)

    def test_allows_loopback_http_for_local_development(self):
        source = parse_companion_uri(
            "gymtarget://import?source=http%3A%2F%2F127.0.0.1%3A8000%2Fcompanion-download%2Ftoken"
        )
        self.assertEqual(source, "http://127.0.0.1:8000/companion-download/token")

    def test_cable_transport_writes_only_to_garmin_newfiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            device_root = Path(tmp) / "Internal Storage"
            destination = device_root / "GARMIN" / "NewFiles"
            destination.mkdir(parents=True)
            transport = CableTransport(device_root)

            result = transport.upload(b"fit", "Lift A.fit")

            self.assertEqual(result.transport, "cable")
            self.assertEqual((destination / "Lift_A.fit").read_bytes(), b"fit")


if __name__ == "__main__":
    unittest.main()
