"""Wire fixtures from Casio 07H sections 20–22; no hardware is used."""
import unittest
import tempfile
import subprocess
import sys
from pathlib import Path

from services.wk6500_protocol import Address, decode_packet, decode_parameter_items, encode_bulk_data, encode_parameter_request, encode_parameter_send, encode_session
from services.wk6500_bulk import download, upload
from tools.wk6500_probe import discovery_queries, response_matches, validate_port_selection
from tools.wk6500_backup import make_backup, parse_backup, restore_with_backup
from tools.wk6500_metadata import decode_metadata, metadata_sequence


class WK6500ProtocolTests(unittest.TestCase):
    def test_individual_request_encodes_lsb_pairs_and_array_length(self):
        address = Address(category=2, memory=0, parameter_set=0, block=(0, 0, 0, 16), parameter=0x83)
        packet = encode_parameter_request(address, index=0, count=1)
        self.assertEqual(packet.hex(" "), "f0 44 16 02 7f 00 02 00 00 00 00 00 00 00 00 00 10 00 03 01 00 00 00 00 f7")
        self.assertEqual(decode_packet(packet).address, address)

    def test_individual_send_decodes_without_losing_array_bytes(self):
        address = Address(category=0, memory=0, parameter_set=0, block=(0, 0, 0, 0), parameter=13)
        packet = encode_parameter_send(address, bytes([0x7F, 1]), count=1)
        decoded = decode_packet(packet)
        self.assertEqual(decoded.data, bytes([0x7F, 1]))
        self.assertEqual(decoded.count, 1)
        self.assertEqual(decoded.address, address)

    def test_bulk_crc_and_packing_detect_corruption(self):
        packet = encode_bulk_data(category=3, memory=2, parameter_set=9, image=bytes([0x80, 0xFF, 0x01]))
        self.assertEqual(packet.hex(" "),
                         "f0 44 16 02 7f 05 03 02 09 00 03 00 00 7f 07 00 05 5c 1c 10 00 f7")
        decoded = decode_packet(packet)
        self.assertEqual(decoded.image, bytes([0x80, 0xFF, 0x01]))
        corrupted = bytearray(packet)
        corrupted[12] ^= 1
        with self.assertRaises(ValueError):
            decode_packet(bytes(corrupted))

    def test_malformed_bulk_padding_is_reported_as_invalid_packet(self):
        packet = bytearray(encode_bulk_data(3, 2, 9, bytes([0x80, 0xFF, 0x01])))
        packet[15] = 0x7F
        with self.assertRaises(ValueError):
            decode_packet(bytes(packet))

    def test_malformed_crc_padding_is_classified_as_crc_error(self):
        packet = bytearray(encode_bulk_data(3, 2, 9, bytes([0x80, 0xFF, 0x01])))
        packet[-2] = 0x7F
        with self.assertRaisesRegex(ValueError, "CRC"):
            decode_packet(bytes(packet))

    def test_ips_rejects_empty_or_partial_array_data(self):
        address = Address(3, 0, 0, (0, 0, 0, 0), 8)
        with self.assertRaises(ValueError):
            encode_parameter_send(address, b"\x01\x02\x03", count=2)
        request = bytearray(encode_parameter_request(address))
        request[5] = 1
        with self.assertRaises(ValueError):
            decode_packet(bytes(request))
        with self.assertRaises(ValueError):
            encode_parameter_send(address, b"\x00\x00\x00\x00\x10")

    def test_rejects_invalid_fields_and_wrong_model(self):
        with self.assertRaises(ValueError):
            encode_parameter_request(Address(3, 2, 0, (0, 0, 0, 0), 0x4000))
        with self.assertRaises(ValueError):
            decode_packet(bytes.fromhex("f0 44 19 01 7f 0a 00 00 00 00 f7"))

    def test_discovery_is_read_only_and_matches_full_address(self):
        queries = discovery_queries(memory=0, parameter_set=0, part=16)
        self.assertEqual({(q.address.category, q.address.parameter) for q in queries},
                         {(0, 0), (0, 13), (2, 0x83), (2, 0x6A), (3, 8), (3, 10), (19, 2), (19, 3)})
        request = queries[0]
        correct = decode_packet(encode_parameter_send(request.address, b"WK-6500 ", count=8))
        wrong_address = Address(2, 0, 0, (0, 0, 0, 0), 0)
        wrong = decode_packet(encode_parameter_send(wrong_address, b"WK-6500 ", count=8))
        self.assertTrue(response_matches(request, correct))
        self.assertFalse(response_matches(request, wrong))

    def test_discovery_rejects_wrong_width_and_decodes_general_register(self):
        query = discovery_queries(0, 0, 16)[1]
        incomplete = decode_packet(encode_parameter_send(query.address, b"\x7f"))
        correct = decode_packet(encode_parameter_send(query.address, b"\x7f\x01"))
        self.assertFalse(response_matches(query, incomplete))
        self.assertTrue(response_matches(query, correct))
        self.assertEqual(decode_parameter_items(correct.data, 8, 1), [255])
        with self.assertRaises(ValueError):
            decode_parameter_items(b"\x7f\x02", 8, 1)

    def test_expected_port_names_reject_reordered_ports_before_open(self):
        self.assertEqual(validate_port_selection(["input A"], ["output B"], 0, 0,
                                                 "input A", "output B"), ("input A", "output B"))
        with self.assertRaises(ValueError):
            validate_port_selection(["different input"], ["output B"], 0, 0, "input A", "output B")

    def test_handshake_download_reassembles_chunks_and_sends_ack(self):
        class Instrument:
            def __init__(self):
                self.sent = []
                self.replies = []

            def send(self, packet):
                self.sent.append(packet)
                action = packet[5]
                if action == 8:
                    self.replies.append(encode_session(10, 3, 2, 1))
                elif action == 4:
                    self.replies.append(encode_bulk_data(3, 2, 1, b"first"))
                elif action == 10 and len([p for p in self.sent if p[5] == 10]) == 1:
                    self.replies.append(encode_bulk_data(3, 2, 1, b"second"))
                elif action == 10:
                    self.replies.append(encode_session(13, 3, 2, 1))

            def receive(self, timeout):
                return self.replies.pop(0)

        instrument = Instrument()
        result = download(instrument.send, instrument.receive, 3, 2, 1)
        self.assertEqual(result, b"firstsecond")
        self.assertEqual([p[5] for p in instrument.sent], [8, 4, 10, 10, 14])

    def test_handshake_requests_retransmission_after_crc_error(self):
        class Instrument:
            def __init__(self):
                self.sent = []
                self.replies = []

            def send(self, packet):
                self.sent.append(packet)
                action = packet[5]
                if action == 8:
                    self.replies.append(encode_session(10, 3, 2, 1))
                elif action == 4:
                    bad = bytearray(encode_bulk_data(3, 2, 1, b"tone"))
                    bad[-2] = 0x7F
                    self.replies.append(bytes(bad))
                elif action == 15:
                    self.assert_crc_error(packet)
                    self.replies.append(encode_bulk_data(3, 2, 1, b"tone"))
                elif action == 10:
                    self.replies.append(encode_session(13, 3, 2, 1))

            @staticmethod
            def assert_crc_error(packet):
                if packet[6] != 2:
                    raise AssertionError("Expected CRC error")

            def receive(self, timeout):
                return self.replies.pop(0)

        instrument = Instrument()
        self.assertEqual(download(instrument.send, instrument.receive, 3, 2, 1), b"tone")
        self.assertEqual([p[5] for p in instrument.sent], [8, 4, 15, 10, 14])

    def test_handshake_upload_sends_chunks_and_checks_ack(self):
        class Instrument:
            def __init__(self):
                self.sent = []
                self.replies = []

            def send(self, packet):
                self.sent.append(packet)
                if packet[5] in (8, 5):
                    self.replies.append(encode_session(10, 3, 2, 1))

            def receive(self, timeout):
                return self.replies.pop(0)

        instrument = Instrument()
        image = bytes(range(200))
        upload(instrument.send, instrument.receive, 3, 2, 1, image)
        self.assertEqual([p[5] for p in instrument.sent], [8, 5, 5, 13, 14])
        self.assertEqual(b"".join(decode_packet(p).image for p in instrument.sent if p[5] == 5), image)

    def test_restore_persists_destination_backup_before_write(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "destination.json"
            calls = []
            source = make_backup(3, 0, b"new-image")
            state = [b"old-image"]

            def read(category, slot):
                calls.append("read")
                return state[0]

            def write(category, slot, image):
                self.assertEqual(parse_backup(path.read_text(encoding="utf-8"))["image"], b"old-image")
                calls.append("write")
                state[0] = image

            restore_with_backup(source, 3, 2, path, read, write)
            self.assertEqual(calls, ["read", "write", "read"])
            with self.assertRaises(FileExistsError):
                restore_with_backup(source, 3, 2, path, read, write)
            self.assertEqual(calls[-1], "read")

    def test_metadata_sequence_only_sets_selector_and_reads_documented_fields(self):
        messages = metadata_sequence(3, 2, 9)
        decoded = [decode_packet(message) for message in messages]
        self.assertEqual([(p.action, p.address.parameter) for p in decoded[:3]],
                         [(1, 0x19), (1, 0x1A), (1, 0x1B)])
        self.assertEqual([p.address.parameter for p in decoded[3:]], list(range(0x1C, 0x27)))
        self.assertTrue(all(p.action == 0 for p in decoded[3:]))

    def test_metadata_values_decode_32bit_and_ascii_arrays(self):
        self.assertEqual(decode_metadata(0x1F, bytes([127, 127, 127, 127, 15])), 0xFFFFFFFF)
        name = b"TEST" + b" " * 12
        wire = b"".join(bytes((value, 0)) for value in name)
        self.assertEqual(decode_metadata(0x21, wire), "TEST")
        self.assertEqual(decode_metadata(0x1D, b"\x01"), 1)
        with self.assertRaises(ValueError):
            decode_metadata(0x1D, b"\x02")
        with self.assertRaises(ValueError):
            decode_metadata(0x1F, b"\x00")

    def test_restore_rejects_mismatched_image_length_before_write(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "destination.json"
            writes = []
            source = make_backup(3, 0, b"replacement")
            with self.assertRaises(ValueError):
                restore_with_backup(source, 3, 0, path, lambda *_: b"short", lambda *args: writes.append(args))
            self.assertEqual(writes, [])

    def test_restore_reports_verification_failure_and_keeps_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "destination.json"
            reads = []
            writes = []

            def read(category, slot):
                reads.append((category, slot))
                return b"old-image"

            with self.assertRaisesRegex(ValueError, "verification"):
                restore_with_backup(make_backup(3, 0, b"new-image"), 3, 0, path,
                                    read, lambda *args: writes.append(args))
            self.assertEqual(len(writes), 1)
            self.assertEqual(len(reads), 2)
            self.assertEqual(parse_backup(path.read_text(encoding="utf-8"))["image"], b"old-image")

    def test_full_backup_first_restore_against_simulated_instrument(self):
        class Instrument:
            def __init__(self, image):
                self.image = image
                self.incoming = []
                self.outgoing = []
                self.uploaded = bytearray()

            def send(self, wire):
                packet = decode_packet(wire)
                if packet.action == 8:
                    self.incoming.append(encode_session(10, 0, 0, 0))
                    self.uploaded.clear()
                elif packet.action == 4:
                    self.outgoing = [self.image[i:i + 128] for i in range(0, len(self.image), 128)]
                    self.incoming.append(encode_bulk_data(3, 2, 2, self.outgoing.pop(0)))
                elif packet.action == 10:
                    self.incoming.append(encode_bulk_data(3, 2, 2, self.outgoing.pop(0))
                                         if self.outgoing else encode_session(13, 3, 2, 2))
                elif packet.action == 5:
                    self.uploaded.extend(packet.image)
                    self.incoming.append(encode_session(10, 3, 2, 2))
                elif packet.action == 13:
                    self.image = bytes(self.uploaded)

            def receive(self, timeout):
                if not self.incoming:
                    raise TimeoutError("No simulated message")
                return self.incoming.pop(0)

        original = bytes(range(168))
        replacement = bytes(reversed(original))
        instrument = Instrument(original)
        source = make_backup(3, 0, replacement)
        with tempfile.TemporaryDirectory() as directory:
            backup = Path(directory) / "before.json"
            restore_with_backup(source, 3, 2, backup,
                                lambda category, slot: download(instrument.send, instrument.receive, category, 2, slot),
                                lambda category, slot, image: upload(instrument.send, instrument.receive, category, 2, slot, image))
            self.assertEqual(parse_backup(backup.read_text(encoding="utf-8"))["image"], original)
            self.assertEqual(instrument.image, replacement)

    def test_diagnostic_entrypoint_exposes_subcommands(self):
        result = subprocess.run([sys.executable, "-m", "tools.wk6500_diagnostics", "--help"],
                                capture_output=True, text=True, timeout=20, check=True)
        self.assertIn("probe", result.stdout)
        self.assertIn("backup", result.stdout)
