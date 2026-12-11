
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, "src")

from booking_chat import (
    handle_booking,
    parse_patient_name
)

T = "db35eb18-9644-4377-9f0e-81cd8479ce39"

PENDING = {
    "start": "2026-12-14T10:30:00-06:00",
    "end": "2026-12-14T11:00:00-06:00",
    "service": "Limpieza dental DEMO",
    "valid": True,
    "customer_name": None,
    "created_at": "2026-12-11T16:00:00+00:00"
}


class TestBookingPatient(unittest.TestCase):

    def test_valid_name(self):
        self.assertEqual(
            parse_patient_name("Paciente: Juan P\u00e9rez"),
            "Juan P\u00e9rez"
        )

    def test_invalid_name(self):
        self.assertIsNone(
            parse_patient_name("Paciente: 12345")
        )

    def test_confirmation_not_name(self):
        self.assertIsNone(
            parse_patient_name("Paciente: si confirmo")
        )

    @patch("booking_chat.book_appointment")
    @patch("booking_chat.booking_store")
    def test_confirmation_without_name(self, store, book):
        store.get_proposal.return_value = PENDING.copy()

        answer = handle_booking(
            "confirmo", [], {}, "test", tenant_id=T
        )

        self.assertIn("nombre completo", answer)
        book.assert_not_called()

    @patch("booking_chat.book_appointment")
    @patch("booking_chat.booking_store")
    def test_name_does_not_book(self, store, book):
        store.get_proposal.return_value = PENDING.copy()
        store.save_customer_name.return_value = True

        answer = handle_booking(
            "Paciente: Juan Perez", [], {},
            "test", tenant_id=T
        )

        self.assertIn("Juan Perez", answer)
        store.save_customer_name.assert_called_once()
        book.assert_not_called()

    @patch("booking_chat.book_appointment")
    @patch("booking_chat.booking_store")
    def test_confirm_named_patient(self, store, book):
        store.get_proposal.return_value = dict(
            PENDING, customer_name="Juan Perez"
        )

        book.return_value = {"status": "confirmed"}

        answer = handle_booking(
            "confirmo", [], {}, "test", tenant_id=T
        )

        self.assertIn("confirmada", answer)

        args, kwargs = book.call_args
        self.assertEqual(args[3], "Juan Perez")
        self.assertEqual(kwargs["proposal_sid"], "test")
        self.assertEqual(
            kwargs["proposal_created_at"],
            PENDING["created_at"]
        )

    @patch("booking_chat.book_appointment")
    @patch("booking_chat.booking_store")
    def test_reject_pending_name(self, store, book):
        store.get_proposal.return_value = PENDING.copy()

        handle_booking(
            "No, gracias", [], {}, "test", tenant_id=T
        )

        store.discard_proposal.assert_called_once()
        book.assert_not_called()

    @patch("booking_chat.book_appointment")
    @patch("booking_chat.booking_store")
    def test_expired_proposal(self, store, book):
        store.get_proposal.return_value = dict(
            PENDING, valid=False
        )

        answer = handle_booking(
            "Paciente: Juan Perez", [], {},
            "test", tenant_id=T
        )

        self.assertIn("expirado", answer)
        store.save_customer_name.assert_not_called()
        book.assert_not_called()

