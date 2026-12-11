
import sys
import unittest

sys.path.insert(0, "src")

from booking_chat import parse_patient_name

class TestPatientLanguage(unittest.TestCase):

    def test_a_nombre_de(self):
        self.assertEqual(
            parse_patient_name("a nombre de jose perez"),
            "jose perez"
        )

    def test_me_llamo(self):
        self.assertEqual(
            parse_patient_name("me llamo Maria Garcia"),
            "Maria Garcia"
        )

    def test_mi_nombre_es(self):
        self.assertEqual(
            parse_patient_name("mi nombre es Carlos Mendoza"),
            "Carlos Mendoza"
        )

    def test_el_paciente_es(self):
        self.assertEqual(
            parse_patient_name("el paciente es Juan Perez"),
            "Juan Perez"
        )

    def test_confirmation(self):
        self.assertIsNone(parse_patient_name("si confirmo"))

    def test_invalid_name(self):
        self.assertIsNone(parse_patient_name("me llamo 12345"))
