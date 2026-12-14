import unittest,json
from unittest.mock import patch
import comum as C
class Cache(unittest.TestCase):
 def registro(self,resposta):
  # entrada ATUAL: com conversa (n), impressão da conversa (l) e carimbo das decisões (d).
  # Sem os três, o atalho não serve — e é isso que os testes abaixo comprovam.
  from datetime import datetime,timezone
  log='# Conversa #1\n\n- **10/12 09:00** — dono: x → eu: y.'
  with patch.object(C,'_ler_memoria',lambda c,p='': log if 'conversas/issue-1' in str(c) else p):
   impressao=C._impressao_da_conversa(1); carimbo=C._hash_das_fontes_de_decisao()
  return json.dumps([{'p':'Execute uma tarefa','h':C.hash_pergunta('Execute uma tarefa'),'r':resposta,
   'em':datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M'),'n':1,'l':impressao,'d':carimbo}])
 def registro_legado(self,resposta):return json.dumps([{'p':'Execute uma tarefa','h':C.hash_pergunta('Execute uma tarefa'),'r':resposta}])
 def test_cache_legado_nao_reentrega_progresso_de_outra_origem(self):
  for r in ['Trabalho `7b74106618465b77934bedcc01e71a8d` salvo em planejado, mas ainda não entregue.','**Recibo do trabalho `7b74106618465b77934bedcc01e71a8d`** Estado: entregue para revisão.']:
   with patch.object(C,'ler_remoto',return_value=self.registro_legado(r)):
    self.assertIsNone(C.cache_exato('Execute uma tarefa',1));self.assertIsNone(C.resposta_de_reserva('Execute uma tarefa',1))
 def test_informacao_continua_reutilizavel(self):
  log='# Conversa #1\n\n- **10/12 09:00** — dono: x → eu: y.'
  with patch.object(C,'ler_remoto',return_value=self.registro('Uma fila organiza itens pendentes.')), \
       patch.object(C,'_ler_memoria',lambda c,p='': log if 'conversas/issue-1' in str(c) else p):
   self.assertEqual(C.cache_exato('Execute uma tarefa',1),'Uma fila organiza itens pendentes.')
 def test_sem_conversa_informada_nao_arrisca(self):
  '''Mudou no 3º ciclo: sem saber a conversa, o atalho não serve (não mistura assunto).'''
  with patch.object(C,'ler_remoto',return_value=self.registro('Uma fila organiza itens pendentes.')):
   self.assertIsNone(C.cache_exato('Execute uma tarefa'))
 def test_operacional_nao_e_gravado(self):
  with patch.object(C,'escrever_remoto') as w:
   self.assertFalse(C.registrar_resposta_cache('Execute uma tarefa','Trabalho salvo em planejado'));w.assert_not_called()
 def test_fluxo_principal_nao_cacheia_falha_ou_ferramenta(self):
  from pathlib import Path
  s=Path(C.__file__).with_name('responder.py').read_text();self.assertIn('if not resposta_falha and not usos and trabalho_atual is None:',s)
if __name__=='__main__':unittest.main()
