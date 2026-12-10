import sys
import unittest
from unittest.mock import MagicMock
from decimal import Decimal
sys.path.insert(0,'src')
from ycloud.conversation_state import interpretar,resolver

class TestConversationState(unittest.TestCase):
    def test_interest(self):
        self.assertEqual(interpretar('Me interesa una limpieza dental.'),('precio','limpieza dental'))
    def test_duration(self):
        self.assertEqual(interpretar('¿Cuánto tiempo tarda?'),('duracion',''))
    def test_switch(self):
        self.assertEqual(interpretar('¿Y la consulta?'),('precio','consulta dental'))
    def test_unrelated(self):
        self.assertEqual(interpretar('Horarios'),(None,None))
    def test_missing_context(self):
        cur=MagicMock(); cur.fetchone.return_value=None
        result,state=resolver(cur,'t','n','c','m','Cuanto cuesta?')
        self.assertIsNone(state); self.assertIn('servicio',result['answer'])
    def test_duration_unknown(self):
        cur=MagicMock(); cur.fetchone.side_effect=[('ortodoncia',),('Ortodoncia',Decimal('450'),None,True)]
        result,state=resolver(cur,'t','n','c','m','Cuanto dura?')
        self.assertEqual(state,'ortodoncia'); self.assertIn('No tengo',result['answer'])
    def test_inactive(self):
        cur=MagicMock(); cur.fetchone.return_value=('Consulta dental',Decimal('350'),30,False)
        result,state=resolver(cur,'t','n','c','m','Y la consulta?')
        self.assertIsNone(state); self.assertIn('No tengo',result['answer'])
